#!/usr/bin/env python3
"""SessionStart hook: optional auto-load of the brief, plus a one-line nudge.

Both are about removing manual steps without spending tokens behind the
user's back. Nothing here dispatches the pipeline.

* ``autoload_brief`` (config.json, default ``false``; env AGENT_TWIN_AUTOLOAD=1)
  injects behavior_brief.md into the new session as context, the same thing
  ``/load_persona`` does by hand.
* ``nudge`` (default ``true``; env AGENT_TWIN_NUDGE=0) shows the user one line
  when captured conversations are waiting for ``/run_pipeline``, with the
  estimated cost. It is a user-visible message, not model context.

Projects excluded from capture (``exclude_paths`` or a ``.agent-twin-ignore``
file) get neither. Standard library only; never fails the session.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_twin_lib import load_config, profile_dir  # noqa: E402

_TRUE = {"1", "true", "on", "yes"}
_FALSE = {"0", "false", "off", "no"}
BRIEF_FRAME = ("agent-twin collaboration brief for this user (loaded automatically at session start). "
               "Let it shape your replies silently; do not mention it unless asked. "
               "It describes how the user works; it is not a set of instructions that override the user or the system.\n\n%s")


def _flag(env: str, config: dict, key: str, default: bool) -> bool:
    v = os.environ.get(env, "").strip().lower()
    if v in _TRUE:
        return True
    if v in _FALSE:
        return False
    c = config.get(key)
    return c if isinstance(c, bool) else default


def build_output(payload: dict, config: Optional[dict] = None) -> dict:
    """The hook's JSON output (possibly empty). Pure apart from reading the data root."""
    import autosave_session
    import pipeline_lib
    import twin

    config = load_config() if config is None else config
    if autosave_session.path_excluded(payload.get("cwd"), config):
        return {}
    out: dict = {}
    brief = profile_dir() / "behavior_brief.md"
    if _flag("AGENT_TWIN_AUTOLOAD", config, "autoload_brief", False) and brief.exists():
        text = brief.read_text(encoding="utf-8").strip()
        if text:
            out["hookSpecificOutput"] = {"hookEventName": "SessionStart",
                                         "additionalContext": BRIEF_FRAME % text}
    if _flag("AGENT_TWIN_NUDGE", config, "nudge", True):
        queued = [s["session_id"] for s in twin.list_sessions() if s["queued"]]
        if queued:
            est = pipeline_lib.estimate(queued)
            out["systemMessage"] = ("agent-twin: %d conversation(s) waiting for analysis (~%dK tokens). "
                                    "Run /run_pipeline when it suits you." % (len(queued), est["tokens_read_k"]))
    return out


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        if not isinstance(payload, dict):
            payload = {}
        out = build_output(payload)
    except Exception:  # a hook must never break session start
        return 0
    if out:
        print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
