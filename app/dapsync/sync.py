"""Phase 3: execute a confirmed plan on the card (SPEC §6.3)."""
import errno
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import config, covers, match, names, plan, resolve, tags
from .db import now
from .manifest import read_device

log = logging.getLogger("dapsync.sync")

FORMAT = "bestaudio[acodec=opus]/bestaudio[ext=m4a]/bestaudio"
CODECS = {".opus": "opus", ".m4a": "aac"}
PART = ".dapsync-part"


class Cancelled(Exception):
    pass


class CardError(Exception):
    """The card can't be written any more: the sync stops."""


class CardGone(CardError):
    pass


class CardFull(CardError):
    pass


class BotCheck(Exception):
    pass


class DownloadError(Exception):
    def __init__(self, kind, text):
        super().__init__(text)
        self.kind = kind


def classify_ytdlp_error(text):
    t = text.lower()
    if "confirm you" in t and "not a bot" in t:
        return "bot"
    if "try again later" in t:  # rate limiting ("This content isn't available, try again later")
        return "transient"
    if any(s in t for s in ("video unavailable", "not available in your country", "blocked it in your country",
                            "uploader has not made this video available")):
        return "unavailable"
    # YouTube sometimes refuses one media URL; a fresh extraction usually gets a working one.
    if any(s in t for s in ("http error 403", "http error 5", "timed out", "connection reset",
                            "read timed out", "incomplete read", "unable to download webpage")):
        return "transient"
    return "error"


def ytdlp_download(source, procs, cancel):
    """Download one source to /staging/audio as .opus (or .m4a), never re-encoded (SPEC §4.2)."""
    out_dir = config.STAGING / "audio"
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist", "--no-progress",
           "-f", FORMAT, "-x", "--audio-format", "best", "--no-mtime",
           "-o", str(out_dir / f"{source}.%(ext)s"), "--print", "after_move:filepath", "--no-simulate"]
    if config.COOKIES.exists():
        cmd += ["--cookies", str(config.COOKIES)]
    cmd += ["--", f"https://music.youtube.com/watch?v={source}"]
    if cancel.is_set():
        raise Cancelled()
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(config.STAGING))
    procs.add(p)
    if cancel.is_set():  # cancel() ran between the check and procs.add
        p.kill()
    try:
        out, err = p.communicate(timeout=1800)
    except subprocess.TimeoutExpired:
        p.kill()
        out, err = p.communicate()
        err = (err or "") + "\ntimed out after 30 min"
    finally:
        procs.discard(p)
    if cancel.is_set():
        raise Cancelled()
    lines = [ln for ln in (out or "").splitlines() if ln.strip()]
    if p.returncode != 0 or not lines:
        msg = "\n".join(ln for ln in (err or "").splitlines() if "ERROR" in ln) or (err or "").strip()[-400:]
        raise DownloadError(classify_ytdlp_error(err or ""), msg or f"yt-dlp exited with {p.returncode}")
    path = Path(lines[-1].strip())
    if path.suffix not in CODECS:
        path.unlink(missing_ok=True)
        raise DownloadError("error", f"unexpected audio format {path.suffix} (only Opus and AAC are kept)")
    return path


def _fsync_copy(src, dst):
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        shutil.copyfileobj(fi, fo, 1024 * 1024)
        fo.flush()
        os.fsync(fo.fileno())


