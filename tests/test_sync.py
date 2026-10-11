"""Sync engine against a card directory, with a fake downloader (no network)."""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dapsync import config, covers, manifest, plan, resolve, sync, tags
from dapsync.db import DB
from dapsync.manifest import Manifest

from test_core import entry, jpeg, sine, track


class FakeEngine:
    def __init__(self, db):
        self.db = db
        self.logs = []

    def update_job(self, **kw):
        pass

    def emit(self, level, msg):
        self.logs.append(msg)


class SyncFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = base / "card"
        self.root.mkdir()
        (base / "staging").mkdir()
        (base / "covers").mkdir()
        self.patches = [mock.patch.object(config, "STAGING", base / "staging"),
                        mock.patch.object(config, "COVER_CACHE", base / "covers"),
                        mock.patch.object(config, "COOKIES", base / "cookies.txt"),
                        mock.patch.object(sync, "ytdlp_download", self.fake_download),
                        mock.patch.object(covers, "song_art", lambda url: jpeg("blue"))]
        for p in self.patches:
            p.start()
        self.downloads = []
        self.unavailable = set()
        self.prepare_run = None
        self.db = DB(":memory:")
        self.engine = FakeEngine(self.db)
        self.device = manifest.register(self.root, "Test V1")
        self.cover = base / "covers" / "P1.jpg"
        self.cover.write_bytes(jpeg("green"))

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def fake_download(self, source, procs, cancel):
        self.downloads.append(source)
        if source in self.unavailable:
            raise sync.DownloadError("unavailable", "ERROR: [youtube] x: Video unavailable")
        out = config.STAGING / "audio" / f"{source}.opus"
        out.parent.mkdir(parents=True, exist_ok=True)
        sine(out, seconds=2)
        return out

    def run_sync(self, lib, tr, choices, expect="done"):
        sw = {pid: (None if r["sync_enabled"] is None else bool(r["sync_enabled"]))
              for pid, r in self.db.playlists().items()}
        m = Manifest.load(self.root, self.device["device_id"])
        m.recover(save=True)  # as the engine does before planning
        pl = plan.build(lib, tr, sw, m, 10**10)
        ctx = {"lib": lib, "tracks": tr, "root": self.root, "device_id": self.device["device_id"], "manifest": m,
               "plan": pl, "covers": {"P1": {"source": "youtube", "sha1": covers.sha1(self.cover.read_bytes()),
                                             "path": str(self.cover)}}}
        run = sync.SyncRun(self.engine, ctx, choices)
        if self.prepare_run:
            self.prepare_run(run)
        run_id, summary = run.run()
        self.assertIn(summary["status"], (expect,), summary)
        return pl, summary, Manifest.load(self.root, self.device["device_id"])

    def album(self, folder):
        d = self.root / "Playlists" / folder
        return sorted((int(tags.read(p)["track"]), p.name, tags.read(p)["album"]) for p in d.glob("*.opus"))

    def test_full_then_incremental(self):
        lib = [{"id": "P1", "name": "Road Trip", "entries": [entry("a", 3, 0), entry("b", 2, 1), entry("c", 1, 2)]},
               {"id": "P2", "name": "Café", "entries": [entry("c", 5, 0), entry("d", 4, 1)]},
               {"id": "V", "name": "videos", "entries": [entry("v", 1, 0)]}]
        tr = {v: track(v) for v in "abcd"}
        tr["v"] = track("v", kind="video-audio", vt="MUSIC_VIDEO_TYPE_UGC")

        pl, s, m = self.run_sync(lib, tr, {"new": {"P1": True, "P2": True, "V": False}})
        self.assertEqual([p["default"] for p in pl["new_playlists"]], [True, True, False])
        self.assertEqual(sorted(self.downloads), ["a", "b", "c", "d"], "c is copied for the second playlist")
        self.assertEqual(s["added"], 5)
        self.assertEqual(self.album("Road Trip"), [(1, "A - a.opus", "Road Trip"), (2, "A - b.opus", "Road Trip"),
                                                   (3, "A - c.opus", "Road Trip")])
        self.assertEqual(self.album("Café"), [(1, "A - c.opus", "Café"), (2, "A - d.opus", "Café")])
        self.assertTrue((self.root / "Playlists/Road Trip/cover.jpg").exists())
        self.assertEqual(m.playlists["P1"]["cover"]["source"], "youtube")
        self.assertEqual([e["video_id"] for e in m.playlists["P1"]["entries"]], ["a", "b", "c"])
        self.assertFalse(plan.changes(lib, {"P1": True, "P2": True, "V": False}, m.data)["updates"])
        self.assertFalse(list(config.STAGING.glob("*/*")), "staging is emptied")

        # YouTube: b removed from Road Trip, e added on top, playlist renamed; Café switched off.
        lib[0] = {"id": "P1", "name": "Road Trip 2", "entries": [entry("e", 9, 0), entry("a", 3, 1), entry("c", 1, 2)]}
        tr["e"] = track("e")
        self.db.upsert_playlist("P2", sync_enabled=0)
        self.downloads.clear()
        ch = plan.changes(lib, {"P1": True, "P2": False, "V": False}, m.data)
        self.assertEqual(ch["playlists"], [{"id": "P1", "name": "Road Trip 2", "added": 1, "removed": 1}])
        self.assertEqual([x["id"] for x in ch["switched_off"]], ["P2"])
        cafe_d = "Playlists/Café/A - d.opus"
        pl, s, m = self.run_sync(lib, tr, {"remove": {cafe_d: False}})
        self.assertEqual([(g["playlist_id"], g["reason"], len(g["files"])) for g in pl["removals"]],
                         [("P1", "removed", 1), ("P2", "switched-off", 2)])
        self.assertEqual(self.downloads, ["e"])
        self.assertEqual(s["removed"], 2)
        self.assertFalse((self.root / "Playlists/Road Trip").exists())
        self.assertEqual(self.album("Road Trip 2"), [(1, "A - e.opus", "Road Trip 2"), (2, "A - a.opus", "Road Trip 2"),
                                                     (3, "A - c.opus", "Road Trip 2")])
        # The unticked removal stays, marked, renumbered as the only file.
        self.assertTrue(m.files[cafe_d]["orphan_kept"])
        self.assertEqual(self.album("Café"), [(1, "A - d.opus", "Café")])
        self.assertFalse(m.playlists["P2"]["sync"])

        # Ticking it next time removes the folder too.
        pl, s, m = self.run_sync(lib, tr, {})
        self.assertFalse((self.root / "Playlists/Café").exists())
        self.assertIsNone(m.playlists["P2"]["folder"])

    def test_name_collisions_and_foreign_folder(self):
        (self.root / "Playlists/Mix").mkdir(parents=True)
        (self.root / "Playlists/Mix/mine.mp3").write_bytes(b"x")
        lib = [{"id": "M", "name": "Mix", "entries": [entry("a", 2, 0), entry("b", 1, 1)]}]
        tr = {"a": track("a"), "b": track("b")}
        tr["b"]["meta"]["tags"]["title"] = "a"  # same "A - a" name
        _, _, m = self.run_sync(lib, tr, {"new": {"M": True}})
        self.assertEqual(m.playlists["M"]["folder"], "Playlists/Mix (2)")
        self.assertEqual(sorted(p.name for p in (self.root / "Playlists/Mix (2)").glob("*.opus")),
                         ["A - a (2).opus", "A - a.opus"])
        self.assertTrue((self.root / "Playlists/Mix/mine.mp3").exists())

    # ---- regressions from the code review ----

    def test_unavailable_counterpart_no_deadlock(self):
        """The replacement search can return the counterpart itself; fall back to the video's audio."""
        lib = [{"id": "P1", "name": "Mix", "entries": [entry("mv", 3, 0)]}]
        tr = {"mv": track("mv", "C", "counterpart", vt="MUSIC_VIDEO_TYPE_OMV")}
        self.unavailable = {"C"}
        same = {"video_id": "C", "title": "mv", "artists": ["A"], "thumbnail_url": None, "duration": 200}
        with mock.patch.object(resolve, "find_replacement", lambda *a: same):
            _, s, m = self.run_sync(lib, tr, {"new": {"P1": True}})
        self.assertEqual(self.downloads, ["C", "mv"])
        self.assertEqual([f["source_kind"] for f in m.files.values()], ["video-audio"])

    def test_unavailable_everywhere_is_skipped_and_settled(self):
        lib = [{"id": "P1", "name": "Mix", "entries": [entry("a", 3, 0), entry("b", 2, 1)]}]
        tr = {"a": track("a"), "b": track("b")}
        self.unavailable = {"a"}
        with mock.patch.object(resolve, "find_replacement", lambda *a: None):
            _, s, m = self.run_sync(lib, tr, {"new": {"P1": True}})
        self.assertEqual((s["added"], len(s["failed"]), len(s["skipped_unavailable"])), (1, 0, 1))
        self.assertFalse(plan.changes(lib, {"P1": True}, m.data)["updates"], "a skipped song doesn't keep the button lit")

    def test_one_bad_file_fails_alone(self):
        lib = [{"id": "P1", "name": "Mix", "entries": [entry(v, 9 - i, i) for i, v in enumerate("abc")]}]
        tr = {v: track(v) for v in "abc"}
        real = tags.write

        def write(path, **kw):
            if kw["title"] == "b":
                raise RuntimeError("odd file")
            return real(path, **kw)
        with mock.patch.object(tags, "write", write):
            _, s, m = self.run_sync(lib, tr, {"new": {"P1": True}})
        self.assertEqual((s["added"], [f["title"] for f in s["failed"]]), (2, ["A - b"]))
        self.assertEqual(self.album("Mix"), [(1, "A - a.opus", "Mix"), (2, "A - c.opus", "Mix")])

    def test_folder_deleted_by_hand_is_restored(self):
        lib = [{"id": "P1", "name": "Road Trip", "entries": [entry("a", 2, 0)]}]
        tr = {"a": track("a")}
        self.run_sync(lib, tr, {"new": {"P1": True}})
        shutil.rmtree(self.root / "Playlists/Road Trip")
        _, s, m = self.run_sync(lib, tr, {})
        self.assertEqual(s["added"], 1)
        self.assertTrue((self.root / "Playlists/Road Trip/A - a.opus").exists())
        self.assertTrue((self.root / "Playlists/Road Trip/cover.jpg").exists())

    def test_file_renamed_in_before_unplug_is_adopted(self):
        """The manifest save after a file never happened: the journal adopts the file, no '(2)' copy."""
        lib = [{"id": "P1", "name": "Mix", "entries": [entry("a", 2, 0)]}]
        tr = {"a": track("a")}

        def unplug_on_save(run):
            orig = run.save_manifest

            def flaky():
                if run.m.files:
                    raise sync.CardGone("The card was disconnected.")
                return orig()
            run.save_manifest = flaky
        self.prepare_run = unplug_on_save
        self.run_sync(lib, tr, {"new": {"P1": True}}, expect="interrupted")
        self.prepare_run = None
        self.downloads.clear()
        _, s, m = self.run_sync(lib, tr, {})
        self.assertEqual(sorted(p.name for p in (self.root / "Playlists/Mix").iterdir()), ["A - a.opus", "cover.jpg"])
        self.assertEqual((s["added"], self.downloads), (0, []))
        self.assertIn("Playlists/Mix/A - a.opus", m.files)

    def test_same_song_twice_is_flagged_not_merged(self):
        lib = [{"id": "P1", "name": "Mix", "entries": [entry("x1", 3, 0), entry("y", 2, 1), entry("x2", 1, 2)]}]
        tr = {"x1": track("x1"), "y": track("y"), "x2": track("x2")}
        for v in ("x1", "x2"):  # one song under two videoIds
            tr[v]["meta"]["tags"].update(title="Glad You Came", artists=["The Wanted"], duration=199 if v == "x1" else 198)
        _, s, m = self.run_sync(lib, tr, {"new": {"P1": True}})
        self.assertEqual(len(m.files), 3, "both copies are kept")
        self.assertEqual(s["duplicates"], [{"playlist": "Mix", "title": "Glad You Came", "artist": "The Wanted",
                                            "tracks": [1, 3]}])


if __name__ == "__main__":
    unittest.main()
