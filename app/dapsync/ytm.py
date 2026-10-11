"""ytmusicapi without login, called per video (SPEC §4.1)."""
import re
import threading

from ytmusicapi import YTMusic

from .match import clock_seconds

_local = threading.local()


def _client():
    if not hasattr(_local, "ytm"):
        _local.ytm = YTMusic()
    return _local.ytm


def _largest(thumbs):
    if isinstance(thumbs, dict):
        thumbs = thumbs.get("thumbnails") or []
    thumbs = [t for t in thumbs or [] if t.get("url")]
    if not thumbs:
        return None
    return max(thumbs, key=lambda t: (t.get("width") or 0) * (t.get("height") or 0))["url"]


def art_url(url):
    """Song art at 600x600 when it is a googleusercontent image (official audio)."""
    if url and "googleusercontent.com" in url:
        return re.sub(r"=w\d+-h\d+.*$", "=w600-h600-l90-rj", url)
    return url


def watch(video_id):
    """The song for video_id, or None when YouTube answers with a different video (blocked IDs get filler)."""
    w = _client().get_watch_playlist(videoId=video_id, limit=1)
    tracks = w.get("tracks") or []
    if not tracks or tracks[0].get("videoId") != video_id:
        return None
    t = tracks[0]
    return {"title": t.get("title") or "", "artists": [a["name"] for a in t.get("artists") or [] if a.get("name")],
            "video_type": t.get("videoType"), "thumbnail_url": art_url(_largest(t.get("thumbnail"))),
            "length": clock_seconds(t.get("length"))}


def search_songs(query):
    return _client().search(query, filter="songs", limit=5) or []


def result_meta(r):
    """Tag fields of a search result."""
    return {"title": r.get("title") or "", "artists": [a["name"] for a in r.get("artists") or [] if a.get("name")],
            "thumbnail_url": art_url(_largest(r.get("thumbnails"))), "duration": r.get("duration_seconds")}


def playlist_cover_url(playlist_id):
    """The YouTube Music cover of a public or unlisted playlist (signed URL, SPEC §5.2)."""
    p = _client().get_playlist(playlist_id, limit=1)
    return art_url(_largest(p.get("thumbnails")))
