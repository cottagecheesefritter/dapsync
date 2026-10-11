"""Phase 1: Data API facts + ytmusicapi enrichment, then the source for every entry (SPEC §4.3).

Each entry videoId is resolved once and cached in the `tracks` table. Rows marked
`retry` (lookup failed, unavailable, blocked without a match) are resolved again
on the next sync.
"""
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import config, match, ytm
from .db import now

log = logging.getLogger("dapsync.resolve")

DELETED_TITLES = {"Deleted video", "Private video"}


class Cancelled(Exception):
    pass


def region_blocked(rr):
    if not rr:
        return False
    if "allowed" in rr:
        return config.REGION not in rr["allowed"]
    return config.REGION in rr.get("blocked", [])


def _video_thumb(snippet):
    th = snippet.get("thumbnails") or {}
    best = th.get("maxres") or th.get("standard") or th.get("high") or th.get("medium") or th.get("default") or {}
    return best.get("url")


def _skip(vid, title, reason, **extra):
    return {"video_id": vid, "title": title, "artists": [], "source_video_id": None, "source_kind": None,
            "retry": True, "meta": {"skip": reason, "entry_title": title}, **extra}


def find_replacement(title, artists, duration, exclude):
    """The same recording under a current videoId: same title, a shared artist, length within ±3 s."""
    if not artists:
        return None
    hit = match.best_match(ytm.search_songs(f"{artists[0]} {title}"), exclude=exclude, title=title,
                           artists=artists, duration=duration, min_delta=-3, max_delta=3)
    return hit and {"video_id": hit["videoId"], **ytm.result_meta(hit)}


def find_loose(title, artists, duration, exclude):
    """The looser fallback for a song nothing strict could place (SPEC §4.3): searched with the full title and
    with the core title, judged by match.loose_match. Returns {video_id, title, artists, thumbnail_url, duration,
    delta, same_length} or None."""
    if not artists:
        return None
    results, seen = [], set()
    queries = [f"{artists[0]} {title}"]
    core = match.core_title(title)
    if core and core != match.norm_title(title):
        queries.append(f"{artists[0]} {core}")
    for q in queries:
        for r in ytm.search_songs(q):
            if r.get("videoId") not in seen:
                seen.add(r.get("videoId"))
                results.append(r)
    hit = match.loose_match(results, exclude=exclude, title=title, artists=artists, duration=duration)
    if not hit:
        return None
    return {"video_id": hit["result"]["videoId"], **ytm.result_meta(hit["result"]), "delta": hit["delta"],
            "same_length": hit["same_length"]}


def find_counterpart(title, artists, duration, exclude):
    """Official audio of a music video: same title, a shared artist, at most 10 s longer, 60 s shorter."""
    if not artists:
        return None
    hit = match.best_match(ytm.search_songs(f"{artists[0]} {title}"), exclude=exclude, title=title,
                           artists=artists, duration=duration, min_delta=-60, max_delta=10)
    return hit and {"video_id": hit["videoId"], **ytm.result_meta(hit)}


