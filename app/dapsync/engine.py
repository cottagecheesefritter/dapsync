"""Application state and background jobs: device watch, update check, prepare (phase 1-2), sync (phase 3)."""
import json
import logging
import subprocess
import sys
import threading
import time
from collections import deque

from . import config, covers, device, manifest, plan, resolve
from .db import DB, now
from .manifest import Manifest
from .sync import PART, SyncRun
from .youtube import ApiError, AuthError, YouTube

log = logging.getLogger("dapsync.engine")


class Busy(Exception):
    pass


class Engine:
    def __init__(self, db=None):
        self.db = db or DB()
        self.yt = YouTube(self.db, on_change=self.bump)
        self.udisks = device.UDisks()
        self.lock = threading.RLock()
        self.job_lock = threading.Lock()
        self.version = 0
        self.logs = deque(maxlen=500)
        self.log_seq = 0
        self.device = {"status": "none"}
        self.check = {"status": "idle", "at": None, "changes": None, "error": None, "resolving": None}
        self.job = None
        self.ctx = None
        self.run = None
        self.loose = None  # looser-match results awaiting review
        self.banner = None
        self.lib = None
        self.warm_cancel = threading.Event()
        self.check_gen = 0
        self.diff_again = False
        self.prep_cancel = threading.Event()
        self.ytdlp_version = None
        last = self.db.one("SELECT run_id, summary, ended FROM runs WHERE summary IS NOT NULL "
                           "ORDER BY run_id DESC LIMIT 1")
        self.last_run = last and {"run_id": last["run_id"], "ended": last["ended"],
                                  **json.loads(last["summary"])}

    def start(self):
        threading.Thread(target=self._detect_ytdlp, daemon=True).start()
        threading.Thread(target=self._device_loop, daemon=True, name="device").start()

    # ---- state and events ----

    def bump(self):
        with self.lock:
            self.version += 1

    def emit(self, level, msg):
        with self.lock:
            self.log_seq += 1
            self.logs.append({"seq": self.log_seq, "t": time.strftime("%H:%M:%S"), "level": level, "msg": msg})
            self.version += 1
        (log.warning if level == "error" else log.info)(msg)

    def update_job(self, **kw):
        with self.lock:
            if self.job is not None:
                self.job.update(kw)
            self.version += 1

    def set_banner(self, msg):
        self.banner = msg
        self.bump()

    def switches(self):
        return {pid: (None if r["sync_enabled"] is None else bool(r["sync_enabled"]))
                for pid, r in self.db.playlists().items()}

    def snapshot(self):
        with self.lock:
            d = self.device
            dev = {"status": d["status"], "can_mount": self.udisks.available}
            if d["status"] in ("registered", "unregistered"):
                dev.update(free_bytes=d.get("free_bytes"), total_bytes=d.get("total_bytes"), fstype=d.get("fstype"),
                           mount=device.container_to_host(d["root"]) or str(d["root"]))
            if d["status"] == "registered":
                row = self.db.one("SELECT * FROM devices WHERE device_id=?", (d["device"]["device_id"],)) or {}
                dev.update(device_id=d["device"]["device_id"], label=d["device"].get("label"),
                           last_sync=row.get("last_sync"))
            if d["status"] == "v1_unmounted":
                dev.update(device=d["v1"]["device"])
            job = dict(self.job) if self.job else None
            return {
                "version": self.version,
                "auth": {"configured": self.yt.configured, "connected": self.yt.connected,
                         "login": self.yt.login, "error": self.yt.login_error},
                "device": dev,
                "check": dict(self.check),
                "job": job,
                "last_run": self.last_run,
                "banner": self.banner,
                "ytdlp": self.ytdlp_version,
                "cookies": config.COOKIES.exists(),
                "log_seq": self.log_seq,
            }

    def logs_since(self, seq):
        with self.lock:
            return [x for x in self.logs if x["seq"] > seq]

    def _detect_ytdlp(self):
        try:
            out = subprocess.run([sys.executable, "-m", "yt_dlp", "--version"], capture_output=True, text=True,
                                 timeout=60)
            self.ytdlp_version = out.stdout.strip() or None
        except Exception as e:
            log.warning("yt-dlp --version: %s", e)
        self.bump()

    # ---- device ----

    def _device_loop(self):
        last_key = None
        while True:
            try:
                s = device.scan()
                if s["status"] == "none" and self.udisks.available:
                    try:
                        v1 = self.udisks.find_v1()
                    except Exception as e:
                        log.debug("udisks: %s", e)
                        v1 = None
                    if v1 and not v1["mount_points"]:
                        s = {"status": "v1_unmounted", "v1": v1}
                if s["status"] in ("registered", "unregistered"):
                    s.update(device.space(s["root"]))
                key = (s["status"], str(s.get("root")), (s.get("device") or {}).get("device_id"))
                with self.lock:
                    old = self.device
                    self.device = s
                    if key != last_key or old.get("free_bytes") != s.get("free_bytes"):
                        self.version += 1
                if key != last_key:
                    last_key = key
                    log.info("device: %s %s", s["status"], s.get("root") or "")
                    if s["status"] == "registered":
                        self._on_connect(s)
                    elif self.job and self.job.get("phase") == "wizard":
                        self.abandon()
            except Exception:
                log.exception("device watch")
            time.sleep(2)

    def _on_connect(self, s):
        root, dev = s["root"], s["device"]
        self.db.execute("INSERT INTO devices(device_id, label, last_seen) VALUES(?,?,?) ON CONFLICT(device_id) "
                        "DO UPDATE SET label=excluded.label, last_seen=excluded.last_seen",
                        (dev["device_id"], dev.get("label"), now()))
        try:
            m = Manifest.load(root, dev["device_id"])
            fixed = m.recover(save=True)
            if fixed:
                self.emit("info", f"Brought the card's manifest up to date ({fixed} changes)")
        except (OSError, ValueError) as e:
            self.set_banner(f"Can't read the card's manifest: {e}")
            return
        # Leftovers of an interrupted sync (SPEC §6.3).
        for mp in m.playlists.values():
            if mp.get("folder") and (root / mp["folder"]).is_dir():
                for p in (root / mp["folder"]).glob(f"*{PART}"):
                    p.unlink(missing_ok=True)
        (root / ".dapsync" / "manifest.json.tmp").unlink(missing_ok=True)
        # A new machine: take the Sync switches from the card (SPEC §5).
        if not any(r["sync_enabled"] is not None for r in self.db.playlists().values()):
            imported = 0
            for pid, mp in m.playlists.items():
                if "sync" in mp:
                    self.db.upsert_playlist(pid, name=mp.get("name"), sync_enabled=int(bool(mp["sync"])))
                    imported += 1
            if imported:
                self.emit("info", f"Imported {imported} Sync switches from the card")
        self.start_check(force=True)

    def current_card(self):
        d = self.device
        if d["status"] != "registered":
            raise Busy("V1 not connected")
        return d["root"], d["device"]["device_id"]

    def register(self, label):
        d = self.device
        if d["status"] != "unregistered":
            raise Busy("No unregistered storage is connected")
        dev = manifest.register(d["root"], (label or "TempoTec V1").strip()[:60])
        self.emit("info", f"Registered {dev['label']}")

    def mount(self):
        d = self.device
        if d["status"] != "v1_unmounted":
            raise Busy("No unmounted V1 found")
        try:
            path = self.udisks.mount(d["v1"]["block"])
        except Exception as e:
            if device.is_not_authorized(e):
                raise Busy("The host didn't allow DapSync to mount the V1. Mount it from the file manager, "
                           "or install the polkit rule from the README once.") from e
            raise Busy(f"Mount failed: {getattr(e, 'name', '')} {e}") from e
        self.emit("info", f"Mounted the V1 at {path}")
        if not device.host_to_container(path):
            self.set_banner(f"The V1 was mounted at {path}, outside DAPSYNC_MEDIA_ROOT, so DapSync can't see it.")

    def eject(self):
        if self.job and self.job.get("kind") == "sync" and self.job.get("phase") != "summary":
            raise Busy("A sync is running")
        d = self.device
        if d["status"] not in ("registered", "unregistered"):
            raise Busy("Nothing to eject")
        res = device.eject(self.udisks, d["root"])
        self.emit("info" if res["ok"] else "error", res["message"])
        return res

    # ---- YouTube library ----

    def fetch_library(self):
        pls = self.yt.owned_playlists()
        lib = [{**p, "entries": self.yt.playlist_items(p["id"])} for p in pls]
        t = now()
        for p in lib:
            self.db.upsert_playlist(p["id"], name=p["name"], privacy=p["privacy"], item_count=len(p["entries"]),
                                    thumbnail_url=p["thumbnail_url"], last_seen=t)
        self.db.execute("DELETE FROM entries")
        self.db.executemany("INSERT OR REPLACE INTO entries(playlist_id, video_id, added_at, position, title) "
                            "VALUES(?,?,?,?,?)",
                            [(p["id"], e["video_id"], e["added_at"], e["position"], e["title"])
                             for p in lib for e in p["entries"]])
        self.db.put("owned", [p["id"] for p in lib])
        self.lib = lib
        return lib

    def relevant_items(self, lib):
        """Entries of synced and new playlists: {videoId: playlist item title}."""
        sw = self.switches()
        return {e["video_id"]: e["title"] for p in lib if sw.get(p["id"]) is not False for e in p["entries"]}

    def recompute_changes(self):
        if not (self.lib and self.device["status"] == "registered"):
            return
        root, device_id = self.current_card()
        m = Manifest.load(root, device_id)
        m.recover(save=False)
        with self.lock:
            self.check["changes"] = plan.changes(self.lib, self.switches(), m.data)
            self.version += 1

    def start_check(self, force=False):
        if self.check["status"] == "running":
            # A card connected mid-check: redo the diff once this check has the library.
            self.diff_again = self.diff_again or force
            return False
        if not self.yt.connected:
            return False
        if self.job and self.job.get("kind") == "sync" and self.job.get("phase") != "summary":
            return False
        at = self.check.get("at_ts") or 0
        if not force and time.time() - at < 120:
            return False
        with self.lock:
            self.check_gen += 1
            self.check.update(status="running", error=None)
            self.version += 1
        # Interrupt a running pre-check: its lookups are saved, and this check resumes it after the diff.
        self.warm_cancel.set()
        threading.Thread(target=self._check, args=(self.check_gen,), daemon=True, name="check").start()
        return True

    def _check(self, gen):
        """Fetch YouTube, diff against the card (no lookups), then pre-check new songs in the background."""
        def mine():
            return gen == self.check_gen

        try:
            with self.job_lock:
                self.warm_cancel.clear()
                lib = self.fetch_library()
                m = None
                if self.device["status"] == "registered":
                    root, device_id = self.current_card()
                    m = Manifest.load(root, device_id)
                    m.recover(save=False)
                ch = plan.changes(lib, self.switches(), m.data) if m else None
                if self.diff_again:
                    self.diff_again = False
                    if self.device["status"] == "registered":
                        root, device_id = self.current_card()
                        m = Manifest.load(root, device_id)
                        m.recover(save=False)
                        ch = plan.changes(lib, self.switches(), m.data)
                with self.lock:
                    if mine():
                        self.check.update(status="done", at=now(), at_ts=time.time(), changes=ch)
                        self.banner = None
                    self.version += 1
                for p in lib:
                    if p["privacy"] == "private":
                        self.db.upsert_playlist(p["id"], has_custom_cover=int(self.yt.has_custom_cover(p["id"])))
                covers.resolve_all(lib, self.db)
                self.bump()
                # Look songs up ahead of the Sync click (read-only, cached). A Sync click takes priority.
                if self.job and self.job.get("kind") == "prepare":
                    return
                items = self.relevant_items(lib)

                def prog(done, total):
                    with self.lock:
                        if mine():
                            self.check["resolving"] = {"done": done, "total": total}
                        self.version += 1
                resolve.resolve_entries(self.yt, self.db, items, retry_failed=False, progress=prog,
                                        cancel=self.warm_cancel)
        except resolve.Cancelled:
            pass
        except (AuthError, ApiError, Busy) as e:
            with self.lock:
                if mine():
                    self.check.update(status="error", error=str(e))
        except Exception as e:
            log.exception("update check")
            with self.lock:
                if mine():
                    self.check.update(status="error", error=f"{type(e).__name__}: {e}")
        finally:
            with self.lock:
                if mine():
                    self.check["resolving"] = None
                    if self.check["status"] == "running":
                        self.check["status"] = "done"
                self.version += 1
            if self.diff_again:  # a card connected after this check's diff
                self.diff_again = False
                try:
                    self.recompute_changes()
                except Exception as e:
                    log.warning("recompute after connect: %s", e)

    # ---- Sync: prepare (phase 1 + plan), run (phase 3) ----

    def busy(self):
        return self.job is not None and self.job.get("phase") not in ("summary",)

    def start_prepare(self):
        with self.lock:
            if self.busy():
                raise Busy("A sync is already in progress")
            if not self.yt.connected:
                raise Busy("Connect YouTube first")
            self.current_card()
            job = {"kind": "prepare", "phase": "fetch", "done": 0, "total": 0, "current": []}
            self.job = job
            self.ctx = None
            self.banner = None
            self.version += 1
        self.prep_cancel = cancel = threading.Event()
        threading.Thread(target=self._prepare, args=(cancel, job), daemon=True, name="prepare").start()

    def _prepare(self, cancel, job):
        """Phase 1 and the plan. Only touches self.job while it is still this run's job: a cancelled
        run that finishes late must not clear or advance a newer one."""
        def upd(**kw):
            with self.lock:
                if self.job is job:
                    job.update(kw)
                self.version += 1

        def drop():
            with self.lock:
                if self.job is job:
                    self.job = None
                    self.ctx = None
                self.version += 1

        self.warm_cancel.set()
        try:
            with self.job_lock:
                if cancel.is_set():
                    raise resolve.Cancelled()
                lib = self.fetch_library()
                sw = self.switches()
                upd(phase="resolve")
                tracks = resolve.resolve_entries(
                    self.yt, self.db, self.relevant_items(lib), retry_failed=True, cancel=cancel,
                    progress=lambda d, t: upd(done=d, total=t))
                upd(phase="covers", done=0, total=0)
                cov = covers.resolve_all([p for p in lib if sw.get(p["id"]) is not False], self.db)
                if cancel.is_set():
                    raise resolve.Cancelled()
                root, device_id = self.current_card()
                m = Manifest.load(root, device_id)
                m.recover(save=True)
                pl = plan.build(lib, tracks, sw, m, device.space(root)["free_bytes"])
                with self.lock:
                    if self.job is job and not cancel.is_set():
                        self.ctx = {"lib": lib, "tracks": tracks, "covers": cov, "root": root,
                                    "device_id": device_id, "manifest": m, "plan": pl}
                        job.update(phase="wizard")
                    self.version += 1
        except resolve.Cancelled:
            drop()
        except (AuthError, ApiError, Busy) as e:
            drop()
            self.set_banner(str(e))
        except Exception as e:
            log.exception("prepare")
            drop()
            self.set_banner(f"Sync preparation failed: {type(e).__name__}: {e}")

    def get_plan(self):
        if not (self.ctx and self.job and self.job.get("phase") == "wizard"):
            raise Busy("No plan is ready")
        return self.ctx["plan"]

    def start_sync(self, choices):
        with self.lock:  # check-then-set atomically: two tabs pressing Start must not run two syncs
            pl = self.get_plan()
            need = plan_space(pl, choices)
            if need["after"] < pl["reserve_bytes"]:
                raise Busy(f"Need {need['adds'] / 1e9:.1f} GB, the card has {need['free'] / 1e9:.1f} GB free.")
            run = self.run = SyncRun(self, self.ctx, choices)
            self.job = {"kind": "sync", "phase": "running", "done": 0, "total": 0, "current": []}
            self.version += 1
        threading.Thread(target=self._run, args=(run,), daemon=True, name="sync").start()

    def _run(self, run):
        try:
            run_id, summary = run.run()
        except Exception as e:
            log.exception("sync")
            run_id, summary = None, {"status": "failed", "error": f"{type(e).__name__}: {e}"}
        with self.lock:
            self.last_run = {"run_id": run_id, "ended": now(), **summary}
            self.job = {"kind": "sync", "phase": "summary", "run_id": run_id}
            self.ctx = None
            self.run = None
            self.version += 1
        self.emit("info" if summary["status"] == "done" else "error", f"Sync {summary['status']}")
        self.start_check(force=True)

    def cancel(self):
        job = self.job
        if not job:
            return
        if job["kind"] == "prepare":
            self.prep_cancel.set()
            with self.lock:
                self.job = None
                self.ctx = None
                self.version += 1
        elif job["kind"] == "sync" and self.run:
            self.run.cancel()
            self.update_job(phase="cancelling")
        elif job["kind"] == "loose":
            self.close_loose()

    def abandon(self):
        """Leave the wizard: nothing was written, new playlists stay new."""
        with self.lock:
            if self.job and self.job.get("phase") in ("wizard", "summary"):
                self.job = None
                self.ctx = None
            self.version += 1

    # ---- looser match: an opt-in fallback for skipped songs (SPEC §4.3) ----

    def loose_targets(self):
        """Skipped songs in synced playlists with enough metadata to search: {entry: {track, base, playlists}}."""
        sw = self.switches()
        names = {pid: r["name"] for pid, r in self.db.playlists().items()}
        rows = self.db.all("SELECT playlist_id, video_id FROM entries")
        tracks = self.db.tracks({r["video_id"] for r in rows})
        out = {}
        for r in rows:
            t = tracks.get(r["video_id"])
            if not (sw.get(r["playlist_id"]) and t) or t["meta"].get("skip") not in ("blocked", "unavailable"):
                continue
            base = t["meta"].get("blocked_tags") or t["meta"].get("tags") or {"title": t["title"], "artists": t["artists"]}
            if not base.get("title") or not base.get("artists") or base["title"] in resolve.DELETED_TITLES:
                continue
            x = out.setdefault(r["video_id"], {"track": t, "base": base, "playlists": []})
            x["playlists"].append(names.get(r["playlist_id"]) or r["playlist_id"])
        return out

    def start_loose(self):
        with self.lock:
            if self.busy():
                raise Busy("Wait for the current task to finish")
            job = {"kind": "loose", "phase": "searching", "done": 0, "total": 0, "current": []}
            self.job = job
            self.loose = None
            self.version += 1
        threading.Thread(target=self._loose, args=(job,), daemon=True, name="loose").start()

    def _loose(self, job):
        def upd(**kw):
            with self.lock:
                if self.job is job:
                    job.update(kw)
                self.version += 1
        try:
            targets = self.loose_targets()
            upd(total=len(targets))
            results = []
            for i, (vid, x) in enumerate(targets.items()):
                if self.job is not job:  # closed or cancelled
                    return
                base, t = x["base"], x["track"]
                upd(current=[f"{', '.join(base['artists'])} - {base['title']}"])
                try:
                    hit = resolve.find_loose(base["title"], base["artists"], t.get("duration"), vid)
                except Exception as e:
                    log.warning("looser search for %s: %s", vid, e)
                    hit = None
                results.append({"entry": vid, "title": base["title"], "artists": base["artists"],
                                "duration": t.get("duration"), "playlists": x["playlists"],
                                "reason": t["meta"].get("skip"), "candidate": hit})
                upd(done=i + 1)
            # Same-length candidates first, then other lengths by difference, then songs with no candidate.
            results.sort(key=lambda r: (r["candidate"] is None,
                                        not (r["candidate"] or {}).get("same_length"),
                                        abs((r["candidate"] or {}).get("delta") or 0)))
            with self.lock:
                if self.job is job:
                    self.loose = results
                    job.update(phase="review", current=[])
                self.version += 1
        except Exception as e:
            log.exception("looser match")
            with self.lock:
                if self.job is job:
                    self.job = None
                self.version += 1
            self.set_banner(f"Looser match failed: {type(e).__name__}: {e}")

    def get_loose(self):
        if not (self.job and self.job.get("kind") == "loose" and self.job.get("phase") == "review"):
            raise Busy("No looser matches to review")
        return self.loose or []

    def apply_loose(self, accept):
        """Save the approved candidates as these songs' sources, then open the pre-flight to add them."""
        accept = set(accept)
        with self.lock:
            results = self.get_loose()
            chosen = [r for r in results if r["candidate"] and r["entry"] in accept]
            for r in chosen:
                t = self.db.tracks([r["entry"]]).get(r["entry"])
                if not t:
                    continue
                c = r["candidate"]
                meta = dict(t["meta"], skip=None, loose_approved=True,
                            tags={k: c[k] for k in ("title", "artists", "thumbnail_url", "duration")})
                # retry=False: the next sync's lookups must not undo the approval.
                self.db.save_track(dict(t, source_video_id=c["video_id"], source_kind="replacement", retry=False,
                                        meta=meta))
            self.job = None
            self.loose = None
            self.version += 1
        self.emit("info", f"Approved {len(chosen)} looser matches")
        opened = False
        if chosen and self.device["status"] == "registered" and self.yt.connected:
            self.start_prepare()
            opened = True
        return {"approved": len(chosen), "preflight": opened}

    def close_loose(self):
        with self.lock:
            if self.job and self.job.get("kind") == "loose":
                self.job = None
                self.loose = None
            self.version += 1

    # ---- settings ----

    def playlists(self):
        owned = self.db.get("owned") or []
        rows = self.db.playlists()
        out = []
        for pid in owned:
            r = rows.get(pid)
            if not r:
                continue
            hint = None
            if r["privacy"] == "private" and r["has_custom_cover"]:
                hint = "Has a custom cover, but the playlist is private: make it public or unlisted on YouTube to use it."
            out.append({"id": pid, "name": r["name"], "count": r["item_count"], "privacy": r["privacy"],
                        "sync": None if r["sync_enabled"] is None else bool(r["sync_enabled"]),
                        "cover_source": r["cover_source"], "cover_sha1": r["cover_sha1"], "hint": hint})
        return out

    def set_switch(self, pid, on):
        if pid in config.SYSTEM_PLAYLISTS or pid not in (self.db.get("owned") or []):
            raise Busy("Unknown playlist")
        self.db.upsert_playlist(pid, sync_enabled=int(bool(on)))
        try:
            self.recompute_changes()
        except Exception as e:
            log.warning("recompute: %s", e)
        self.bump()


def plan_space(pl, choices):
    """Bytes after the sync for the wizard choices: free + removals − adds (SPEC §5)."""
    new = choices.get("new", {})
    adds = sum(p["bytes"] for p in pl["synced"])
    adds += sum(p["bytes"] for p in pl["new_playlists"] if new.get(p["id"], p["default"]))
    frees = sum(d["bytes"] for d in pl["deleted_playlists"] if choices.get("delete", {}).get(d["id"]))
    remove = choices.get("remove", {})
    frees += sum(f["size"] for g in pl["removals"] for f in g["files"] if remove.get(f["path"], True))
    return {"adds": adds, "frees": frees, "free": pl["free_bytes"], "after": pl["free_bytes"] + frees - adds}
