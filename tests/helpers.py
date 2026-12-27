"""Shared fixtures for the stdlib unittest suite."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))


def ev(role, content, **extra):
    """One Claude Code JSONL event line."""
    d = {"type": role, "message": {"role": role, "content": content}}
    d.update(extra)
    return json.dumps(d, ensure_ascii=False)


class TempHomeCase(unittest.TestCase):
    """Points HOME and AGENT_TWIN_HOME at a throwaway directory."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self._env = {k: os.environ.get(k) for k in ("HOME", "USERPROFILE", "AGENT_TWIN_HOME", "AGENT_TWIN_AUTOSAVE")}
        os.environ["HOME"] = str(self.home)
        os.environ["USERPROFILE"] = str(self.home)
        os.environ["AGENT_TWIN_HOME"] = str(self.home / ".claude" / "agent-twin")
        os.environ.pop("AGENT_TWIN_AUTOSAVE", None)

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()
