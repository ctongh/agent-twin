import io
import json
import os
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from helpers import TempHomeCase
import twin
from agent_twin_lib import profile_dir, sessions_dir


def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def run(*argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = twin.main(list(argv))
    return code, buf.getvalue()


class TwinCliTest(TempHomeCase):
    def add_session(self, name, turns, state=None):
        d = sessions_dir() / name
        write(d / "conversation.json", json.dumps([{"order": i, "user": "u", "model": "m"} for i in range(turns)]))
        if state is not None:
            write(d / "pipeline_state.json", json.dumps(state))
        return d

    def test_queue_rules(self):
        self.add_session("2026-01-01_aaa", 3)  # never analyzed
        self.add_session("2026-01-02_bbb", 5, {"phases": {"analysts": "in_progress"}})
        self.add_session("2026-01-03_ccc", 8, {"phases": {"analysts": "complete"},
                                                "conversation_turns_at_analysis": 6})
        self.add_session("2026-01-04_ddd", 4, {"phases": {"analysts": "complete"},
                                                "conversation_turns_at_analysis": 4})
        (sessions_dir() / "2026-01-05_empty").mkdir(parents=True)  # no conversation.json
        code, out = run("queue", "--json")
        q = {s["session_id"]: s["queue_reason"] for s in json.loads(out)}
        self.assertEqual(q, {"2026-01-01_aaa": "never analyzed",
                             "2026-01-02_bbb": "interrupted",
                             "2026-01-03_ccc": "new turns (6 -> 8)"})

    def test_status_next_step(self):
        _, out = run("status", "--json")
        self.assertIn("/counselor", json.loads(out)["next"])
        self.add_session("2026-01-01_aaa", 3, {"phases": {"analysts": "complete"},
                                                "conversation_turns_at_analysis": 3})
        write(profile_dir() / "behavior_brief.md", "# brief\n")
        _, out = run("status", "--json")
        self.assertIn("/load_persona", json.loads(out)["next"])
        code, text = run("status")
        self.assertEqual(code, 0)
        self.assertIn("Captured sessions: 1", text)

    def test_snapshot_history_and_diff(self):
        _, out = run("snapshot")
        self.assertIn("Nothing to snapshot", out)

        write(profile_dir() / "behavior_brief.md", "# Brief\n- 先給結論\n")
        write(profile_dir() / "behavioral_model" / "BP-001.md", "old")
        write(profile_dir() / "behavioral_model" / "BP-002.md", "same")
        _, out = run("snapshot", "--label", "v1")
        self.assertIn("Snapshot saved", out)

        write(profile_dir() / "behavior_brief.md", "# Brief\n- 先給結論\n- 用 Java 類比\n")
        write(profile_dir() / "behavioral_model" / "BP-001.md", "new")
        (profile_dir() / "behavioral_model" / "BP-002.md").unlink()
        write(profile_dir() / "behavioral_model" / "BP-003.md", "x")

        _, out = run("history", "--json")
        snaps = json.loads(out)
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]["label"], "v1")

        code, out = run("diff")
        self.assertEqual(code, 0)
        self.assertIn("+- 用 Java 類比", out)
        self.assertIn("+ BP-003.md", out)
        self.assertIn("- BP-002.md", out)
        self.assertIn("~ BP-001.md", out)
        self.assertIn("behavioral_model: +1 added, -1 removed, ~1 changed", out)

    def test_snapshot_ids_never_collide(self):
        write(profile_dir() / "behavior_brief.md", "x")
        a = twin.take_snapshot()
        b = twin.take_snapshot()
        self.assertNotEqual(a, b)

    def test_unknown_snapshot_is_a_clean_error(self):
        with self.assertRaises(SystemExit):
            run("diff", "19990101T000000Z")


if __name__ == "__main__":
    unittest.main()
