import json
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import REPO
import twin_eval as te

FAKE = '"%s" "%s"' % (Path(sys.executable).as_posix(), (REPO / "tests" / "fixtures" / "fake_model.py").as_posix())
DEMO = REPO / "examples" / "demo"


class EvalHarnessTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.out = Path(self._tmp.name) / "run"

    def tearDown(self):
        self._tmp.cleanup()

    def test_blind_run_then_llm_judge_then_score(self):
        scenarios = te.load_scenarios(DEMO / "eval" / "scenarios.json")
        brief = (DEMO / "profile" / "behavior_brief.md").read_text(encoding="utf-8")
        key = te.run(scenarios, brief, FAKE, self.out, seed=7)
        self.assertEqual(set(key), {s["id"] for s in scenarios})
        blind = (self.out / "blind.md").read_text(encoding="utf-8")
        self.assertNotIn("with brief", blind.lower())       # nothing gives the side away
        pairs = json.loads((self.out / "pairs.json").read_text(encoding="utf-8"))
        for p in pairs:
            self.assertEqual(p[key[p["id"]]], "BRIEFED answer")
        verdicts = te.judge(self.out, FAKE, brief)
        self.assertEqual(verdicts, key)
        res = te.score(self.out)
        self.assertEqual((res["brief_wins"], res["brief_losses"], res["missing"]), (len(key), 0, []))

    def test_score_handles_ties_and_blanks(self):
        self.out.mkdir(parents=True)
        (self.out / "key.json").write_text(json.dumps({"a": "A", "b": "B", "c": "A", "d": "B"}))
        (self.out / "judgments.json").write_text(json.dumps({"a": "A", "b": "a", "c": "tie", "d": ""}))
        res = te.score(self.out)
        self.assertEqual((res["brief_wins"], res["brief_losses"], res["ties"], res["missing"]), (1, 1, 1, ["d"]))
        self.assertEqual(res["brief_win_rate"], 0.5)

    def test_sign_test(self):
        self.assertEqual(te.sign_test(0, 0), 1.0)
        self.assertAlmostEqual(te.sign_test(10, 0), 2 / 1024)
        self.assertEqual(te.sign_test(5, 5), 1.0)

    def test_parse_verdict(self):
        self.assertEqual([te.parse_verdict(x) for x in ("A", "b.", "**A**", "Tie", "maybe", "")],
                         ["A", "B", "A", "tie", "", ""])

    def test_bad_scenarios_rejected(self):
        p = Path(self._tmp.name) / "s.json"
        p.write_text(json.dumps([{"id": "x", "prompt": "p"}, {"id": "x", "prompt": "q"}]))
        with self.assertRaises(SystemExit):
            te.load_scenarios(p)


if __name__ == "__main__":
    unittest.main()
