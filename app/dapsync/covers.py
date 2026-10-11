"""Images: playlist covers (SPEC §5.2) and embedded song art (SPEC §7)."""
import hashlib
import io
import logging
from concurrent.futures import ThreadPoolExecutor

import requests
from PIL import Image

from . import config, ytm

log = logging.getLogger("dapsync.covers")
_http = requests.Session()


def fetch(url):
    r = _http.get(url, timeout=30)
    if r.status_code == 404 and "/maxresdefault." in url:  # not every video has a maxres thumbnail
        r = _http.get(url.replace("/maxresdefault.", "/hqdefault."), timeout=30)
    r.raise_for_status()
    return r.content


def square_jpeg(data, size=600):
    """Center-cropped square, baseline JPEG."""
    img = Image.open(io.BytesIO(data))
    img = img.convert("RGB")
    w, h = img.size
    s = min(w, h)
    img = img.crop(((w - s) // 2, (h - s) // 2, (w - s) // 2 + s, (h - s) // 2 + s))
    img = img.resize((size, size), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90, progressive=False)
    return buf.getvalue()


def sha1(data):
    return hashlib.sha1(data).hexdigest()


def song_art(url):
    """600x600 JPEG for embedding, or None when there's no usable image."""
    if not url:
        return None
    try:
        return square_jpeg(fetch(url))
    except Exception as e:
        log.warning("song art %s: %s", url, e)
        return None


def resolve_one(p):
    """Cover for one owned playlist: the YouTube Music cover when it is public or unlisted,
    else the newest song's art (the Data API playlist thumbnail)."""
    source, url = None, None
    if p["privacy"] in ("public", "unlisted"):
        try:
            url = ytm.playlist_cover_url(p["id"])
            source = "youtube" if url else None
        except Exception as e:
            log.warning("YouTube Music cover for %s: %s", p["name"], e)
    if not url and p.get("thumbnail_url"):
        source, url = "newest-song", p["thumbnail_url"]
    if not url:
        return None
    try:
        data = square_jpeg(fetch(url))
    except Exception as e:
        log.warning("cover for %s: %s", p["name"], e)
        return None
    return {"source": source, "sha1": sha1(data), "data": data}


def resolve_all(playlists, db):
    """Fetch every playlist's cover into the cover cache and the DB. Returns {playlist_id: cover}."""
    config.COVER_CACHE.mkdir(parents=True, exist_ok=True)
    out = {}
    with ThreadPoolExecutor(4) as ex:
        for p, c in zip(playlists, ex.map(resolve_one, playlists)):
            if not c:
                continue
            path = config.COVER_CACHE / f"{p['id']}.jpg"
            if not path.exists() or sha1(path.read_bytes()) != c["sha1"]:
                path.write_bytes(c["data"])
            db.upsert_playlist(p["id"], cover_source=c["source"], cover_sha1=c["sha1"])
            out[p["id"]] = {"source": c["source"], "sha1": c["sha1"], "path": str(path)}
    return out
