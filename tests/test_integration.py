"""End to end through the real CLI, in the order /run_pipeline uses it.

The model-driven steps (analysts, builders) are stood in for by copying the
fictional demo products, so this checks every deterministic hand-off.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import REPO

TWIN = [sys.executable, str(REPO / "scripts" / "twin.py")]
DEMO = REPO / "examples" / "demo"
SID = "2026-03-01_e2e"


class PipelineFlowTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "data"
        self.env = dict(os.environ, AGENT_TWIN_HOME=str(self.root), HOME=self._tmp.name, PYTHONIOENCODING="utf-8")
        self.sess = self.root / "personalized" / "saves" / "session" / SID
        self.prof = self.root / "personalized" / "results" / "profile"

    def tearDown(self):
        self._tmp.cleanup()

    def twin(self, *args, ok=True):
        p = subprocess.run(TWIN + list(args), env=self.env, capture_output=True, text=True, encoding="utf-8")
        if ok:
            self.assertEqual(p.returncode, 0, "%s\n%s%s" % (args, p.stdout, p.stderr))
        return p

    def js(self, *args):
        return json.loads(self.twin(*args, "--json").stdout)

    def fake_builders(self):
        for name in ("system_of_values.md", "cognitive_patterns.md", "behavior_brief.md"):
            shutil.copy(DEMO / "profile" / name, self.prof / name)
        for d in ("knowledge_graph", "behavioral_model"):
            shutil.copytree(DEMO / "profile" / d, self.prof / d, dirs_exist_ok=True)

    def test_full_then_incremental_run(self):
        turns = json.loads((DEMO / "session" / "conversation.json").read_text(encoding="utf-8"))
        self.sess.mkdir(parents=True)
        (self.sess / "conversation.json").write_text(json.dumps(turns[:7]), encoding="utf-8")

        # Step 0 / 1 / 2
        self.assertEqual(self.js("resume-check")["decision"], "fresh")
        self.assertEqual([q["session_id"] for q in json.loads(self.twin("queue", "--json").stdout)], [SID])
        delta = self.js("delta", SID, "--clusters", str(DEMO / "session" / "clusters.json"))
        self.assertEqual(delta["mode"], "full")
        self.twin("validate", SID)
        self.assertIn("1 session(s)", self.twin("estimate").stdout)

        # Phase 1 per session, then global phases with checkpoints
        self.twin("state", SID, "analysts", "in_progress")
        self.assertEqual(self.js("resume-check")["decision"], "resume_in_progress")
        self.twin("state", SID, "analysts", "complete", "--set", "phase1_iterations=1")
        self.prof.mkdir(parents=True, exist_ok=True)
        self.assertNotEqual(self.twin("verify", ok=False).returncode, 0)  # nothing built yet
        for phase in ("phase1", "phase2", "phase3", "phase4", "final"):
            self.twin("state", "global", phase, "in_progress")
            if phase == "phase1":
                self.fake_builders()
            self.twin("state", "global", phase, "complete")
        self.assertIn("All products verified.", self.twin("verify").stdout)
        self.assertFalse(self.js("budget")["consolidate"])
        self.assertEqual(self.js("resume-check")["decision"], "rerun_prompt")
        state = json.loads(self.twin("state", SID, "--show").stdout)
        self.assertEqual(state["conversation_turns_at_analysis"], 7)

        # Four more turns arrive: only they go to the analysts.
        (self.sess / "conversation.json").write_text(json.dumps(turns), encoding="utf-8")
        self.assertEqual(self.js("resume-check")["decision"], "resume_boundary")
        delta = self.js("delta", SID)
        self.assertEqual((delta["mode"], delta["new_turns"]), ("incremental", 4))
        self.assertLess(delta["bytes_delta"], delta["bytes_full"])
        self.twin("validate", SID)
        self.twin("snapshot", "--label", "before second run")
        self.assertEqual(len(json.loads(self.twin("history", "--json").stdout)), 1)
        self.twin("state", SID, "analysts", "complete")
        self.assertEqual(self.js("delta", SID)["mode"], "none")

        # Declining a resume archives state instead of deleting it.
        self.assertIn("archived:", self.twin("archive-state").stdout)
        self.assertEqual(self.js("resume-check")["decision"], "fresh")
        self.assertTrue(list(self.prof.glob("pipeline_state.*.json")))

    def test_demo_command_and_hook(self):
        self.twin("demo", "--into", str(self.root))
        self.assertIn("All products verified.", self.twin("verify").stdout)
        self.twin("validate", "2026-01-15_demo")
        self.assertNotEqual(self.twin("demo", "--into", str(self.root), ok=False).returncode, 0)  # no clobber
        hook = subprocess.run([sys.executable, str(REPO / "scripts" / "session_start.py")],
                              input=json.dumps({"cwd": self._tmp.name, "hook_event_name": "SessionStart"}),
                              env=dict(self.env, AGENT_TWIN_AUTOLOAD="1"), capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(hook.returncode, 0)
        self.assertIn("Collaboration Brief", json.loads(hook.stdout)["hookSpecificOutput"]["additionalContext"])


if __name__ == "__main__":
    unittest.main()
