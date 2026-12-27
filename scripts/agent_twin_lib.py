"""Shared helpers for agent-twin's Python tooling (standard library only).

Used by:
  - scripts/autosave_session.py  (Stop hook + /save_session)
  - scripts/twin.py              (/twin_status, /persona_history, pipeline helpers)

Python 3.8+ compatible. No third-party packages.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

#: Environment variable that overrides the data root (tests, portable installs).
DATA_ROOT_ENV = "AGENT_TWIN_HOME"


def data_root() -> Path:
    """Return ``$HOME/.claude/agent-twin`` unless ``AGENT_TWIN_HOME`` overrides it."""
    override = os.environ.get(DATA_ROOT_ENV)
    if override:
        return Path(override).expanduser()
    return Path.home() / ".claude" / "agent-twin"


def personalized_dir() -> Path:
    return data_root() / "personalized"


def sessions_dir() -> Path:
    return personalized_dir() / "saves" / "session"


def profile_dir() -> Path:
    return personalized_dir() / "results" / "profile"


def history_dir() -> Path:
    return personalized_dir() / "results" / "history"


def config_path() -> Path:
    return data_root() / "config.json"


def ensure_data_dirs() -> None:
    sessions_dir().mkdir(parents=True, exist_ok=True)
    profile_dir().mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# IO
# ---------------------------------------------------------------------------


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Write text atomically: write to ``<path>.tmp``, then ``os.replace``.

    ``os.replace`` is atomic on POSIX and on same-volume NTFS renames. A killed
    process (Stop hook timeout, OS shutdown, disk full) can no longer leave a
    half-written file at the final path; the worst case is a leftover ``.tmp``
    sibling that the next run overwrites.
    """
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding=encoding)
    os.replace(tmp, path)