class SyncRun:
    def __init__(self, engine, ctx, choices):
        self.engine = engine
        self.db = engine.db
        self.ctx = ctx
        self.root = ctx["root"]
        self.device_id = ctx["device_id"]
        self.m = ctx["manifest"]
        self.lib = {p["id"]: p for p in ctx["lib"]}
        self.tracks = ctx["tracks"]
        self.choices = choices
        self.cancel_ev = threading.Event()
        self.procs = set()
        self.src_locks = {}
        self.src_refs = {}
        self.art = {}
        self.redirect = {}
        self.failed_sources = {}
        self.retag_album = set()
        self.lock = threading.Lock()
        self.done = 0
        self.total = 0
        self.in_flight = {}
        self.summary = {"status": "running", "error": None, "added": 0, "removed": 0, "swapped": [],
                        "kept_video_audio": [], "replaced": [], "skipped_blocked": [], "skipped_unavailable": [],
                        "failed": [], "duplicates": []}

    # ---- helpers ----

    def cancel(self):
        self.cancel_ev.set()
        for p in list(self.procs):
            try:
                p.kill()
            except OSError:
                pass

    def card_alive(self):
        return os.path.ismount(self.root) and (read_device(self.root) or {}).get("device_id") == self.device_id

    def card_error(self, e):
        """An OSError while writing the card: always fatal (the next file would fail the same way)."""
        if not self.card_alive():
            return CardGone("The card was disconnected.")
        if isinstance(e, OSError) and e.errno == errno.ENOSPC:
            return CardFull("The card is full.")
        if isinstance(e, OSError) and e.errno == errno.EROFS:
            return CardError("The card became read-only (a filesystem error). Check it on a computer, then sync again.")
        return CardError(f"Writing to the card failed: {e}")

    def save_manifest(self):
        try:
            self.m.save()
        except OSError as e:
            raise self.card_error(e) from e

    def progress(self, msg=None, level="info"):
        self.engine.update_job(done=self.done, total=self.total, current=list(self.in_flight.values()))
        if msg:
            self.engine.emit(level, msg)

    def switches(self):
        return {pid: (None if r["sync_enabled"] is None else bool(r["sync_enabled"]))
                for pid, r in self.db.playlists().items()}

    # ---- run ----

    def run(self):
        run_id = self.db.execute("INSERT INTO runs(device_id, started, status) VALUES(?,?,?)",
                                 (self.device_id, now(), "running")).lastrowid
        card_ok = True
        try:
            self.apply_new_switches()
            self.removals()
            self.renames()
            tasks = self.make_tasks()
            self.adds(tasks)
            self.summary["status"] = "cancelled" if self.cancel_ev.is_set() else "done"
        except Cancelled:
            self.summary["status"] = "cancelled"
        except CardGone as e:
            card_ok = False
            self.summary.update(status="interrupted", error=str(e))
        except CardError as e:
            self.summary.update(status="failed", error=f"{e} Sync stopped; what is on the card was finished up.")
        except BotCheck as e:
            self.summary.update(status="failed", error=str(e))
        except Exception as e:
            log.exception("sync failed")
            card_ok = self.card_alive()
            self.summary.update(status="failed", error=f"{type(e).__name__}: {e}")
        if card_ok:
            try:
                self.engine.update_job(phase="finishing")
                self.finish()
            except CardGone as e:
                self.summary.update(status="interrupted", error=str(e))
            except CardError as e:
                self.summary.update(status="failed", error=str(e))
            except Exception as e:
                log.exception("finishing failed")
                self.summary.update(status="failed", error=f"{type(e).__name__}: {e}")
        self.cleanup_staging()
        self.collect_skips()
        self.collect_duplicates()
        self.db.execute("UPDATE runs SET ended=?, status=?, summary=? WHERE run_id=?",
                        (now(), self.summary["status"], json.dumps(self.summary), run_id))
        if self.summary["status"] in ("done", "cancelled"):
            self.db.execute("UPDATE devices SET last_sync=? WHERE device_id=?", (now(), self.device_id))
        return run_id, self.summary

    # ---- steps ----

    def apply_new_switches(self):
        """Save the New playlists choices as Sync switches (SPEC §6.3 step 1)."""
        for pid, on in self.choices.get("new", {}).items():
            p = self.lib.get(pid)
            if p and (self.db.playlist(pid) or {}).get("sync_enabled") is None:
                self.db.upsert_playlist(pid, name=p["name"], sync_enabled=int(bool(on)))

    def delete_file(self, rel):
        try:
            (self.root / rel).unlink()
        except FileNotFoundError:
            pass
        except OSError as e:
            raise self.card_error(e) from e
        with self.m.lock:
            self.m.files.pop(rel, None)
        self.summary["removed"] += 1

    def removals(self):
        """Deleted playlists and removal choices. Done first so the space they free is there for the adds."""
        delete_choice = self.choices.get("delete", {})
        for d in self.ctx["plan"]["deleted_playlists"]:
            pid = d["id"]
            if delete_choice.get(pid, False):
                for rel in list(self.m.files_of(pid)):
                    self.delete_file(rel)
                self.m.playlists.setdefault(pid, {})["removed"] = True
                self.engine.emit("info", f"Removed playlist {d['name']} from the card")
            else:
                self.m.playlists.setdefault(pid, {})["deleted_on_youtube"] = True
        remove_choice = self.choices.get("remove", {})
        for group in self.ctx["plan"]["removals"]:
            for row in group["files"]:
                rel = row["path"]
                if rel not in self.m.files:
                    continue
                if remove_choice.get(rel, True):
                    self.delete_file(rel)
                else:
                    self.m.files[rel]["orphan_kept"] = True
        self.save_manifest()

    def folder_taken(self, rel, pid):
        key = rel.casefold()
        own = (self.m.playlists.get(pid) or {}).get("folder")
        if own and own.casefold() == key:  # exFAT is case-insensitive: our own folder answers exists()
            return False
        for other, mp in self.m.playlists.items():
            if other != pid and (mp.get("folder") or "").casefold() == key:
                return True
        return (self.root / rel).exists()

    def new_folder(self, pid, name):
        n = 1
        while True:
            rel = f"{config.PLAYLISTS_DIR}/{names.folder_name(name, '' if n < 2 else f' ({n})')}"
            if not self.folder_taken(rel, pid):
                return rel
            n += 1

    def renames(self):
        """Playlists renamed on YouTube: rename the folder, retag the album later (SPEC §5.1)."""
        for r in self.ctx["plan"]["renames"]:
            pid = r["id"]
            mp = self.m.playlists[pid]
            old = mp["folder"]
            if names.folder_name(r["name"]) == names.folder_name(r["old"] or ""):
                new = old
            else:
                new = self.new_folder(pid, r["name"])
            if new != old:
                tmp = old + ".dapsync-tmp"
                self.journal(f"rename:{pid}", [old, new, tmp])
                try:
                    if (self.root / old).exists():
                        if new.casefold() == old.casefold():  # case-only: go through a temporary name
                            os.rename(self.root / old, self.root / tmp)
                            os.rename(self.root / tmp, self.root / new)
                        else:
                            os.rename(self.root / old, self.root / new)
                except OSError as e:
                    raise self.card_error(e) from e
                self.m.apply_rename(pid, old, new)
            mp["name"] = r["name"]
            self.retag_album.add(pid)
            self.save_manifest()
            self.journal(f"rename:{pid}", None)
            self.engine.emit("info", f"Renamed {r['old']} → {r['name']}")

    def make_tasks(self):
        """One task per missing (playlist, source) file, with its folder and file name fixed up front."""
        switches = self.switches()
        tasks = []
        reserved = {}
        for pid, p in self.lib.items():
            if not switches.get(pid):
                continue
            items, _ = plan.playlist_work(p, self.tracks, self.m.files_of(pid))
            adds = [(n, i) for n, i in enumerate(items, 1) if i.get("add")]
            if not adds:
                continue
            mp = self.m.playlists.setdefault(pid, {"name": p["name"], "folder": None, "entries": []})
            mp.pop("removed", None)
            if not mp.get("folder"):
                mp["folder"] = self.new_folder(pid, p["name"])
                mp["name"] = p["name"]
            folder = mp["folder"]
            taken = reserved.setdefault(folder, set())
            if not taken:
                taken.update(Path(rel).stem.casefold() for rel in self.m.files if rel.startswith(folder + "/"))
                try:
                    taken.update(Path(x).stem.casefold() for x in os.listdir(self.root / folder))
                except FileNotFoundError:
                    pass
                except OSError as e:
                    raise self.card_error(e) from e
            for track_no, i in adds:
                room = min(names.SEGMENT_BYTES - 9, names.PATH_CHARS - len(folder) - 10)
                stem = names.file_stem(i["tags"].get("artists") or [], i["tags"].get("title") or i["source"], room)
                k = 1
                while names.with_suffix(stem, k).casefold() in taken:
                    k += 1
                stem = names.with_suffix(stem, k)
                taken.add(stem.casefold())
                tasks.append({**i, "pid": pid, "album": mp["name"], "folder": folder, "stem": stem,
                              "track": track_no})
        self.save_manifest()
        for t in tasks:
            self.src_refs[t["source"]] = self.src_refs.get(t["source"], 0) + 1
        return tasks

    def adds(self, tasks):
        self.total = len(tasks)
        self.progress(f"{len(tasks)} files to add" if tasks else None)
        fatal = None
        with ThreadPoolExecutor(config.DOWNLOAD_WORKERS) as ex:
            futs = [ex.submit(self.add_one, t) for t in tasks]
            for f in as_completed(futs):
                try:
                    f.result()
                except (CardError, BotCheck) as e:
                    if fatal is None or isinstance(e, CardGone):
                        fatal = e
                    self.cancel()
                except Cancelled:
                    pass
        if fatal:
            raise fatal

    def label(self, t):
        return f"{', '.join(t['tags'].get('artists') or [])} - {t['tags'].get('title') or t['source']}"

    def add_one(self, t):
        if self.cancel_ev.is_set():
            raise Cancelled()
        key = object()
        with self.lock:
            self.in_flight[key] = self.label(t)
        self.progress()
        try:
            audio = self.obtain(t)
            if audio is None:
                return
            self.write_file(t, audio)
            with self.lock:
                self.done += 1
            self.summary["added"] += 1
            p = self.lib[t["pid"]]["name"]
            row = {"title": t["tags"].get("title"), "artist": ", ".join(t["tags"].get("artists") or []),
                   "playlist": p}
            if t["kind"] == "counterpart":
                self.summary["swapped"].append(row)
            elif t["kind"] == "replacement":
                if (self.tracks.get(t["entry"]) or {}).get("meta", {}).get("loose_approved"):
                    row["looser"] = True
                self.summary["replaced"].append(row)
            elif t["kind"] == "video-audio" and (self.tracks.get(t["entry"]) or {}).get("video_type") == \
                    "MUSIC_VIDEO_TYPE_OMV":
                self.summary["kept_video_audio"].append(row)
            self.progress(f"✓ {self.label(t)}  [{p}]")
        except (CardError, BotCheck, Cancelled):
            raise
        except Exception as e:  # one bad file (odd download, tagging error) fails only itself
            log.exception("adding %s", self.label(t))
            self.fail(t, f"{type(e).__name__}: {e}")
        finally:
            with self.lock:
                self.in_flight.pop(key, None)
            self.release(t["source"])

    def fail(self, t, err):
        self.summary["failed"].append({"title": self.label(t), "playlist": self.lib[t["pid"]]["name"],
                                       "error": err[:500]})
        self.progress(f"✗ {self.label(t)}: {err.splitlines()[0][:200] if err else 'failed'}", "error")

    def staged(self, source):
        for ext in CODECS:
            p = config.STAGING / "audio" / f"{source}{ext}"
            if p.exists():
                return p
        return None

    def obtain(self, t):
        """The audio for task t in /staging, or None after recording why. When the source is unavailable,
        try the entry's current version (SPEC §4.3); a counterpart falls back to the music video's audio."""
        try:
            return self.fetch(t["source"])
        except DownloadError as e:
            if e.kind == "bot":
                raise BotCheck("YouTube asked for a bot check. Upload a cookies.txt from a browser signed in "
                               "to YouTube in Settings, then sync again.") from e
            if e.kind != "unavailable":
                self.fail(t, str(e))
                return None
            reason = str(e)
        old = t["source"]
        replaced = t["kind"] != "replacement" and self.replace_unavailable(t)
        if not replaced and t["kind"] == "counterpart":
            self.fallback_to_entry(t)
        if t["source"] != old:
            self.release(old)
            try:
                return self.fetch(t["source"])
            except DownloadError as e:
                if e.kind == "bot":
                    raise BotCheck("YouTube asked for a bot check. Upload a cookies.txt from a browser signed in "
                                   "to YouTube in Settings, then sync again.") from e
                if e.kind != "unavailable":
                    self.fail(t, str(e))
                    return None
                reason = str(e)
        self.mark_unavailable(t, reason)
        return None

    def fetch(self, source):
        """One source into /staging: already staged, copied from the card, or downloaded. Raises DownloadError."""
        with self.lock:
            lock = self.src_locks.setdefault(source, threading.Lock())
        with lock:
            with self.lock:
                failed = self.failed_sources.get(source)
            if failed:
                raise failed
            p = self.staged(source)
            if p:
                return p
            for rel, f in list(self.m.files.items()):
                if f["source_video_id"] == source and (self.root / rel).exists():
                    dst = config.STAGING / "audio" / f"{source}{Path(rel).suffix}"
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        shutil.copyfile(self.root / rel, dst)
                    except OSError as e:
                        if not self.card_alive():
                            raise CardGone("The card was disconnected.") from e
                        log.warning("copy from card failed, downloading instead: %s", e)
                        dst.unlink(missing_ok=True)
                        break
                    return dst
            try:
                return self.download_with_retries(source)
            except DownloadError as e:
                with self.lock:
                    self.failed_sources[source] = e
                raise

    def download_with_retries(self, source, attempts=3):
        for attempt in range(attempts):
            try:
                return ytdlp_download(source, self.procs, self.cancel_ev)
            except DownloadError as e:
                if e.kind != "transient" or attempt == attempts - 1:
                    raise
                log.info("retrying %s after: %s", source, str(e).splitlines()[0][:200])
                if self.cancel_ev.wait(4 * (attempt + 1)):
                    raise Cancelled() from e

    def replace_unavailable(self, t):
        """yt-dlp says unavailable: treat the entry as blocked and look for its current version (SPEC §4.3)."""
        tr = self.tracks.get(t["entry"]) or {}
        base = tr.get("meta", {}).get("blocked_tags") or t["tags"]
        with self.lock:
            known = self.redirect.get(t["source"], ...)
        if known is ...:
            try:
                known = resolve.find_replacement(base.get("title") or "", base.get("artists") or [],
                                                 tr.get("duration") or t["duration"], t["entry"])
            except Exception as e:
                log.warning("replacement search failed: %s", e)
                known = None
            with self.lock:
                self.redirect[t["source"]] = known
        rep = known
        if not rep or rep["video_id"] in (t["source"], t["entry"]):
            return None
        meta = dict(tr.get("meta") or {}, tags={k: rep[k] for k in ("title", "artists", "thumbnail_url", "duration")})
        tr = dict(tr, source_video_id=rep["video_id"], source_kind="replacement", region_blocked=True, meta=meta)
        self.db.save_track(tr)
        self.tracks[t["entry"]] = tr
        self.engine.emit("info", f"Unavailable, replaced by its current version: {self.label(t)}")
        with self.lock:
            self.src_refs[rep["video_id"]] = self.src_refs.get(rep["video_id"], 0) + 1
        t.update(source=rep["video_id"], kind="replacement", tags=meta["tags"])
        return True

    def fallback_to_entry(self, t):
        """A counterpart that can't be downloaded: keep the music video's own audio this time."""
        tr = self.tracks.get(t["entry"]) or {}
        tags = {"title": tr.get("title") or t["tags"].get("title"), "artists": tr.get("artists") or t["tags"].get("artists"),
                "thumbnail_url": tr.get("thumbnail_url"), "duration": tr.get("duration")}
        with self.lock:
            self.src_refs[t["entry"]] = self.src_refs.get(t["entry"], 0) + 1
        self.engine.emit("info", f"Official audio unavailable, keeping the video's audio: {self.label(t)}")
        t.update(source=t["entry"], kind="video-audio", tags=tags)

    def mark_unavailable(self, t, reason):
        """No downloadable version: skipped (listed, retried next sync) rather than failed."""
        tr = dict(self.tracks.get(t["entry"]) or {"video_id": t["entry"]})
        tr["meta"] = dict(tr.get("meta") or {}, skip="unavailable", download_error=reason[:300])
        tr["retry"] = True
        tr.setdefault("title", t["tags"].get("title"))
        tr.setdefault("artists", t["tags"].get("artists"))
        self.db.save_track(tr)
        self.tracks[t["entry"]] = tr
        self.progress(f"- skipped, unavailable on YouTube: {self.label(t)}", "error")

    def write_file(self, t, audio):
        work = config.STAGING / "work" / f"{uuid.uuid4().hex}{audio.suffix}"
        work.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copyfile(audio, work)
            art = self.song_art(t["source"], t["tags"].get("thumbnail_url"))
            tags.write(work, title=t["tags"].get("title") or "", artist=", ".join(t["tags"].get("artists") or []),
                       album=t["album"], track=t["track"], picture=art)
            rel = f"{t['folder']}/{t['stem']}{audio.suffix}"
            dest = self.root / rel
            part = dest.with_name(dest.name + PART)
            record = {"playlist_id": t["pid"], "entry_video_id": t["entry"], "source_video_id": t["source"],
                      "source_kind": t["kind"], "codec": CODECS[audio.suffix], "track": t["track"],
                      "orphan_kept": False, "size": work.stat().st_size, "written_at": now()}
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                _fsync_copy(work, part)
                # If the manifest save below never happens (unplug), the next connect adopts the file.
                self.journal(f"file:{rel}", record)
                os.replace(part, dest)
            except OSError as e:
                try:
                    part.unlink(missing_ok=True)
                except OSError:
                    pass
                raise self.card_error(e) from e
            with self.m.lock:
                self.m.files[rel] = record
                self.save_manifest()
            self.journal(f"file:{rel}", None)
        finally:
            work.unlink(missing_ok=True)

    def journal(self, key, value):
        try:
            self.m.journal(key, value)
        except OSError as e:
            raise self.card_error(e) from e

    def song_art(self, source, url):
        with self.lock:
            if source in self.art:
                return self.art[source]
        data = covers.song_art(url)
        with self.lock:
            self.art[source] = data
        return data

    def release(self, source):
        with self.lock:
            self.src_refs[source] = self.src_refs.get(source, 1) - 1
            if self.src_refs[source] > 0:
                return
            self.art.pop(source, None)
        p = self.staged(source)
        if p:
            p.unlink(missing_ok=True)

    # ---- after the adds, also on cancel ----

    def finish(self):
        self.renumber()
        self.write_covers()
        self.tidy_folders()
        self.snapshot()
        self.m.data["last_sync"] = now()
        self.save_manifest()

    def renumber(self):
        """Track numbers = newest-first position; kept orphans after the live entries (SPEC §5.1)."""
        switches = self.switches()
        changed = 0
        for pid, mp in list(self.m.playlists.items()):
            files = self.m.files_of(pid)
            if not files:
                continue
            p = self.lib.get(pid)
            if p and switches.get(pid):
                items, unmatched = plan.playlist_work(p, self.tracks, files)
                order = [i["path"] for i in items if i.get("path")]
            else:
                order, unmatched = [], list(files)
            order += sorted(unmatched, key=lambda rel: (files[rel].get("track") or 0, rel))
            retag = pid in self.retag_album
            for n, rel in enumerate(order, 1):
                f = self.m.files[rel]
                if f.get("track") == n and not retag:
                    continue
                try:
                    tags.update(self.root / rel, track=n if f.get("track") != n else None,
                                album=mp["name"] if retag else None)
                except OSError as e:
                    raise self.card_error(e) from e
                except Exception as e:
                    log.warning("retag %s: %s", rel, e)
                    continue
                f["track"] = n
                changed += 1
        if changed:
            self.engine.emit("info", f"Renumbered {changed} files")
        self.save_manifest()

    def write_covers(self):
        """cover.jpg per playlist folder, rewritten only when the image changed (SPEC §5.2)."""
        for pid, mp in self.m.playlists.items():
            c = self.ctx["covers"].get(pid)
            if not (mp.get("folder") and c and self.m.files_of(pid)):
                continue
            dest = self.root / mp["folder"] / "cover.jpg"
            if (mp.get("cover") or {}).get("sha1") == c["sha1"] and dest.exists():
                continue
            part = dest.with_name("cover.jpg" + PART)
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                _fsync_copy(c["path"], part)
                os.replace(part, dest)
            except OSError as e:
                raise self.card_error(e) from e
            mp["cover"] = {"source": c["source"], "sha1": c["sha1"]}
        self.save_manifest()

    def tidy_folders(self):
        """Remove the cover and folder of playlists with no files left; forget removed playlists."""
        for pid, mp in list(self.m.playlists.items()):
            if self.m.files_of(pid):
                continue
            folder = mp.get("folder")
            if folder:
                try:
                    (self.root / folder / "cover.jpg").unlink(missing_ok=True)
                    os.rmdir(self.root / folder)
                except OSError as e:
                    if e.errno not in (errno.ENOTEMPTY, errno.ENOENT, errno.EEXIST):
                        raise self.card_error(e) from e
                mp["folder"] = None
                mp.pop("cover", None)
            if mp.get("removed"):
                del self.m.playlists[pid]

    def snapshot(self):
        """Per synced playlist: the entries now settled on the card (on it, or permanently skipped), which the
        update check compares against. Also mirror the Sync switches into the manifest (SPEC §6.4)."""
        switches = self.switches()
        for pid, p in self.lib.items():
            sw = switches.get(pid)
            if sw is None:
                continue
            mp = self.m.playlists.setdefault(pid, {"name": p["name"], "folder": None, "entries": []})
            mp["sync"] = sw
            mp.pop("deleted_on_youtube", None)
            files = self.m.files_of(pid)
            if not files:
                mp["name"] = p["name"]
            if not sw:
                mp["entries"] = []
                continue
            entries = {f["entry_video_id"] for f in files.values()}
            sources = {f["source_video_id"] for f in files.values()}
            settled = []
            for e in p["entries"]:
                t = self.tracks.get(e["video_id"]) or {}
                if (e["video_id"] in entries or (t.get("source_video_id") in sources)
                        or t.get("meta", {}).get("skip") in plan.PERSISTENT_SKIPS):
                    settled.append({"video_id": e["video_id"], "added_at": e.get("added_at")})
            mp["entries"] = settled

    def collect_skips(self):
        switches = self.switches()
        seen = set()
        for pid, p in self.lib.items():
            if not switches.get(pid):
                continue
            for e in p["entries"]:
                t = self.tracks.get(e["video_id"]) or {}
                skip = t.get("meta", {}).get("skip")
                if not skip or (pid, e["video_id"]) in seen:
                    continue
                seen.add((pid, e["video_id"]))
                tg = t["meta"].get("blocked_tags") or {}
                row = {"title": tg.get("title") or t.get("title") or e.get("title"),
                       "artist": ", ".join(tg.get("artists") or t.get("artists") or []), "playlist": p["name"]}
                self.summary["skipped_blocked" if skip == "blocked" else "skipped_unavailable"].append(row)

    def collect_duplicates(self):
        """The same song twice in one playlist under two videoIds: flagged in the summary, not merged (the user
        removes the extra copy on YouTube). Same test as a replacement: same title, an artist in common, length
        within ±3 s."""
        switches = self.switches()
        for pid, p in self.lib.items():
            if not switches.get(pid):
                continue
            songs = []
            for f in self.m.files_of(pid).values():
                t = self.tracks.get(f["entry_video_id"]) or {}
                tg = (t.get("meta") or {}).get("tags") or {}
                title, artists = tg.get("title") or t.get("title"), tg.get("artists") or t.get("artists") or []
                songs.append({"title": title, "artists": artists, "track": f.get("track"),
                              "duration": tg.get("duration") or t.get("duration"),
                              "key": match.norm_title(title, artists),
                              "names": {match.norm_artist(a) for a in artists} - {""}})
            groups = {}
            for s in songs:
                groups.setdefault(s["key"], []).append(s)
            for same in groups.values():
                if len(same) < 2:
                    continue
                cluster = set()
                for i, a in enumerate(same):
                    for b in same[i + 1:]:
                        if (a["names"] & b["names"] and a["duration"] is not None and b["duration"] is not None
                                and abs(a["duration"] - b["duration"]) <= 3):
                            cluster.update((id(a), id(b)))
                rows = sorted((s for s in same if id(s) in cluster), key=lambda s: s["track"] or 0)
                if rows:
                    self.summary["duplicates"].append({"playlist": p["name"], "title": rows[0]["title"],
                                                       "artist": ", ".join(rows[0]["artists"]),
                                                       "tracks": [s["track"] for s in rows]})

    def cleanup_staging(self):
        for sub in ("audio", "work"):
            shutil.rmtree(config.STAGING / sub, ignore_errors=True)
