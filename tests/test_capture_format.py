import json
import unittest

from helpers import REPO
import capture_format as cf

SAMPLES = REPO / "skills" / "extract_gemini" / "samples"


def turns(n):
    return [{"order": i, "user": "question %d\nline two" % i, "model": "answer %d " % i * 40} for i in range(n)]


class ConversationSchemaTest(unittest.TestCase):
    def test_valid_and_invalid(self):
        self.assertEqual(cf.validate_conversation(turns(3)), [])
        self.assertTrue(cf.validate_conversation({"not": "a list"}))
        bad = turns(3)
        bad[1]["order"] = 5
        bad[2]["model"] = None
        errs = cf.validate_conversation(bad)
        self.assertEqual(len(errs), 2)


class AnnotatedTest(unittest.TestCase):
    def test_bundled_sample_conforms(self):
        conv = json.loads((SAMPLES / "conversation.json").read_text(encoding="utf-8"))
        self.assertEqual(cf.validate_pair(conv, (SAMPLES / "annotated.txt").read_text(encoding="utf-8")), [])

    def test_render_round_trips(self):
        t = turns(9)
        text = cf.render_annotated(t, [{"label": "Opening", "start": 1}, {"label": "Second  topic", "start": 4}])
        self.assertEqual(cf.validate_pair(t, text), [])
        clusters, errs = cf.parse_annotated(text)
        self.assertEqual(errs, [])
        self.assertEqual([(c["label"], c["start"], c["turns"]) for c in clusters],
                         [("Opening", 1, [1, 2, 3]), ("Second topic", 4, [4, 5, 6, 7, 8, 9])])
        self.assertIn("[001] USER: question 0 line two", text)  # newlines collapsed
        summary = next(l for l in text.splitlines() if "AI summary" in l).split("AI summary: ")[1]
        self.assertEqual(len(summary), cf.SUMMARY_CHARS)
        self.assertTrue(summary.endswith("..."))

    def test_default_clusters_cover_everything(self):
        t = turns(14)
        text = cf.render_annotated(t)
        self.assertEqual(cf.validate_pair(t, text), [])
        self.assertEqual([c["start"] for c in cf.parse_annotated(text)[0]], [1, 7, 13])

    def test_bad_clusters_rejected(self):
        for clusters in ([], [{"label": "x", "start": 2}], [{"label": "a", "start": 1}, {"label": "b", "start": 1}],
                         [{"label": "a", "start": 1}, {"label": "b", "start": 99}], [{"label": " ", "start": 1}]):
            with self.assertRaises(ValueError, msg=clusters):
                cf.render_annotated(turns(5), clusters)

    def test_validate_pair_finds_drift(self):
        t = turns(4)
        text = cf.render_annotated(t)
        missing = text.replace("[003] USER", "[003] USR")
        errs = cf.validate_pair(t, missing)
        self.assertTrue(any("[003]" in e and "missing" in e for e in errs), errs)
        dup = text + "[002] USER: again\n      AI summary: x...\n"
        self.assertTrue(any("appears 2 times" in e for e in cf.validate_pair(t, dup)))
        extra = text + "[009] USER: ghost\n"
        self.assertTrue(any("[009]" in e for e in cf.validate_pair(t, extra)))
        orphan = "[001] USER: no header\n"
        self.assertTrue(any("before any cluster header" in e for e in cf.validate_pair(turns(1), orphan)))


if __name__ == "__main__":
    unittest.main()
