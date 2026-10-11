"""The diff between YouTube, the Sync switches and the card (SPEC §6.2, §6.3)."""
from . import config, match

SONG_KINDS = {"official-audio", "counterpart", "replacement"}
PERSISTENT_SKIPS = {"unavailable", "blocked"}


def order_entries(entries):
    """Newest first by date added; undated entries after them in YouTube order (position 0 = newest)."""
    dated = sorted((e for e in entries if e.get("added_at")),
                   key=lambda e: (e["added_at"], -e["position"]), reverse=True)
    undated = sorted((e for e in entries if not e.get("added_at")), key=lambda e: e["position"])
    return dated + undated


def est_bytes(seconds):
    return int((seconds or 0) * config.BYTES_PER_SECOND)


def is_song(track):
    return bool(track) and (track.get("source_kind") in SONG_KINDS
                            or track.get("video_type") in (match.ATV, match.OMV)
                            or track["meta"].get("skip") == "blocked")


def playlist_work(pl, tracks, files):
    """What one synced playlist should hold, newest first.

    Returns (items, unmatched) where items are dicts with `path` (an existing file kept as-is)
    or `add` (a source to download), and unmatched are existing files no entry accounts for.
    One file per source: a source appearing twice is one item, at the newer position.
    """
    by_source, by_entry = {}, {}
    for path, f in files.items():
        by_source.setdefault(f["source_video_id"], path)
        by_entry.setdefault(f["entry_video_id"], path)
    items, used_paths, used_sources = [], set(), set()
    for e in order_entries(pl["entries"]):
        t = tracks.get(e["video_id"])
        src = t and t.get("source_video_id")
        path = (src and by_source.get(src)) or by_entry.get(e["video_id"])
        if path:
            if path in used_paths:
                continue
            used_paths.add(path)
            used_sources.add(files[path]["source_video_id"])
            items.append({"entry": e["video_id"], "path": path, "source": files[path]["source_video_id"]})
        elif src and src not in used_sources:
            used_sources.add(src)
            tags = t["meta"].get("tags") or {}
            items.append({"entry": e["video_id"], "add": True, "source": src, "kind": t["source_kind"],
                          "tags": tags, "duration": tags.get("duration") or t.get("duration") or 0})
    unmatched = [p for p in files if p not in used_paths]
    return items, unmatched


def files_by_playlist(manifest_files):
    out = {}
    for path, f in manifest_files.items():
        out.setdefault(f["playlist_id"], {})[path] = f
    return out


def changes(lib, switches, manifest):
    """The update check (SPEC §6.2): YouTube vs the card's last-sync snapshot, no lookups."""
    owned = {p["id"]: p for p in lib}
    mp = manifest["playlists"] if manifest else {}
    fbp = files_by_playlist(manifest["files"]) if manifest else {}
    out = {"new": [], "deleted": [], "switched_off": [], "switched_on": [], "renamed": [], "playlists": []}
    for pid, p in owned.items():
        sw = switches.get(pid)
        m = mp.get(pid) or {}
        if sw is None:
            out["new"].append({"id": pid, "name": p["name"], "count": len(p["entries"])})
            continue
        if not sw:
            if fbp.get(pid):
                out["switched_off"].append({"id": pid, "name": p["name"], "files": len(fbp[pid])})
            continue
        if m and m.get("sync") is False:
            out["switched_on"].append({"id": pid, "name": p["name"]})
        if m.get("folder") and m.get("name") != p["name"]:
            out["renamed"].append({"id": pid, "old": m.get("name"), "name": p["name"]})
        snap = {e["video_id"] for e in m.get("entries", [])}
        now = {e["video_id"] for e in p["entries"]}
        added, removed = len(now - snap), len(snap - now)
        if added or removed:
            out["playlists"].append({"id": pid, "name": p["name"], "added": added, "removed": removed})
    for pid, m in mp.items():
        if pid not in owned and (fbp.get(pid) or m.get("folder")):
            out["deleted"].append({"id": pid, "name": m.get("name"), "files": len(fbp.get(pid, {}))})
    out["updates"] = any(out[k] for k in ("new", "deleted", "switched_off", "switched_on", "renamed", "playlists"))
    return out


def build(lib, tracks, switches, manifest, free_bytes):
    """Everything the wizard shows (SPEC §6.3 phase 2). The client sums the totals for its choices."""
    owned = {p["id"]: p for p in lib}
    fbp = files_by_playlist(manifest.files)
    plan = {"new_playlists": [], "deleted_playlists": [], "removals": [], "synced": [], "renames": [],
            "free_bytes": free_bytes, "reserve_bytes": config.SPACE_RESERVE}

    def adds_summary(p, items):
        adds = [i for i in items if i.get("add")]
        return {"id": p["id"], "name": p["name"], "adds": len(adds),
                "bytes": sum(est_bytes(i["duration"]) for i in adds),
                "counterparts": sum(1 for i in adds if i["kind"] == "counterpart"),
                "replacements": sum(1 for i in adds if i["kind"] == "replacement")}

    for pid, p in owned.items():
        sw = switches.get(pid)
        files = fbp.get(pid, {})
        if sw is None:
            items, _ = playlist_work(p, tracks, {})
            songs = sum(1 for e in p["entries"] if is_song(tracks.get(e["video_id"])))
            video_pl = bool(p["entries"]) and songs * 2 < len(p["entries"])
            plan["new_playlists"].append({**adds_summary(p, items), "count": len(p["entries"]),
                                          "video_playlist": video_pl, "default": not video_pl})
        elif sw:
            items, unmatched = playlist_work(p, tracks, files)
            plan["synced"].append(adds_summary(p, items))
            if unmatched:
                plan["removals"].append(_removal_group(p, "removed", unmatched, files))
            m = manifest.playlists.get(pid) or {}
            if m.get("folder") and m.get("name") != p["name"]:
                plan["renames"].append({"id": pid, "old": m.get("name"), "name": p["name"]})
        elif files:
            plan["removals"].append(_removal_group(p, "switched-off", list(files), files))
    for pid, m in manifest.playlists.items():
        files = fbp.get(pid, {})
        if pid not in owned and (files or m.get("folder")):
            plan["deleted_playlists"].append({"id": pid, "name": m.get("name"), "files": len(files),
                                              "bytes": sum(f.get("size", 0) for f in files.values())})
    return plan


def _removal_group(p, reason, paths, files):
    rows = sorted(({"path": path, "name": path.rsplit("/", 1)[-1].rsplit(".", 1)[0],
                    "size": files[path].get("size", 0), "orphan_kept": files[path].get("orphan_kept", False)}
                   for path in paths), key=lambda r: r["name"].casefold())
    return {"playlist_id": p["id"], "name": p["name"], "reason": reason, "files": rows}
