import json
import os
import unittest
from pathlib import Path

from helpers import TempHomeCase
import pipeline_lib as pl
from agent_twin_lib import profile_dir, sessions_dir


def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class StateTest(TempHomeCase):
    def add_session(self, name="2026-01-01_a", turns=3):
        d = sessions_dir() / name
        write(d / "conversation.json", json.dumps([{"order": i, "user": "u", "model": "m"} for i in range(turns)]))
        return name

    def test_session_complete_records_turn_count(self):
        sid = self.add_session(turns=5)
        pl.set_phase(sid, "analysts", "in_progress")
        st = pl.set_phase(sid, "analysts", "complete", {"phase1_iterations": 2})
        self.assertEqual(st["conversation_turns_at_analysis"], 5)
        self.assertEqual(st["phases"], {"annotated_txt": "pending", "analysts": "complete"})
        self.assertEqual(st["phase1_iterations"], 2)
        self.assertEqual(json.loads((sessions_dir() / sid / "pipeline_state.json").read_text())["session_id"], sid)

    def test_global_state_and_notes(self):
        pl.set_phase("global", "phase1", "complete", {"phase1_meta_critic_verdict": "accept"}, note="snapshot:x")
        st = pl.set_phase("global", "phase2", "in_progress", note="second")
        self.assertEqual(st["phases"]["phase1"], "complete")
        self.assertEqual(st["phases"]["final"], "pending")
        self.assertEqual(st["notes"], "snapshot:x; second")

    def test_rejects_bad_input(self):
        sid = self.add_session()
        with self.assertRaises(ValueError):
            pl.set_phase(sid, "phase2", "complete")       # global phase on a session
        with self.assertRaises(ValueError):
            pl.set_phase("global", "final", "done")       # unknown status
        with self.assertRaises(ValueError):
            pl.set_phase("2099-01-01_missing", "analysts", "complete")
        with self.assertRaises(ValueError):
            pl.set_phase("global", "final", "complete", {"phases": {}})

    def test_corrupt_state_is_archived_not_deleted(self):
        path = pl.global_state_path()
        write(path, '{"phases": {"phase1": "compl')
        self.assertIsNone(pl.load_state(path))
        archived = list(path.parent.glob("pipeline_state.corrupt.*.json"))
        self.assertEqual(len(archived), 1)
        self.assertFalse(path.exists())


class ResumeCheckTest(TempHomeCase):
    def setUp(self):
        super().setUp()
        self.sid = "2026-01-01_a"
        write(sessions_dir() / self.sid / "conversation.json",
              json.dumps([{"order": i, "user": "u", "model": "m"} for i in range(4)]))

    def test_fresh(self):
        self.assertEqual(pl.resume_check()["decision"], "fresh")

    def test_in_progress_wins(self):
        pl.set_phase(self.sid, "analysts", "complete")
        pl.set_phase("global", "phase1", "complete")
        pl.set_phase("global", "phase3", "in_progress")
        r = pl.resume_check()
        self.assertEqual((r["decision"], r["phase"], r["scope"]), ("resume_in_progress", "phase3", "global"))

    def test_clean_boundary(self):
        pl.set_phase(self.sid, "analysts", "complete")
        pl.set_phase("global", "phase1", "complete")
        pl.set_phase("global", "phase2", "complete")
        r = pl.resume_check()
        self.assertEqual((r["decision"], r["last_complete"], r["next_phase"]), ("resume_boundary", "phase2", "phase3"))

    def test_complete_then_new_turns(self):
        pl.set_phase(self.sid, "analysts", "complete")
        for p in pl.GLOBAL_PHASES:
            pl.set_phase("global", p, "complete")
        self.assertEqual(pl.resume_check()["decision"], "rerun_prompt")
        write(sessions_dir() / self.sid / "conversation.json",
              json.dumps([{"order": i, "user": "u", "model": "m"} for i in range(6)]))
        self.assertEqual(pl.resume_check()["decision"], "resume_boundary")

    def test_archive_all(self):
        pl.set_phase(self.sid, "analysts", "complete")
        pl.set_phase("global", "phase1", "complete")
        moved = pl.archive_all_states()
        self.assertEqual(len(moved), 2)
        self.assertEqual(pl.resume_check()["decision"], "fresh")
        self.assertTrue(all(Path(m).exists() for m in moved))


class VerifyAndEstimateTest(TempHomeCase):
    def test_verify_reports_each_product(self):
        r = pl.verify_products()
        self.assertFalse(r["ok"])
        self.assertEqual([c["ok"] for c in r["checks"]], [False] * 5)
        p = profile_dir()
        write(p / "system_of_values.md", "v\n")
        write(p / "cognitive_patterns.md", "c\n")
        write(p / "knowledge_graph" / "people" / "x.md", "x")
        write(p / "behavioral_model" / "BP-001_a.md", "x")
        write(p / "behavioral_model" / "README.md", "index")
        write(p / "behavior_brief.md", "line\n" * 80)
        r = pl.verify_products()
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["counts"]["behavioral_patterns"], 1)  # README is not a pattern
        self.assertEqual(r["counts"]["knowledge_graph"]["people"], 1)
        write(p / "behavior_brief.md", "line\n" * 81)
        r = pl.verify_products()
        self.assertFalse(r["ok"])
        self.assertIn("over the 80-line limit", r["checks"][-1]["detail"])

    def test_estimate_prefers_annotated(self):
        d = sessions_dir() / "s1"
        write(d / "conversation.json", "x" * 4000)
        write(d / "annotated.txt", "x" * 2000)
        write(sessions_dir() / "s2" / "conversation.json", "x" * 2000)
        r = pl.estimate(["s1", "s2"])
        self.assertEqual(r["bytes"], 4000)
        self.assertEqual(r["tokens_read_k"], 12)
        self.assertEqual(r["subagent_calls"], 24)
        self.assertTrue(r["line"].startswith("Estimated work: 2 session(s), ~12K tokens"))


if __name__ == "__main__":
    unittest.main()
