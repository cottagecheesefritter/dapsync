"""Strict song matching for music-video counterparts and blocked-song replacements (SPEC §4.3)."""
import re
import unicodedata

# A bracketed part is dropped when it is one of these, or starts with a featuring credit.
_DROP = re.compile(r"official|video|audio|lyric|visuali[sz]er|remaster|\bhd\b|\b4k\b|\bmv\b", re.I)
_FEAT = re.compile(r"^\s*(feat\.?|ft\.?|featuring|with)\s", re.I)
_BRACKET = re.compile(r"[\(\[]([^\)\]]*)[\)\]]")
_REMASTER_TAIL = re.compile(r"\s-\s.*remaster.*$", re.I)
_ISO_DURATION = re.compile(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?")

ATV = "MUSIC_VIDEO_TYPE_ATV"
OMV = "MUSIC_VIDEO_TYPE_OMV"
UGC = "MUSIC_VIDEO_TYPE_UGC"


def norm_title(title, artists=()):
    """NFKC, casefold, drop video/feat. brackets and a trailing '- … Remaster', remove punctuation."""
    t = unicodedata.normalize("NFKC", title or "")
    if " - " in t:  # "Artist - Title" uploads
        left, right = t.split(" - ", 1)
        if any(left.strip().casefold() == a.casefold() for a in artists):
            t = right
    t = _BRACKET.sub(lambda m: "" if _DROP.search(m[1]) or _FEAT.match(m[1]) else m[0], t)
    t = _REMASTER_TAIL.sub("", t)
    return " ".join(re.sub(r"[^\w]+", " ", t.casefold()).split())


def iso_seconds(iso):
    m = _ISO_DURATION.fullmatch(iso or "")
    if not m:
        return None
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def clock_seconds(text):
    """'4:58' or '1:02:03' to seconds."""
    try:
        parts = [int(p) for p in (text or "").split(":")]
    except ValueError:
        return None
    if not parts:
        return None
    total = 0
    for p in parts:
        total = total * 60 + p
    return total


def from_description(desc):
    """YouTube's auto-generated Art Track description: 'Provided to YouTube by …', then 'Title · Artist · …'."""
    if not (desc or "").startswith("Provided to YouTube by"):
        return None
    parts = [p.strip() for p in desc.split("\n\n")]
    if len(parts) < 2 or "·" not in parts[1]:
        return None
    title, *artists = [x.strip() for x in parts[1].split("·")]
    artists = [a for a in artists if a]
    if not title or not artists:
        return None
    return {"title": title, "artists": artists}


def channel_artist(channel):
    """Channel name minus ' - Topic' / 'VEVO'."""
    c = (channel or "").strip()
    c = re.sub(r"\s*-\s*Topic$", "", c)
    c = re.sub(r"\s*VEVO$", "", c, flags=re.I)
    return c.strip() or channel or ""


def split_artist_title(title):
    """'Artist - Title' to (artist, title); None when the title has no ' - '."""
    if " - " not in (title or ""):
        return None
    left, right = title.split(" - ", 1)
    if left.strip() and right.strip():
        return left.strip(), right.strip()
    return None


def best_match(results, *, exclude, title, artists, duration, min_delta, max_delta):
    """First search result that is official audio with the same title, a shared artist, and a length
    within [duration + min_delta, duration + max_delta]."""
    want = norm_title(title, artists)
    names = {a.casefold() for a in artists}
    if not want or not names or duration is None:
        return None
    for r in results[:5]:
        if not r.get("videoId") or r["videoId"] == exclude:
            continue
        if r.get("videoType") not in (None, ATV):
            continue
        r_artists = [a["name"] for a in r.get("artists") or [] if a.get("name")]
        if norm_title(r.get("title"), r_artists) != want:
            continue
        if not {a.casefold() for a in r_artists} & names:
            continue
        secs = r.get("duration_seconds")
        if secs is None or not (min_delta <= secs - duration <= max_delta):
            continue
        return r
    return None


# ---- looser matching: an opt-in fallback the user reviews (SPEC §4.3) ----

# Versions a looser match must not pick up unless the entry itself is that kind of version.
_OTHER_VERSION = re.compile(r"\b(live|remix|performance|acoustic|karaoke|instrumental|cover|slowed|sped|"
                            r"reverb|nightcore|8d|mashup|demo|edit|extended|acapella|a cappella)\b", re.I)
_DASH_TAIL = re.compile(r"\s[-–—]\s.*$")


def norm_artist(name):
    """'M.M. Keeravaani' and 'M. M. Keeravaani' compare equal: NFKC, casefold, letters and digits only."""
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", name or "").casefold())


def core_title(title):
    """The title without any bracketed part or ' - …' tail, normalized: 'Für Elise - Morbius (Epic Trailer
    Version)' -> 'für elise'."""
    t = unicodedata.normalize("NFKC", title or "")
    prev = None
    while prev != t:  # nested or repeated brackets
        prev, t = t, _BRACKET.sub(" ", t)
    t = _DASH_TAIL.sub("", t)
    return " ".join(re.sub(r"[^\w]+", " ", t.casefold()).split())


def loose_match(results, *, exclude, title, artists, duration):
    """Best looser candidate for a song the strict rule couldn't place, or None.

    Accepts official audio by an artist in common (punctuation ignored) whose title equals the entry's once
    bracketed parts and a ' - …' tail are dropped, and that isn't a live/remix/karaoke/… version the entry
    isn't. Returns {"result", "delta", "same_length"}: same length means within ±3 s, i.e. very likely the same
    recording; otherwise the user sees how much longer or shorter it is. Prefers same length, then the
    smallest difference.
    """
    want = core_title(title)
    names = {norm_artist(a) for a in artists} - {""}
    if not want or not names:
        return None
    entry_kinds = {m.casefold() for m in _OTHER_VERSION.findall(title or "")}
    best = None
    for r in results:
        if not r.get("videoId") or r["videoId"] == exclude or r.get("videoType") not in (None, ATV):
            continue
        r_artists = [a["name"] for a in r.get("artists") or [] if a.get("name")]
        if not {norm_artist(a) for a in r_artists} & names or core_title(r.get("title")) != want:
            continue
        if {m.casefold() for m in _OTHER_VERSION.findall(r.get("title") or "")} - entry_kinds:
            continue
        secs = r.get("duration_seconds")
        if secs is None:
            continue
        delta = secs - duration if duration is not None else None
        same = delta is not None and abs(delta) <= 3
        key = (not same, abs(delta) if delta is not None else 10**6)
        if best is None or key < best[0]:
            best = (key, {"result": r, "delta": delta, "same_length": same})
    return best and best[1]
