import io
import json
import os
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from helpers import TempHomeCase, ev
import autosave_session as A
from agent_twin_lib import sessions_dir

SID = "abcdef123456789000000000"


class AutosaveTest(TempHomeCase):
    def make_transcript(self, extra_lines=()):
        proj = self.home / ".claude" / "projects" / "-tmp-proj"
        proj.mkdir(parents=True, exist_ok=True)
        path = proj / ("%s.jsonl" % SID)
        lines = [ev("user", "hello, my key is ghp_" + "B" * 36),
                 ev("assistant", [{"type": "text", "text": "hi"}])]
        path.write_text("\n".join(list(lines) + list(extra_lines)) + "\n", encoding="utf-8")
        return path

    def test_hook_capture_uses_transcript_path_and_redacts(self):
        t = self.make_transcript()
        res = A.capture({"session_id": SID, "transcript_path": str(t), "cwd": str(self.home),
                         "hook_event_name": "Stop"}, hook_mode=True)
        self.assertEqual(res["status"], "saved")
        self.assertEqual(res["redactions"], 1)
        save_dir = Path(res["save_dir"])
        self.assertTrue(save_dir.name.endswith("_" + SID[:12]))
        conv = json.loads((save_dir / "conversation.json").read_text(encoding="utf-8"))
        self.assertIn("[REDACTED:GITHUB_TOKEN]", conv[0]["user"])
        meta = json.loads((save_dir / "session_meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["turn_count"], 1)
        self.assertEqual(meta["source"], "claude_code")

    def test_manual_mode_scans_projects_dir(self):
        self.make_transcript()
        res = A.capture({"session_id": SID}, hook_mode=False)
        self.assertEqual(res["status"], "saved")

    def test_unchanged_transcript_is_skipped(self):
        t = self.make_transcript()
        A.capture({"session_id": SID, "transcript_path": str(t)}, hook_mode=False)
        res = A.capture({"session_id": SID, "transcript_path": str(t)}, hook_mode=False)
        self.assertEqual(res["status"], "unchanged")

    def test_reuses_existing_dir_across_midnight(self):
        old = sessions_dir() / ("2026-01-01_" + SID[:12])
        old.mkdir(parents=True)
        self.make_transcript()
        res = A.capture({"session_id": SID}, hook_mode=False)
        self.assertEqual(Path(res["save_dir"]), old)

    def test_opt_outs_only_affect_hook_mode(self):
        t = self.make_transcript()
        payload = {"session_id": SID, "transcript_path": str(t), "cwd": str(self.home / "work" / "repo")}
        (self.home / "work" / "repo").mkdir(parents=True)

        (self.home / "work" / ".agent-twin-ignore").write_text("")
        self.assertEqual(A.capture(payload, hook_mode=True)["status"], "skipped")
        self.assertEqual(A.capture(payload, hook_mode=False)["status"], "saved")
        (self.home / "work" / ".agent-twin-ignore").unlink()

        with mock.patch.dict(os.environ, {"AGENT_TWIN_AUTOSAVE": "0"}):
            self.assertEqual(A.capture(payload, hook_mode=True)["status"], "skipped")

        cfg = Path(os.environ["AGENT_TWIN_HOME"]) / "config.json"
        cfg.write_text(json.dumps({"exclude_paths": [str(self.home / "work")]}))
        self.assertIn("excluded", A.capture(payload, hook_mode=True)["reason"])

    def test_redaction_can_be_disabled(self):
        t = self.make_transcript()
        cfg = Path(os.environ["AGENT_TWIN_HOME"])
        cfg.mkdir(parents=True, exist_ok=True)
        (cfg / "config.json").write_text(json.dumps({"redact_secrets": False}))
        res = A.capture({"session_id": SID, "transcript_path": str(t)}, hook_mode=False)
        self.assertEqual(res["redactions"], 0)

    def test_main_never_fails_in_hook_mode(self):
        for stdin in ("not json", "[]", json.dumps({"hook_event_name": "Stop", "session_id": "missing"})):
            with mock.patch("sys.stdin", io.StringIO(stdin)), redirect_stdout(io.StringIO()) as out:
                code = A.main()
            if "hook_event_name" in stdin:
                self.assertEqual((code, out.getvalue()), (0, ""))

    def test_main_manual_prints_summary(self):
        self.make_transcript()
        with mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": SID}))), \
                redirect_stdout(io.StringIO()) as out:
            code = A.main()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue())["turn_count"], 1)


if __name__ == "__main__":
    unittest.main()
