"""conversation.json / annotated.txt format, in code (standard library only).

skills/extract_gemini/TEMPLATE.md is the spec. Choosing *where* topic clusters
start and what they are called is a judgment call and stays with the model;
rendering the file and checking it against the spec is deterministic and lives
here, so every capture path produces byte-identical formatting.
"""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

SUMMARY_CHARS = 120
DEFAULT_CLUSTER_SIZE = 6

_HEADER_RE = re.compile(r"^### \[(?P<label>.+?) \| turns (?P<start>\d+)\+\]\s*$")
_TURN_RE = re.compile(r"^\[(?P<id>\d{3,})\] USER: ?(?P<text>.*)$")
_SUMMARY_RE = re.compile(r"^\s+AI summary: ?(?P<text>.*)$")


def collapse(text: str) -> str:
    return " ".join((text or "").split())


def summarize(text: str, limit: int = SUMMARY_CHARS) -> str:
    return collapse(text)[:limit - 3] + "..."  # 120 chars including the ellipsis


# ---------------------------------------------------------------------------
# conversation.json
# ---------------------------------------------------------------------------


def validate_conversation(data) -> List[str]:
    """Errors against the conversation.json schema; [] when valid."""
    if not isinstance(data, list):
        return ["conversation.json must be a JSON array of turn objects"]
    errors = []
    for i, turn in enumerate(data):
        if not isinstance(turn, dict):
            errors.append("turn %d: not an object" % i)
            continue
        if turn.get("order") != i:
            errors.append("turn %d: order is %r, expected %d (orders must be contiguous from 0)"
                          % (i, turn.get("order"), i))
        for key in ("user", "model"):
            if not isinstance(turn.get(key), str):
                errors.append("turn %d: %r must be a string" % (i, key))
    return errors


# ---------------------------------------------------------------------------
# annotated.txt
# ---------------------------------------------------------------------------


def default_clusters(n_turns: int, size: int = DEFAULT_CLUSTER_SIZE, first: int = 1) -> List[dict]:
    """Fixed-size fallback when no topic boundaries were chosen (turns first..n_turns)."""
    out = []
    for start in range(first, n_turns + 1, size):
        end = min(start + size - 1, n_turns)
        out.append({"label": "Turns %d-%d" % (start, end), "start": start})
    return out


def check_clusters(clusters, n_turns: int, first: int = 1) -> List[str]:
    errors = []
    if not isinstance(clusters, list) or not clusters:
        return ["clusters must be a non-empty list of {label, start}"]
    prev = first - 1
    for i, c in enumerate(clusters):
        if not isinstance(c, dict) or not isinstance(c.get("start"), int) or not collapse(str(c.get("label", ""))):
            errors.append("cluster %d: needs an integer 'start' and a non-empty 'label'" % i)
            continue
        if i == 0 and c["start"] != first:
            errors.append("the first cluster must start at turn %d" % first)
        if c["start"] <= prev:
            errors.append("cluster %d: start %d is not after the previous cluster's start" % (i, c["start"]))
        if c["start"] > n_turns:
            errors.append("cluster %d: start %d is past the last turn (%d)" % (i, c["start"], n_turns))
        prev = c["start"]
    return errors


def render_annotated(turns: List[dict], clusters: Optional[List[dict]] = None, first: int = 1) -> str:
    """Render turns[first-1:] (1-based turn ids) with the given cluster starts."""
    turns = turns[first - 1:]
    last = first + len(turns) - 1
    clusters = clusters if clusters is not None else default_clusters(last, first=first)
    errors = check_clusters(clusters, last, first) if turns else []
    if errors:
        raise ValueError("; ".join(errors))
    starts = {c["start"]: collapse(c["label"]) for c in clusters}
    out: List[str] = []
    for t in turns:
        n = t["order"] + 1
        if n in starts:
            out.append("### [%s | turns %d+]" % (starts[n], n))
        out.append("[%03d] USER: %s" % (n, collapse(t.get("user", ""))))
        out.append("      AI summary: %s" % summarize(t.get("model", "")))
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"


def covered_turns(annotated: str) -> int:
    """Highest k such that turns 1..k each appear exactly once, in order, in `annotated`."""
    clusters, _errors = parse_annotated(annotated)
    ids = [t for c in clusters for t in c["turns"]]
    k = 0
    for tid in ids:
        if tid != k + 1:
            break
        k = tid
    return k


def extend_annotated(annotated: str, turns: List[dict], clusters: Optional[List[dict]] = None) -> Tuple[str, int]:
    """Append clusters for turns that arrived after `annotated` was written.

    Existing clusters (and their labels) are kept as they are, so turn ids the
    analysts already cited stay valid. Returns (new_text, first_new_turn);
    first_new_turn is 0 when nothing was added.
    """
    k = covered_turns(annotated)
    if k >= len(turns):
        return annotated, 0
    tail = render_annotated(turns, clusters, first=k + 1)
    head = annotated.rstrip("\n")
    return (head + "\n\n" + tail) if head else tail, k + 1


def parse_annotated(text: str) -> Tuple[List[dict], List[str]]:
    """Clusters [{label, start, turns: [ids]}] plus format errors."""
    clusters: List[dict] = []
    errors: List[str] = []
    pending_summary = None
    for lineno, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        m = _HEADER_RE.match(line)
        if m:
            clusters.append({"label": m.group("label"), "start": int(m.group("start")), "turns": []})
            pending_summary = None
            continue
        m = _TURN_RE.match(line)
        if m:
            if not clusters:
                errors.append("line %d: turn [%s] appears before any cluster header" % (lineno, m.group("id")))
                clusters.append({"label": "", "start": int(m.group("id")), "turns": []})
            clusters[-1]["turns"].append(int(m.group("id")))
            pending_summary = int(m.group("id"))
            continue
        if _SUMMARY_RE.match(line) and pending_summary is not None:
            pending_summary = None
            continue
        errors.append("line %d: not a header, turn or AI summary line: %r" % (lineno, line[:60]))
    return clusters, errors


def validate_pair(turns: List[dict], annotated: str) -> List[str]:
    """TEMPLATE.md "Validation" steps 1-4."""
    errors = ["conversation.json: " + e for e in validate_conversation(turns)]
    clusters, fmt = parse_annotated(annotated)
    errors += ["annotated.txt: " + e for e in fmt]
    seen: dict = {}
    for c in clusters:
        if c["turns"] and c["turns"][0] != c["start"]:
            errors.append("annotated.txt: cluster %r says it starts at turn %d but its first turn is %d"
                          % (c["label"], c["start"], c["turns"][0]))
        if not c["turns"]:
            errors.append("annotated.txt: cluster %r has no turns" % c["label"])
        for tid in c["turns"]:
            seen[tid] = seen.get(tid, 0) + 1
    expected = set(range(1, len(turns) + 1)) if isinstance(turns, list) else set()
    for tid in sorted(set(seen) - expected):
        errors.append("annotated.txt: turn [%03d] has no matching turn in conversation.json" % tid)
    for tid in sorted(expected - set(seen)):
        errors.append("annotated.txt: turn [%03d] from conversation.json is missing" % tid)
    for tid, n in sorted(seen.items()):
        if n > 1:
            errors.append("annotated.txt: turn [%03d] appears %d times" % (tid, n))
    return errors
