"""Unit tests. Run inside the image:  docker compose run --rm --entrypoint python dapsync -m unittest discover /tests"""
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from dapsync import config, match, names, plan, tags


def sine(path, seconds=20, codec="libopus"):
    args = ["-c:a", codec] + (["-b:a", "128k"] if codec == "libopus" else ["-b:a", "160k"])
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
                    *args, "-map_metadata", "-1", str(path)], check=True)


def jpeg(color="red"):
    buf = io.BytesIO()
    Image.new("RGB", (600, 600), color).save(buf, "JPEG", quality=90)
    return buf.getvalue()


class Names(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(names.clean('a<b>c:d"e/f\\g|h?i*j\x01. . '), "abcdefghij")
        self.assertEqual(names.folder_name("scores++"), "scores++")
        self.assertEqual(names.folder_name("Sell Søul Here"), "Sell Søul Here")
        self.assertEqual(names.folder_name("..."), "Playlist")
        self.assertEqual(names.folder_name("x", " (2)"), "x (2)")

    def test_stem_limits(self):
        long_artists = [f"Artist Number {i}" for i in range(12)]
        s = names.file_stem(long_artists, "Title", 111)
        self.assertEqual(s, "Artist Number 0 - Title")
        s = names.file_stem(["Ä" * 80], "Ü" * 80, 111)
        self.assertLessEqual(len(s.encode()), 111)
        self.assertTrue(s.startswith("Ä"))
        self.assertIn("Ü", s)
        self.assertEqual(names.file_stem([], ""), "Unknown artist - Unknown title")


class Matching(unittest.TestCase):
    def test_norm(self):
        n = match.norm_title
        self.assertEqual(n("Song (Official Video)"), n("Song"))
        self.assertEqual(n("Song [Official Audio]"), n("song"))
        self.assertEqual(n("Song (feat. Someone)"), n("Song"))
        self.assertEqual(n("Song - 2011 Remaster"), n("Song"))
        self.assertEqual(n("Artist - Song", ["Artist"]), n("Song"))
        self.assertNotEqual(n("Song (Live)"), n("Song"))
        self.assertEqual(n("Café Déjà Vu!"), "café déjà vu")

    def test_durations(self):
        self.assertEqual(match.iso_seconds("PT4M58S"), 298)
        self.assertEqual(match.iso_seconds("PT1H2M3S"), 3723)
        self.assertEqual(match.clock_seconds("4:58"), 298)

    def test_description(self):
        d = ("Provided to YouTube by Sony Music\n\nSucker for Pain · Lil Wayne · Wiz Khalifa\n\nSuicide Squad"
             "\n\n℗ 2016\n\nReleased on: 2016-06-24")
        self.assertEqual(match.from_description(d), {"title": "Sucker for Pain", "artists": ["Lil Wayne", "Wiz Khalifa"]})
        self.assertIsNone(match.from_description("my upload"))

    def test_best_match_rules(self):
        res = [
            {"videoId": "self", "title": "Song", "artists": [{"name": "A"}], "duration_seconds": 200},
            {"videoId": "omv", "title": "Song", "artists": [{"name": "A"}], "duration_seconds": 200,
             "videoType": match.OMV},
            {"videoId": "other", "title": "Song", "artists": [{"name": "B"}], "duration_seconds": 200},
            {"videoId": "long", "title": "Song", "artists": [{"name": "A"}], "duration_seconds": 215},
            {"videoId": "ok", "title": "Song (Remastered)", "artists": [{"name": "A"}], "duration_seconds": 202},
        ]
        kw = dict(exclude="self", title="Song", artists=["A"], duration=200)
        self.assertEqual(match.best_match(res, min_delta=-3, max_delta=3, **kw)["videoId"], "ok")
        # Counterpart window +10/−60 s: "long" (+15) fails, "ok" passes.
        self.assertEqual(match.best_match(res, min_delta=-60, max_delta=10, **kw)["videoId"], "ok")
        self.assertIsNone(match.best_match(res[:4], min_delta=-3, max_delta=3, **kw))


class Tagging(unittest.TestCase):
    """SPEC §7: renumbering and album renames must rewrite only the header, not the whole file."""

    def check_in_place(self, path):
        tags.write(path, title="Title", artist="A, B", album="Playlist", track=9, picture=jpeg())
        before = path.read_bytes()
        pages = before.count(b"OggS")
        tags.update(path, track=10)
        tags.update(path, track=100, album="A renamed playlist with a much longer name than before")
        after = path.read_bytes()
        self.assertEqual(len(before), len(after), "file size changed: the whole file was rewritten")
        if path.suffix == ".opus":
            self.assertEqual(pages, after.count(b"OggS"), "Ogg page count changed")
            # Audio pages after the header are byte-identical.
            self.assertEqual(before[-50_000:], after[-50_000:])
        t = tags.read(path)
        self.assertEqual((t["track"], t["albumartist"], t["artist"], t["picture"]), ("100", "DapSync", "A, B", True))
        self.assertTrue(t["album"].startswith("A renamed"))

    def test_opus(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "t.opus"
            sine(p)
            self.check_in_place(p)

    def test_m4a(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "t.m4a"
            sine(p, codec="aac")
            self.check_in_place(p)


def entry(vid, day, pos):
    return {"video_id": vid, "added_at": f"2026-01-{day:02d}T00:00:00Z" if day else None, "position": pos,
            "title": vid}


def track(vid, src=None, kind="official-audio", skip=None, vt=match.ATV):
    return {"video_id": vid, "source_video_id": None if skip else (src or vid), "source_kind": None if skip else kind,
            "video_type": vt, "duration": 200, "artists": ["A"], "title": vid,
            "meta": {"skip": skip, "tags": {"title": vid, "artists": ["A"], "duration": 200}}}


class Planning(unittest.TestCase):
    def test_order(self):
        es = [entry("old", 1, 2), entry("new", 9, 0), entry("mid", 5, 1), entry("nodate", None, 3)]
        self.assertEqual([e["video_id"] for e in plan.order_entries(es)], ["new", "mid", "old", "nodate"])

    def test_one_file_per_source(self):
        p = {"id": "P", "name": "P", "entries": [entry("mv", 9, 0), entry("au", 5, 1), entry("dup", 3, 2)]}
        tr = {"mv": track("mv", "au", "counterpart"), "au": track("au"), "dup": track("dup", "au")}
        items, unmatched = plan.playlist_work(p, tr, {})
        self.assertEqual([(i["entry"], i["source"]) for i in items], [("mv", "au")])

    def test_keep_existing_and_unmatched(self):
        p = {"id": "P", "name": "P", "entries": [entry("a", 9, 0), entry("b", 5, 1)]}
        tr = {"a": track("a"), "b": track("b", skip="unavailable")}
        files = {"P/b.opus": {"playlist_id": "P", "entry_video_id": "b", "source_video_id": "b"},
                 "P/gone.opus": {"playlist_id": "P", "entry_video_id": "gone", "source_video_id": "gone"}}
        items, unmatched = plan.playlist_work(p, tr, files)
        self.assertEqual([i.get("path") or i["source"] for i in items], ["a", "P/b.opus"])
        self.assertEqual(unmatched, ["P/gone.opus"])

    def test_changes(self):
        lib = [{"id": "A", "name": "A", "entries": [entry("x", 2, 0), entry("y", 1, 1)]},
               {"id": "N", "name": "N", "entries": [entry("z", 1, 0)]},
               {"id": "R", "name": "R2", "entries": []}]
        man = {"playlists": {"A": {"name": "A", "folder": "Playlists/A", "sync": True, "entries": [{"video_id": "y"},
                                                                                                    {"video_id": "q"}]},
                             "R": {"name": "R", "folder": "Playlists/R", "sync": True, "entries": []},
                             "D": {"name": "D", "folder": "Playlists/D", "sync": True, "entries": []}},
               "files": {}}
        ch = plan.changes(lib, {"A": True, "R": True}, man)
        self.assertEqual([n["id"] for n in ch["new"]], ["N"])
        self.assertEqual(ch["playlists"], [{"id": "A", "name": "A", "added": 1, "removed": 1}])
        self.assertEqual(ch["renamed"], [{"id": "R", "old": "R", "name": "R2"}])
        self.assertEqual([d["id"] for d in ch["deleted"]], ["D"])
        self.assertTrue(ch["updates"])

    def test_video_playlist_unticked(self):
        lib = [{"id": "V", "name": "V", "entries": [entry(f"v{i}", i + 1, i) for i in range(3)]}]
        tr = {f"v{i}": track(f"v{i}", kind="video-audio", vt=match.UGC) for i in range(3)}

        class M:
            playlists, files = {}, {}
        pl = plan.build(lib, tr, {}, M, 10**9)
        self.assertTrue(pl["new_playlists"][0]["video_playlist"])
        self.assertFalse(pl["new_playlists"][0]["default"])
        self.assertEqual(pl["new_playlists"][0]["bytes"], 3 * int(200 * config.BYTES_PER_SECOND))


if __name__ == "__main__":
    unittest.main()
