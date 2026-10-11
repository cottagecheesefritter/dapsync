"""Looser matching (the reviewed fallback), approvals, and duplicate flagging. Cases come from the first real sync."""
import unittest

from dapsync import match
from dapsync.db import DB
from dapsync.engine import Engine

from test_core import entry, track


def r(vid, title, artists, secs, vt=match.ATV):
    return {"videoId": vid, "title": title, "artists": [{"name": a} for a in artists], "duration_seconds": secs,
            "videoType": vt, "thumbnails": []}


def loose(results, title, artists, duration):
    return match.loose_match(results, exclude="self", title=title, artists=artists, duration=duration)


class LooseMatch(unittest.TestCase):
    def test_same_recording_with_different_brackets(self):
        cases = [
            ("New Type of Hero (《凸变英雄X》动画原声带)", ["Chatterbox"], 196,
             r("a", "New Type of Hero(《凸變英雄X》動畫原聲帶)", ["Chatterbox"], 196)),
            ("Georgia on My Mind (Original Master Recording)", ["Ray Charles"], 218,
             r("a", "Georgia on my Mind", ["Ray Charles"], 217)),
            ("Punkrocker (As featured in Superman)", ["Teddybears", "Iggy Pop"], 247,
             r("a", "Punkrocker (feat. Iggy Pop)", ["Teddybears"], 247)),
            ("Für Elise - Morbius (Epic Trailer Version)", ["L'Orchestra Cinematique"], 202,
             r("a", "Für Elise", ["L'Orchestra Cinematique"], 202)),
            ("Stoned Heart", ["M.M. Keeravaani"], 62, r("a", "Stoned Heart", ["M. M. Keeravaani"], 63)),
        ]
        for title, artists, secs, cand in cases:
            hit = loose([cand], title, artists, secs)
            self.assertIsNotNone(hit, title)
            self.assertTrue(hit["same_length"], title)
            # The strict rule still says no: that's why these were skipped.
            self.assertIsNone(match.best_match([cand], exclude="self", title=title, artists=artists, duration=secs,
                                               min_delta=-3, max_delta=3), title)

    def test_other_versions_are_excluded(self):
        voice = r("v", 'Moves Like Jagger (Studio Recording From "The Voice" Performance)', ["Maroon 5"], 202)
        self.assertIsNone(loose([voice], "Moves Like Jagger", ["Maroon 5"], 203))
        remix = r("m", "Macarena (Bayside Boys Remix) (Remasterizado)", ["Los Del Rio"], 228)
        karaoke = r("k", "GENTLEMAN (Karaoke)", ["PSY"], 196)
        self.assertIsNone(loose([remix, karaoke], "Macarena", ["Los Del Rio"], 306))
        # ...unless the entry itself is that kind of version.
        live = r("l", "Song (Live)", ["A"], 200)
        self.assertIsNotNone(loose([live], "Song (Live at Wembley)", ["A"], 200))

    def test_different_length_is_offered_but_marked(self):
        bones = loose([r("b", "Bones", ["Imagine Dragons"], 166)], "Bones", ["Imagine Dragons"], 47)
        self.assertEqual((bones["same_length"], bones["delta"]), (False, 119))
        # Same length wins over a closer-titled longer one; then the smallest difference.
        hit = loose([r("x", "Macarena", ["Los Del Rio"], 250), r("y", "Macarena", ["Los Del Rio"], 304)],
                    "Macarena", ["Los Del Rio"], 306)
        self.assertEqual(hit["result"]["videoId"], "y")

    def test_needs_an_artist_in_common_and_official_audio(self):
        self.assertIsNone(loose([r("a", "Arcade x Aaya Na Tu", ["Luke Muzzic"], 126)],
                                "Arcade X Aaya na tu (Mashup)", ["Rudra"], 137))
        self.assertIsNone(loose([r("a", "Bones", ["Imagine Dragons"], 166, vt=match.OMV)],
                                "Bones", ["Imagine Dragons"], 166))
        self.assertIsNone(loose([r("self", "Bones", ["Imagine Dragons"], 47)], "Bones", ["Imagine Dragons"], 47))


class Approvals(unittest.TestCase):
    def test_approved_match_becomes_the_source_and_sticks(self):
        db = DB(":memory:")
        eng = Engine(db)
        skipped = track("old", skip="blocked")
        skipped["retry"] = True
        db.save_track(skipped)
        cand = {"video_id": "new", "title": "Song", "artists": ["A"], "thumbnail_url": None, "duration": 200,
                "delta": 0, "same_length": True}
        eng.job = {"kind": "loose", "phase": "review"}
        eng.loose = [{"entry": "old", "candidate": cand}, {"entry": "nope", "candidate": None}]
        out = eng.apply_loose(["old", "nope"])
        self.assertEqual(out, {"approved": 1, "preflight": False})
        t = db.tracks(["old"])["old"]
        self.assertEqual((t["source_video_id"], t["source_kind"], t["retry"]), ("new", "replacement", 0))
        self.assertTrue(t["meta"]["loose_approved"])
        self.assertIsNone(t["meta"]["skip"])
        self.assertIsNone(eng.job)


if __name__ == "__main__":
    unittest.main()