def resolve_one(vid, v, item_title):
    """Resolve one entry from its Data API video resource (None when YouTube didn't return it)."""
    if v is None or item_title in DELETED_TITLES:
        return _skip(vid, item_title, "unavailable")
    sn, cd = v["snippet"], v.get("contentDetails", {})
    duration = match.iso_seconds(cd.get("duration"))
    blocked = region_blocked(cd.get("regionRestriction"))
    desc = match.from_description(sn.get("description"))
    channel = sn.get("channelTitle", "")
    video_thumb = _video_thumb(sn)
    t = {"video_id": vid, "title": sn.get("title", ""), "artists": [], "duration": duration,
         "region_blocked": blocked, "thumbnail_url": video_thumb, "retry": False}
    meta = {"entry_title": sn.get("title", ""), "channel": channel, "skip": None}

    w, lookup_failed = None, False
    try:
        w = ytm.watch(vid)
    except Exception as e:  # network, YouTube changes: tag from the Data API, retry next sync
        log.warning("ytmusicapi lookup failed for %s: %s", vid, e)
        lookup_failed = True
    if w:
        t.update(title=w["title"], artists=w["artists"], video_type=w["video_type"])
        if w["thumbnail_url"]:
            t["thumbnail_url"] = w["thumbnail_url"]

    # Fallback tags from the Data API alone (SPEC §4.1).
    if desc:
        data_tags = {"title": desc["title"], "artists": desc["artists"]}
    else:
        data_tags = {"title": sn.get("title", ""), "artists": [match.channel_artist(channel)]}

    if blocked:
        base = desc or (w and w["artists"] and {"title": w["title"], "artists": w["artists"]}) or data_tags
        try:
            rep = find_replacement(base["title"], base["artists"], duration, vid)
        except Exception as e:
            log.warning("replacement search failed for %s: %s", vid, e)
            rep, lookup_failed = None, True
        meta["blocked_tags"] = base
        if not rep:
            out = _skip(vid, t["title"], "blocked", duration=duration, region_blocked=True,
                        thumbnail_url=t["thumbnail_url"], video_type=t.get("video_type"))
            out["meta"].update(meta, skip="blocked")
            return out
        meta["tags"] = {k: rep[k] for k in ("title", "artists", "thumbnail_url", "duration")}
        return {**t, "source_video_id": rep["video_id"], "source_kind": "replacement", "meta": meta,
                "retry": False}

    tags = {"title": data_tags["title"], "artists": data_tags["artists"], "thumbnail_url": t["thumbnail_url"],
            "duration": duration}
    kind = "official-audio" if desc else "video-audio"
    source = vid
    if w:
        vt = w["video_type"]
        tags.update(title=w["title"], artists=w["artists"] or data_tags["artists"])
        if vt == match.ATV:
            kind = "official-audio"
        elif vt == match.OMV:
            kind = "video-audio"
            try:
                cp = find_counterpart(w["title"], w["artists"], duration or w["length"], vid)
            except Exception as e:
                log.warning("counterpart search failed for %s: %s", vid, e)
                cp, lookup_failed = None, True
            if cp:
                kind, source = "counterpart", cp["video_id"]
                tags = {k: cp[k] for k in ("title", "artists", "thumbnail_url", "duration")}
        else:
            kind = "video-audio"
            split = match.split_artist_title(w["title"]) if vt == match.UGC else None
            if split:
                tags.update(artists=[split[0]], title=split[1])
    elif not desc:
        split = None if channel.endswith(" - Topic") else match.split_artist_title(sn.get("title", ""))
        if split:
            tags.update(artists=[split[0]], title=split[1])
    if kind == "video-audio":
        tags["thumbnail_url"] = video_thumb or tags["thumbnail_url"]
    meta["tags"] = tags
    return {**t, "source_video_id": source, "source_kind": kind, "meta": meta, "retry": lookup_failed}


def resolve_entries(yt, db, items, *, retry_failed, progress=lambda done, total: None, cancel=None):
    """Resolve every entry in `items` ({videoId: playlist item title}) not yet in the cache.

    Returns {videoId: track row} for all of `items`.
    """
    cached = db.tracks(items)
    need = [v for v in items if v not in cached or (retry_failed and cached[v]["retry"])]
    if need:
        log.info("resolving %d of %d entries", len(need), len(items))
        meta = yt.videos([v for v in need if items[v] not in DELETED_TITLES])
        done, lock = 0, threading.Lock()
        progress(0, len(need))
        with ThreadPoolExecutor(config.LOOKUP_WORKERS) as ex:
            futs = {ex.submit(resolve_one, v, meta.get(v), items[v]): v for v in need}
            try:
                for f in as_completed(futs):
                    if cancel is not None and cancel.is_set():
                        raise Cancelled()
                    t = f.result()
                    t["resolved_at"] = now()
                    db.save_track(t)
                    with lock:
                        done += 1
                    progress(done, len(need))
            except BaseException:
                for f in futs:
                    f.cancel()
                raise
        cached = db.tracks(items)
    return cached