def atomic_write_json(path: Path, data) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def read_json(path: Path, default=None):
    """Read JSON, returning ``default`` if the file is missing or unparseable."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def load_config() -> dict:
    """User config at ``<data_root>/config.json``. Missing/corrupt -> ``{}``."""
    cfg = read_json(config_path(), default={})
    return cfg if isinstance(cfg, dict) else {}


# ---------------------------------------------------------------------------
# Secret redaction
# ---------------------------------------------------------------------------

# Each entry: (label, compiled pattern, group index to redact or 0 for whole match).
# Patterns are deliberately conservative — a false negative leaks one secret
# into a git-ignored local folder; a false positive silently corrupts the
# evidence the analysts read. We only match shapes that are unambiguous.
_SECRET_PATTERNS: List[Tuple[str, "re.Pattern[str]", int]] = [
    ("PRIVATE_KEY", re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z ]*PRIVATE KEY-----"), 0),
    ("ANTHROPIC_KEY", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}"), 0),
    ("OPENAI_KEY", re.compile(r"\bsk-(?:proj-)?(?=[A-Za-z0-9_\-]*\d)[A-Za-z0-9_\-]{20,}"), 0),
    ("GITHUB_TOKEN", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})"), 0),
    ("AWS_ACCESS_KEY", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), 0),
    ("GOOGLE_API_KEY", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"), 0),
    ("SLACK_TOKEN", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"), 0),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"), 0),
    ("AZURE_CONN_STRING", re.compile(r"(AccountKey=)([A-Za-z0-9+/=]{20,})"), 2),
    # key=value / key: value assignments for obviously secret names. Values that
    # look like code (``$VAR``, ``{{tpl}}``, ``getPassword()``) are left alone.
    ("SECRET_ASSIGNMENT", re.compile(
        r"(?i)\b((?:password|passwd|pwd|secret|api[_-]?key|access[_-]?token|client[_-]?secret)"
        r"\s*[:=]\s*[\"']?)(?![\$\{<(%])(?![\w.]*\()([^\s\"']{6,})"), 2),
]


def redact_secrets(text: str) -> Tuple[str, int]:
    """Replace credential-shaped substrings with ``[REDACTED:<LABEL>]``.

    Returns ``(redacted_text, number_of_replacements)``.
    """
    if not text:
        return text, 0
    total = 0
    for label, pattern, group in _SECRET_PATTERNS:
        token = "[REDACTED:%s]" % label

        def _sub(m: "re.Match[str]", _group=group, _token=token) -> str:
            if _group == 0:
                return _token
            start, end = m.span(_group)
            whole_start = m.start(0)
            s = m.group(0)
            return s[: start - whole_start] + _token + s[end - whole_start:]

        text, n = pattern.subn(_sub, text)
        total += n
    return text, total


# ---------------------------------------------------------------------------
# Claude Code transcript (JSONL) parsing
# ---------------------------------------------------------------------------

# Harness-injected wrappers that are not things the human typed.
_HARNESS_TAG_RE = re.compile(
    r"<(system-reminder|local-command-stdout|local-command-stderr|command-message|"
    r"command-args|user-prompt-submit-hook)>[\s\S]*?</\1>"
)
_COMMAND_NAME_RE = re.compile(r"<command-name>\s*([^<]*?)\s*</command-name>")
_INTERRUPT_RE = re.compile(r"^\[Request interrupted by user[^\]]*\]$")


def _content_blocks(content) -> list:
    if isinstance(content, list):
        return [b for b in content if isinstance(b, dict)]
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return []


def clean_user_text(raw: str) -> str:
    """Strip harness wrappers from a user message.

    ``<command-name>/foo</command-name>`` collapses to ``/foo`` so that slash
    commands the user typed still show up as their own words; everything the
    harness injected (system reminders, command stdout, hook output) is removed.
    """
    text = _COMMAND_NAME_RE.sub(lambda m: m.group(1), raw)
    text = _HARNESS_TAG_RE.sub("", text)
    text = text.strip()
    if _INTERRUPT_RE.match(text):
        return ""
    return text


def parse_transcript_lines(lines: Iterable[str]) -> List[dict]:
    """Turn Claude Code JSONL events into ``[{order, user, model}, ...]``.

    One turn = one human prompt + every assistant text block until the next
    human prompt. Handles the shapes that broke the original parser:

    * ``tool_result`` events arrive with ``role: user`` but are not human
      input — they no longer split a reply into fragments with empty ``user``.
    * Subagent traffic (``isSidechain``), harness meta messages (``isMeta``),
      compaction summaries and non-message events are skipped.
    * Assistant ``thinking`` / ``tool_use`` blocks are ignored; only visible
      text is kept.
    """
    turns: List[dict] = []
    pending_user: Optional[str] = None
    chunks: List[str] = []

    def flush() -> None:
        nonlocal pending_user, chunks
        if pending_user is not None:
            turns.append({
                "order": len(turns),
                "user": pending_user,
                "model": "\n\n".join(c for c in chunks if c).strip(),
            })
        pending_user = None
        chunks = []

    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("isSidechain") or event.get("isMeta") or event.get("isCompactSummary"):
            continue
        msg = event.get("message")
        if not isinstance(msg, dict):
            continue
        role = msg.get("role") or event.get("type")
        blocks = _content_blocks(msg.get("content"))

        if role == "user":
            # tool_result-only messages are machine output, not a new prompt.
            texts = [b.get("text", "") for b in blocks if b.get("type") == "text"]
            if not texts:
                continue
            text = clean_user_text("\n".join(texts))
            if not text:
                continue
            flush()
            pending_user = text
        elif role == "assistant":
            for b in blocks:
                if b.get("type") == "text" and b.get("text", "").strip():
                    chunks.append(b["text"].strip())

    flush()
    return turns


def truncate_turns(turns: List[dict], budget: int = 500_000,
                   thresholds: Tuple[int, ...] = (2000, 1000)) -> Tuple[List[dict], dict]:
    """Bound total size while keeping user text lossless (save_session Step 4).

    Returns ``(turns, meta)`` where ``meta`` has ``total_chars``,
    ``truncation_applied`` and ``truncation_threshold``.
    """
    def size(ts: List[dict]) -> int:
        return sum(len(t["user"]) + len(t["model"]) for t in ts)

    original = size(turns)
    meta = {"total_chars": original, "truncation_applied": False, "truncation_threshold": None}
    if original <= budget:
        return turns, meta
    current = turns
    for limit in thresholds:
        current = [
            dict(t, model=(t["model"][:limit] + "...[truncated]") if len(t["model"]) > limit else t["model"])
            for t in turns
        ]
        meta.update(truncation_applied=True, truncation_threshold=limit)
        if size(current) <= budget:
            break
    meta["total_chars"] = size(current)
    return current, meta


def turn_count(session_path: Path) -> int:
    """Turn count from ``session_meta.json``, falling back to ``conversation.json``."""
    meta = read_json(session_path / "session_meta.json", default={}) or {}
    if isinstance(meta.get("turn_count"), int):
        return meta["turn_count"]
    conv = read_json(session_path / "conversation.json", default=[])
    return len(conv) if isinstance(conv, list) else 0
