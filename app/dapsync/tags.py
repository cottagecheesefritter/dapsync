"""Tags written by DapSync (SPEC §7): Vorbis comments in .opus, MP4 atoms in .m4a."""
import base64

from mutagen.flac import Picture
from mutagen.mp4 import MP4, MP4Cover
from mutagen.oggopus import OggOpus

from . import config


def _picture_block(jpeg):
    pic = Picture()
    pic.type, pic.mime, pic.desc = 3, "image/jpeg", "Cover"
    pic.width = pic.height = 600
    pic.depth = 24
    pic.data = jpeg
    return base64.b64encode(pic.write()).decode("ascii")


def write(path, *, title, artist, album, track, picture=None):
    """Replace every tag with DapSync's. Saved with mutagen's default padding so later
    renumbering rewrites only the header (SPEC §7)."""
    if path.suffix == ".opus":
        f = OggOpus(path)
        f.tags.clear()
        f["title"], f["artist"], f["album"] = [title], [artist], [album]
        f["albumartist"], f["tracknumber"] = [config.ALBUM_ARTIST], [str(track)]
        if picture:
            f["metadata_block_picture"] = [_picture_block(picture)]
        f.save()
    elif path.suffix == ".m4a":
        f = MP4(path)
        if f.tags is None:
            f.add_tags()
        f.tags.clear()
        f["\xa9nam"], f["\xa9ART"], f["\xa9alb"] = [title], [artist], [album]
        f["aART"], f["trkn"] = [config.ALBUM_ARTIST], [(track, 0)]
        if picture:
            f["covr"] = [MP4Cover(picture, imageformat=MP4Cover.FORMAT_JPEG)]
        f.save()
    else:
        raise ValueError(f"unsupported file type {path.suffix}")


def update(path, *, track=None, album=None):
    """Change the track number and/or album in place."""
    if path.suffix == ".opus":
        f = OggOpus(path)
        if track is not None:
            f["tracknumber"] = [str(track)]
        if album is not None:
            f["album"] = [album]
    else:
        f = MP4(path)
        if track is not None:
            f["trkn"] = [(track, 0)]
        if album is not None:
            f["\xa9alb"] = [album]
    f.save()


def read(path):
    if path.suffix == ".opus":
        f = OggOpus(path)
        return {"title": f.get("title", [""])[0], "artist": f.get("artist", [""])[0],
                "album": f.get("album", [""])[0], "albumartist": f.get("albumartist", [""])[0],
                "track": f.get("tracknumber", [""])[0], "picture": bool(f.get("metadata_block_picture"))}
    f = MP4(path)
    return {"title": f.get("\xa9nam", [""])[0], "artist": f.get("\xa9ART", [""])[0],
            "album": f.get("\xa9alb", [""])[0], "albumartist": f.get("aART", [""])[0],
            "track": str(f.get("trkn", [(0, 0)])[0][0]), "picture": bool(f.get("covr"))}
