#!/usr/bin/env python3
"""
Capture a Claude Code session into agent-twin's data root.

Two callers:

* **Stop hook** (``hooks/hooks.json``) — Claude Code pipes the hook payload
  (``session_id``, ``transcript_path``, ``cwd``, ``hook_event_name``) on stdin
  after every assistant reply. The script runs silently and always exits 0.
* **/save_session** — the skill pipes ``{"session_id": "<uuid>"}``. In this
  manual mode the script prints a one-line JSON summary the skill reports back.

Output: ``personalized/saves/session/<date>_<session-id[:12]>/``
  conversation.json   turns [{order, user, model}] (schema: skills/extract_gemini/TEMPLATE.md)
  session_meta.json   turn_count, saved_at, source fingerprint, redaction count
  meta.yaml           only when truncation was applied (save_session Step 4)

Privacy controls (automatic capture only — an explicit /save_session always runs):
  * ``AGENT_TWIN_AUTOSAVE=0`` in the environment disables the hook.
  * ``{"autosave": false}`` in ``~/.claude/agent-twin/config.json`` disables it.
  * ``{"exclude_paths": ["/work/client-x"]}`` skips sessions started under those paths.
  * A ``.agent-twin-ignore`` file in the project directory (or any parent) skips it.
Secrets that look like credentials are redacted before anything touches disk,
unless ``{"redact_secrets": false}`` is set in config.json.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_twin_lib import (  # noqa: E402
    atomic_write_json,
    atomic_write_text,
    ensure_data_dirs,
    load_config,
    parse_transcript_lines,
    read_json,
    redact_secrets,
    sessions_dir,
    truncate_turns,
)

IGNORE_MARKER = ".agent-twin-ignore"
_FALSY = {"0", "false", "off", "no"}


def autosave_disabled(cwd: Optional[str], config: dict) -> Optional[str]:
    """Return a reason string if automatic capture should be skipped."""
    if os.environ.get("AGENT_TWIN_AUTOSAVE", "").strip().lower() in _FALSY:
        return "AGENT_TWIN_AUTOSAVE disables autosave"
    if config.get("autosave") is False:
        return "config.json sets autosave=false"
    return path_excluded(cwd, config)


def path_excluded(cwd: Optional[str], config: dict) -> Optional[str]:
    """Reason string if `cwd` is opted out via exclude_paths or a .agent-twin-ignore file."""
    if not cwd:
        return None
    try:
        here = Path(cwd).expanduser().resolve()
    except (OSError, RuntimeError):
        return None
    for excluded in config.get("exclude_paths") or []:
        try:
            ex = Path(excluded).expanduser().resolve()
        except (OSError, RuntimeError, TypeError):
            continue
        if here == ex or ex in here.parents:
            return "cwd is under an excluded path"
    for d in [here, *here.parents]:
        if (d / IGNORE_MARKER).exists():
            return "%s found in %s" % (IGNORE_MARKER, d)
    return None


def find_transcript(session_id: str, transcript_path: Optional[str]) -> Optional[Path]:
    """Prefer the hook's ``transcript_path``; fall back to scanning ~/.claude/projects."""
    if transcript_path:
        p = Path(transcript_path).expanduser()
        if p.is_file():
            return p
    projects = Path.home() / ".claude" / "projects"
    if not projects.is_dir():
        return None
    for candidate in projects.glob("*/%s.jsonl" % session_id):
        if candidate.is_file():
            return candidate
    return None


def resolve_save_dir(session_id: str) -> Path:
    """Reuse ``*_<prefix>`` if it exists (sessions spanning midnight), else today's."""
    base = sessions_dir()
    prefix = session_id[:12]
    if base.exists():
        for d in sorted(base.glob("*_%s" % prefix)):
            if d.is_dir():
                return d
    return base / ("%s_%s" % (datetime.now().strftime("%Y-%m-%d"), prefix))


def capture(payload: dict, *, hook_mode: bool) -> dict:
    """Run one capture. Returns a status dict (also used by tests)."""
    session_id = str(payload.get("session_id") or "").strip()
    if not session_id:
        return {"status": "skipped", "reason": "no session_id"}

    config = load_config()
    if hook_mode:
        reason = autosave_disabled(payload.get("cwd"), config)
        if reason:
            return {"status": "skipped", "reason": reason}

    transcript = find_transcript(session_id, payload.get("transcript_path"))
    if transcript is None:
        return {"status": "error", "reason": "transcript not found for session %s" % session_id}

    ensure_data_dirs()
    save_dir = resolve_save_dir(session_id)
    stat = transcript.stat()
    fingerprint = {"source_size": stat.st_size, "source_mtime_ns": stat.st_mtime_ns}

    # The Stop hook fires after *every* reply. Skip the re-parse when the
    # transcript hasn't changed since the last capture.
    old_meta = read_json(save_dir / "session_meta.json", default={}) or {}
    if (old_meta.get("source_size") == fingerprint["source_size"]
            and old_meta.get("source_mtime_ns") == fingerprint["source_mtime_ns"]
            and (save_dir / "conversation.json").exists()):
        return {"status": "unchanged", "save_dir": str(save_dir),
                "turn_count": old_meta.get("turn_count", 0)}

    try:
        with transcript.open(encoding="utf-8", errors="replace") as fh:
            turns = parse_transcript_lines(fh)
    except OSError as exc:
        return {"status": "error", "reason": "cannot read transcript: %s" % exc}

    if not turns:
        return {"status": "skipped", "reason": "no human turns in transcript"}

    redactions = 0
    if config.get("redact_secrets", True) is not False:
        for t in turns:
            t["user"], n1 = redact_secrets(t["user"])
            t["model"], n2 = redact_secrets(t["model"])
            redactions += n1 + n2

    turns, trunc = truncate_turns(turns)

    save_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(save_dir / "conversation.json", turns)
    if trunc["truncation_applied"]:
        atomic_write_text(save_dir / "meta.yaml", "".join(
            "%s: %s\n" % (k, json.dumps(v)) for k, v in trunc.items()))

    meta = {
        "session_id": session_id,
        "source": "claude_code",
        "turn_count": len(turns),
        "total_chars": trunc["total_chars"],
        "truncation_applied": trunc["truncation_applied"],
        "redactions": redactions,
        "saved_at": datetime.now().isoformat(timespec="seconds"),
    }
    meta.update(fingerprint)
    atomic_write_json(save_dir / "session_meta.json", meta)
    result = {"status": "saved", "save_dir": str(save_dir)}
    for k in ("turn_count", "total_chars", "truncation_applied", "redactions"):
        result[k] = meta[k]
    return result


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    hook_mode = bool(payload.get("hook_event_name"))
    try:
        result = capture(payload, hook_mode=hook_mode)
    except Exception as exc:  # a hook must never crash the user's session
        result = {"status": "error", "reason": repr(exc)}
    if hook_mode:
        return 0
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] in ("saved", "unchanged") else 1


if __name__ == "__main__":
    sys.exit(main())
