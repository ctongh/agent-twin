"""Incremental analysis (delta.txt), consolidation budgets and the SessionStart hook."""
import json
import os
import unittest
from pathlib import Path

from helpers import TempHomeCase
import capture_format as cf
import pipeline_lib as pl
import session_start
from agent_twin_lib import profile_dir, sessions_dir


def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def conv(n):
    return [{"order": i, "user": "user line %d" % i, "model": "model line %d" % i} for i in range(n)]


class DeltaTest(TempHomeCase):
    sid = "2026-02-01_inc"

    def save(self, n):
        write(sessions_dir() / self.sid / "conversation.json", json.dumps(conv(n)))

    def test_first_run_is_full(self):
        self.save(4)
        r = pl.prepare_delta(self.sid)
        self.assertEqual((r["mode"], r["analyzed_turns"], r["new_turns"]), ("full", 0, 4))
        ann = (sessions_dir() / self.sid / "annotated.txt").read_text(encoding="utf-8")
        self.assertEqual(cf.validate_pair(conv(4), ann), [])

    def test_new_turns_only_and_old_clusters_kept(self):
        self.save(4)
        d = sessions_dir() / self.sid
        write(d / "annotated.txt", cf.render_annotated(conv(4), [{"label": "Opening talk", "start": 1}]))
        pl.set_phase(self.sid, "analysts", "complete")
        self.save(7)  # autosave appended three turns
        r = pl.prepare_delta(self.sid, [{"label": "New topic", "start": 5}])
        self.assertEqual((r["mode"], r["analyzed_turns"], r["new_turns"]), ("incremental", 4, 3))
        self.assertLess(r["bytes_delta"], r["bytes_full"])
        ann = (d / "annotated.txt").read_text(encoding="utf-8")
        self.assertEqual(cf.validate_pair(conv(7), ann), [])
        self.assertIn("### [Opening talk | turns 1+]", ann)
        delta = (d / "delta.txt").read_text(encoding="utf-8")
        self.assertTrue(delta.startswith("# Incremental update: turns 5-7 of 7 are new."))
        self.assertIn("Opening talk", delta)              # earlier clusters named for context
        self.assertIn("### [New topic | turns 5+]", delta)
        self.assertNotIn("[004] USER", delta)
        self.assertIn("[007] USER", delta)

    def test_nothing_new(self):
        self.save(3)
        pl.prepare_delta(self.sid)
        pl.set_phase(self.sid, "analysts", "complete")
        self.assertEqual(pl.prepare_delta(self.sid)["mode"], "none")

    def test_mid_cluster_resume_gets_continued_header(self):
        text = cf.render_annotated(conv(6), [{"label": "One topic", "start": 1}])
        delta = pl.delta_text(text, 3, 6)
        self.assertIn("### [One topic (continued) | turns 4+]", delta)

    def test_estimate_counts_only_new_turns(self):
        self.save(30)
        pl.prepare_delta(self.sid)
        full = pl.estimate([self.sid])["bytes"]
        pl.set_phase(self.sid, "analysts", "complete")
        self.save(33)
        pl.prepare_delta(self.sid)
        self.assertLess(pl.estimate([self.sid])["bytes"], full / 3)

    def test_shrunk_conversation_is_an_error(self):
        self.save(5)
        pl.prepare_delta(self.sid)
        self.save(2)
        with self.assertRaises(ValueError):
            pl.prepare_delta(self.sid)


class BudgetTest(TempHomeCase):
    def test_over_budget_and_duplicates(self):
        p = profile_dir()
        write(p / "system_of_values.md", "x\n" * 10)
        self.assertFalse(pl.budget_report()["consolidate"])
        write(p / "analyses" / "affect.md", "x\n" * 300)
        write(p / "behavioral_model" / "BP-001_a.md", "---\ntrigger: receives generic advice from a manager\n---\n")
        write(p / "behavioral_model" / "BP-007_b.md", "---\ntrigger: Receives generic advice from managers\n---\n")
        write(p / "behavioral_model" / "BP-002_c.md", "---\ntrigger: a deadline moves earlier\n---\n")
        write(p / "knowledge_graph" / "concepts" / "reversibility.md", "x")
        write(p / "knowledge_graph" / "concepts" / "reversability.md", "x")
        r = pl.budget_report(budgets={"behavioral_patterns": 2})
        self.assertTrue(r["consolidate"])
        self.assertEqual({o["product"] for o in r["over_budget"]}, {"analyses/affect.md", "behavioral_model/"})
        pairs = {(m["kind"], m["a"], m["b"]) for m in r["merge_candidates"]}
        self.assertIn(("behavior_pattern", "BP-001_a.md", "BP-007_b.md"), pairs)
        self.assertIn(("knowledge_graph", "concepts/reversability.md", "concepts/reversibility.md"), pairs)
        self.assertFalse(any("BP-002_c.md" in (m["a"], m["b"]) for m in r["merge_candidates"]))


class SessionStartTest(TempHomeCase):
    def setUp(self):
        super().setUp()
        for k in ("AGENT_TWIN_AUTOLOAD", "AGENT_TWIN_NUDGE"):
            os.environ.pop(k, None)
        write(profile_dir() / "behavior_brief.md", "# Collaboration Brief\n- be direct\n")

    def test_defaults_no_autoload_no_nudge_when_nothing_queued(self):
        self.assertEqual(session_start.build_output({"cwd": str(self.home)}, {}), {})

    def test_autoload_injects_brief(self):
        out = session_start.build_output({"cwd": str(self.home)}, {"autoload_brief": True})
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("- be direct", ctx)
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")

    def test_nudge_names_waiting_sessions(self):
        write(sessions_dir() / "2026-01-01_x" / "conversation.json", json.dumps(conv(3)))
        out = session_start.build_output({"cwd": str(self.home)}, {})
        self.assertIn("1 conversation(s) waiting", out["systemMessage"])
        self.assertNotIn("hookSpecificOutput", out)
        self.assertEqual(session_start.build_output({"cwd": str(self.home)}, {"nudge": False}), {})

    def test_excluded_project_gets_nothing(self):
        proj = self.home / "work" / "client"
        proj.mkdir(parents=True)
        (self.home / "work" / ".agent-twin-ignore").write_text("")
        out = session_start.build_output({"cwd": str(proj)}, {"autoload_brief": True})
        self.assertEqual(out, {})

    def test_env_overrides_config(self):
        os.environ["AGENT_TWIN_AUTOLOAD"] = "1"
        try:
            out = session_start.build_output({"cwd": str(self.home)}, {"autoload_brief": False})
        finally:
            os.environ.pop("AGENT_TWIN_AUTOLOAD")
        self.assertIn("hookSpecificOutput", out)


if __name__ == "__main__":
    unittest.main()
