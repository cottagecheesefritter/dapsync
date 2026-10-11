"""FAT32/exFAT-safe names (SPEC §5, §5.1)."""
import re
import unicodedata

SEGMENT_BYTES = 120
PATH_CHARS = 240
_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')


def truncate_bytes(s, limit):
    b = s.encode("utf-8")
    if len(b) <= limit:
        return s
    return b[:limit].decode("utf-8", "ignore")


def clean(name):
    """Strip characters FAT/exFAT can't store, and trailing dots and spaces."""
    s = unicodedata.normalize("NFC", name or "")
    s = _INVALID.sub("", s)
    s = " ".join(s.split())
    return s.rstrip(". ")


def folder_name(playlist_name, suffix=""):
    base = truncate_bytes(clean(playlist_name), SEGMENT_BYTES - len(suffix.encode())).rstrip(". ")
    return (base or "Playlist") + suffix


def file_stem(artists, title, room=SEGMENT_BYTES):
    """'<Artist> - <Title>' within `room` bytes: all artists, else the first artist, then a shorter title."""
    title = clean(title) or "Unknown title"
    names = [clean(a) for a in artists if clean(a)] or ["Unknown artist"]
    stem = f"{', '.join(names)} - {title}"
    if len(stem.encode()) <= room:
        return stem
    stem = f"{names[0]} - {title}"
    if len(stem.encode()) <= room:
        return stem
    head = truncate_bytes(f"{names[0]} - ", room // 2)
    return truncate_bytes(head + title, room).rstrip(". ") or "Track"


def with_suffix(stem, n):
    return stem if n < 2 else f"{stem} ({n})"
