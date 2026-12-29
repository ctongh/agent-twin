"""Deterministic /run_pipeline bookkeeping (standard library only, Python 3.8+).

Everything here used to be spelled out as prose in skills/run_pipeline/SKILL.md
and executed by the model by hand: the checkpoint files, the resume decision,
product verification and the soft cost preflight. The SKILL now calls these
through `twin.py` and keeps only the judgment calls (dispatch, verdicts).
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from agent_twin_lib import atomic_write_json, profile_dir, read_json, sessions_dir, turn_count

SESSION_PHASES = ("annotated_txt", "analysts")
GLOBAL_PHASES = ("phase1", "phase2", "phase3", "phase4", "final")
STATUSES = ("pending", "in_progress", "complete")
KG_TYPES = ("concepts", "emotions", "people", "events")
BRIEF_MAX_LINES = 80
CALLS_PER_SESSION = 12  # SKILL Step 2.1 working midpoint
CHARS_PER_TOKEN = 4


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def compact_stamp() -> str:
    """UTC stamp without colons, safe in Windows filenames."""
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


# ---------------------------------------------------------------------------
# State files
# ---------------------------------------------------------------------------


def session_state_path(session_id: str) -> Path:
    return sessions_dir() / session_id / "pipeline_state.json"


def global_state_path() -> Path:
    return profile_dir() / "pipeline_state.json"


def state_path(scope: str) -> Tuple[Path, Tuple[str, ...]]:
    """scope is "global" or a session id."""
    if scope == "global":
        return global_state_path(), GLOBAL_PHASES
    return session_state_path(scope), SESSION_PHASES


def archive_state(path: Path, kind: str = "") -> Optional[Path]:
    """Rename a state file to pipeline_state.[kind.]<stamp>.json. Never deletes."""
    if not path.exists():
        return None
    middle = (kind + ".") if kind else ""
    dest = path.with_name("pipeline_state.%s%s.json" % (middle, compact_stamp()))
    n = 1
    while dest.exists():
        n += 1
        dest = path.with_name("pipeline_state.%s%s-%d.json" % (middle, compact_stamp(), n))
    os.replace(str(path), str(dest))
    return dest


def load_state(path: Path) -> Optional[dict]:
    """The parsed state, or None when missing. A corrupt file is archived as
    pipeline_state.corrupt.<stamp>.json and treated as missing (SKILL Step 1.6)."""
    if not path.exists():
        return None
    data = read_json(path, default=None)
    if not isinstance(data, dict) or not isinstance(data.get("phases", {}), dict):
        archive_state(path, "corrupt")
        return None
    return data


def new_state(phases: Tuple[str, ...], scope: str) -> dict:
    ts = now_iso()
    state: Dict[str, object] = {"started_at": ts, "updated_at": ts,
                                "phases": {p: "pending" for p in phases}, "notes": ""}
    if scope != "global":
        state.update(session_id=scope, conversation_turns_at_analysis=0,
                     phase1_iterations=0, phase1_escalated=False)
    else:
        state.update(last_session_id=None, phase1_iteration_count=0,
                     phase1_meta_critic_verdict=None, phase1_escalated=False)
    return state


def set_phase(scope: str, phase: str, status: str, fields: Optional[dict] = None,
              note: str = "") -> dict:
    """Atomically move one phase to `status` and merge extra fields.

    Completing a session's `analysts` phase also records the current turn count
    as `conversation_turns_at_analysis`, which is what the queue compares against.
    """
    path, phases = state_path(scope)
    if phase not in phases:
        raise ValueError("unknown phase %r for %s state (expected one of %s)"
                         % (phase, "global" if scope == "global" else "session", ", ".join(phases)))
    if status not in STATUSES:
        raise ValueError("unknown status %r (expected one of %s)" % (status, ", ".join(STATUSES)))
    if scope != "global" and not (sessions_dir() / scope).is_dir():
        raise ValueError("no such session: %s" % scope)
    state = load_state(path) or new_state(phases, scope)
    state.setdefault("phases", {}).update({phase: status})
    for p in phases:
        state["phases"].setdefault(p, "pending")
    if scope != "global" and phase == "analysts" and status == "complete":
        state["conversation_turns_at_analysis"] = turn_count(sessions_dir() / scope)
    for k, v in (fields or {}).items():
        if k == "phases":
            raise ValueError("set phases one at a time")
        state[k] = v
    if note:
        state["notes"] = ("%s; %s" % (state.get("notes") or "", note)).lstrip("; ")
    state["updated_at"] = now_iso()
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, state)
    return state


# ---------------------------------------------------------------------------
# Resume decision (SKILL Step 0.2)
# ---------------------------------------------------------------------------


def _all_states() -> List[Tuple[str, Path, dict]]:
    out = []
    g = load_state(global_state_path())
    if g is not None:
        out.append(("global", global_state_path(), g))
    base = sessions_dir()
    if base.is_dir():
        for d in sorted(p for p in base.iterdir() if p.is_dir()):
            s = load_state(d / "pipeline_state.json")
            if s is not None:
                out.append((d.name, d / "pipeline_state.json", s))
    return out


def resume_check() -> dict:
    """Which branch of the Step 0.2 table applies.

    decision: "fresh" | "resume_in_progress" | "resume_boundary" | "rerun_prompt"
    """
    states = _all_states()
    if not states:
        return {"decision": "fresh", "prompt": None}
    in_progress = []
    for scope, _path, st in states:
        for phase, status in (st.get("phases") or {}).items():
            if status == "in_progress":
                in_progress.append({"scope": scope, "phase": phase, "updated_at": st.get("updated_at")})
    if in_progress:
        last = max(in_progress, key=lambda x: x["updated_at"] or "")
        return {"decision": "resume_in_progress", "phase": last["phase"], "scope": last["scope"],
                "updated_at": last["updated_at"],
                "prompt": "Found an interrupted pipeline run — last in-progress phase was `%s` at `%s`. "
                          "Resume? [Y/n]" % (last["phase"], last["updated_at"])}

    gphases = next((st.get("phases") or {} for scope, _p, st in states if scope == "global"), {})
    sessions_current = True
    for scope, _p, st in states:
        if scope == "global":
            continue
        turns = turn_count(sessions_dir() / scope)
        if (st.get("phases") or {}).get("analysts") != "complete" \
                or st.get("conversation_turns_at_analysis") != turns:
            sessions_current = False
    global_done = all(gphases.get(p) == "complete" for p in GLOBAL_PHASES)
    if global_done and sessions_current:
        return {"decision": "rerun_prompt",
                "prompt": "This session already has a complete profile. Re-run the pipeline from scratch? [y/N]"}

    done = [p for p in GLOBAL_PHASES if gphases.get(p) == "complete"]
    nxt = next((p for p in GLOBAL_PHASES if gphases.get(p) != "complete"), None)
    if not done:
        # Only per-session work exists; resume the session queue.
        return {"decision": "resume_boundary", "last_complete": None, "next_phase": "analysts",
                "prompt": "Found prior pipeline state. Resume the session queue? [Y/n]"}
    return {"decision": "resume_boundary", "last_complete": done[-1], "next_phase": nxt,
            "prompt": "Found prior pipeline state — last completed phase was `%s`. Resume from `%s`? [Y/n]"
                      % (done[-1], nxt or "re-verification")}


def archive_all_states() -> List[str]:
    """User declined a resume (or asked to re-run): archive every state file."""
    return [str(dest) for _s, path, _st in _all_states() for dest in [archive_state(path)] if dest]


# ---------------------------------------------------------------------------
# Product verification (Phase verify steps + Step 4 execution log)
# ---------------------------------------------------------------------------


def _count_md(d: Path, pattern: str = "*.md") -> int:
    return len(list(d.glob(pattern))) if d.is_dir() else 0


def _lines(p: Path) -> int:
    return len(p.read_text(encoding="utf-8").splitlines()) if p.exists() else 0


def verify_products(pdir: Optional[Path] = None) -> dict:
    """Check the five products the way the SKILL's verify steps describe.

    Returns {"ok": bool, "checks": [{"phase", "product", "ok", "detail"}], "counts": {...}}.
    """
    pdir = pdir or profile_dir()
    checks = []

    def add(phase, product, ok, detail):
        checks.append({"phase": phase, "product": product, "ok": bool(ok), "detail": detail})

    sov, cog, brief = pdir / "system_of_values.md", pdir / "cognitive_patterns.md", pdir / "behavior_brief.md"
    add("phase1", "system_of_values.md", sov.exists() and _lines(sov) > 0,
        "%d lines" % _lines(sov) if sov.exists() else "missing")
    add("phase2", "cognitive_patterns.md", cog.exists() and _lines(cog) > 0,
        "%d lines" % _lines(cog) if cog.exists() else "missing")
    kg = {t: _count_md(pdir / "knowledge_graph" / t) for t in KG_TYPES}
    add("phase3", "knowledge_graph/", sum(kg.values()) > 0,
        ", ".join("%d %s" % (n, t) for t, n in kg.items()))
    bps = _count_md(pdir / "behavioral_model", "BP-*.md")
    add("phase4", "behavioral_model/", bps > 0, "%d patterns" % bps)
    bl = _lines(brief)
    if not brief.exists():
        add("final", "behavior_brief.md", False, "missing")
    else:
        add("final", "behavior_brief.md", 0 < bl <= BRIEF_MAX_LINES,
            "%d lines%s" % (bl, "" if bl <= BRIEF_MAX_LINES else " (over the %d-line limit)" % BRIEF_MAX_LINES))
    return {"ok": all(c["ok"] for c in checks), "checks": checks,
            "counts": {"system_of_values_lines": _lines(sov), "cognitive_patterns_lines": _lines(cog),
                       "knowledge_graph": kg, "behavioral_patterns": bps, "brief_lines": bl}}


# ---------------------------------------------------------------------------
# Soft cost preflight (SKILL Step 2.1)
# ---------------------------------------------------------------------------


def estimate(session_ids: List[str]) -> dict:
    total = 0
    for sid in session_ids:
        d = sessions_dir() / sid
        ann = d / "annotated.txt"
        analyzed = analyzed_turns(sid)
        if ann.exists() and analyzed:
            # Incremental: the analysts only read the new turns.
            total += len(delta_text(ann.read_text(encoding="utf-8"), analyzed,
                                    turn_count(d)).encode("utf-8"))
        else:
            src = ann if ann.exists() else d / "conversation.json"
            if src.exists():
                total += src.stat().st_size
    tokens = total // CHARS_PER_TOKEN
    n = len(session_ids)
    k = round(tokens * CALLS_PER_SESSION / 1000)
    return {"sessions": n, "bytes": total, "tokens_per_pass": tokens,
            "tokens_read_k": k, "subagent_calls": n * CALLS_PER_SESSION,
            "line": "Estimated work: %d session(s), ~%dK tokens read across ~%d subagent calls. Proceeding..."
                    % (n, k, n * CALLS_PER_SESSION)}


# ---------------------------------------------------------------------------
# Incremental analysis: only send new turns to the analysts
# ---------------------------------------------------------------------------


def analyzed_turns(session_id: str) -> int:
    st = load_state(session_state_path(session_id)) or {}
    n = st.get("conversation_turns_at_analysis")
    # Only set when analysts complete, so an interrupted re-analysis keeps the
    # count from the last complete run.
    return n if isinstance(n, int) and n > 0 else 0


def delta_text(annotated: str, analyzed: int, total: int) -> str:
    """The part of annotated.txt the analysts have not seen, with a short preamble.

    Returns the whole file when nothing was analyzed yet.
    """
    from capture_format import parse_annotated  # local: keeps import order simple

    if analyzed <= 0:
        return annotated
    clusters, _ = parse_annotated(annotated)
    earlier = [c["label"] for c in clusters if c["turns"] and c["turns"][0] <= analyzed]
    lines = annotated.splitlines()
    marker = "[%03d] USER:" % (analyzed + 1)
    idx = next((i for i, l in enumerate(lines) if l.startswith(marker)), None)
    if idx is None:
        return ""
    body = lines[idx:]
    if not (idx > 0 and lines[idx - 1].startswith("### [")):
        containing = next((c["label"] for c in reversed(clusters)
                           if c["turns"] and c["turns"][0] <= analyzed + 1), "continued")
        body = ["### [%s (continued) | turns %d+]" % (containing, analyzed + 1)] + body
    else:
        body = [lines[idx - 1]] + body
    pre = ["# Incremental update: turns %d-%d of %d are new." % (analyzed + 1, total, total),
           "# Turns 1-%d were analyzed in an earlier run; their findings are in EXISTING_REPORT_PATH." % analyzed,
           "# Earlier topic clusters, for context only: %s" % ("; ".join(earlier) or "(none)"), ""]
    return "\n".join(pre + body).rstrip("\n") + "\n"


def prepare_delta(session_id: str, clusters: Optional[List[dict]] = None) -> dict:
    """Bring annotated.txt up to date with conversation.json and write delta.txt.

    mode is "full" (never analyzed: analysts read annotated.txt), "incremental"
    (analysts read delta.txt in update mode) or "none" (no new turns).
    """
    import capture_format as cf

    d = sessions_dir() / session_id
    turns = read_json(d / "conversation.json", default=None)
    errors = cf.validate_conversation(turns)
    if errors:
        raise ValueError("conversation.json is invalid: " + "; ".join(errors[:3]))
    ann_path = d / "annotated.txt"
    old = ann_path.read_text(encoding="utf-8") if ann_path.exists() else ""
    if old and cf.covered_turns(old) > len(turns):
        raise ValueError("annotated.txt covers more turns than conversation.json; regenerate it")
    new, first_new = cf.extend_annotated(old, turns, clusters)
    if new != old:
        from agent_twin_lib import atomic_write_text
        atomic_write_text(ann_path, new)
    analyzed = min(analyzed_turns(session_id), len(turns))
    total = len(turns)
    out = {"session_id": session_id, "analyzed_turns": analyzed, "total_turns": total,
           "new_turns": total - analyzed, "annotated_path": str(ann_path),
           "annotated_extended_from": first_new or None}
    if analyzed == 0:
        out.update(mode="full", input_path=str(ann_path))
    elif analyzed >= total:
        out.update(mode="none", input_path=None)
    else:
        from agent_twin_lib import atomic_write_text
        delta_path = d / "delta.txt"
        text = delta_text(new, analyzed, total)
        atomic_write_text(delta_path, text)
        out.update(mode="incremental", input_path=str(delta_path),
                   bytes_full=len(new.encode("utf-8")), bytes_delta=len(text.encode("utf-8")))
    return out


# ---------------------------------------------------------------------------
# Size budgets: consolidate instead of growing forever
# ---------------------------------------------------------------------------

DEFAULT_BUDGETS = {
    "analysis_report_lines": 220,     # each results/profile/analyses/*.md
    "system_of_values_lines": 160,
    "cognitive_patterns_lines": 140,
    "behavioral_patterns": 25,        # BP-*.md files
    "knowledge_graph_nodes": 60,
}
SIMILAR_TRIGGER = 0.75
SIMILAR_NODE = 0.85


def _frontmatter_value(path: Path, key: str) -> str:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return ""
    for line in text.split("\n---", 1)[0].splitlines()[1:]:
        k, sep, v = line.partition(":")
        if sep and k.strip() == key:
            return v.strip().strip("\"'")
    return ""


def _norm(s: str) -> str:
    return " ".join("".join(ch.lower() if ch.isalnum() else " " for ch in s).split())


def merge_candidates(pdir: Optional[Path] = None) -> List[dict]:
    """Pairs that look like the same thing written twice (append-style drift)."""
    import difflib

    pdir = pdir or profile_dir()
    out = []
    bps = sorted((pdir / "behavioral_model").glob("BP-*.md")) if (pdir / "behavioral_model").is_dir() else []
    triggers = [(p.name, _norm(_frontmatter_value(p, "trigger"))) for p in bps]
    for i, (a, ta) in enumerate(triggers):
        for b, tb in triggers[i + 1:]:
            if ta and tb:
                r = difflib.SequenceMatcher(None, ta, tb).ratio()
                if r >= SIMILAR_TRIGGER:
                    out.append({"kind": "behavior_pattern", "a": a, "b": b, "similarity": round(r, 2)})
    kg = pdir / "knowledge_graph"
    nodes = sorted(str(p.relative_to(kg)).replace("\\", "/") for p in kg.rglob("*.md")) if kg.is_dir() else []
    names = [(n, _norm(Path(n).stem)) for n in nodes]
    for i, (a, na) in enumerate(names):
        for b, nb in names[i + 1:]:
            r = difflib.SequenceMatcher(None, na, nb).ratio()
            if r >= SIMILAR_NODE:
                out.append({"kind": "knowledge_graph", "a": a, "b": b, "similarity": round(r, 2)})
    return out


def budget_report(pdir: Optional[Path] = None, budgets: Optional[dict] = None) -> dict:
    """Which products are over budget and should be consolidated (rewritten), not appended to."""
    pdir = pdir or profile_dir()
    b = dict(DEFAULT_BUDGETS)
    b.update({k: v for k, v in (budgets or {}).items() if k in DEFAULT_BUDGETS and isinstance(v, int)})
    over = []

    def check(product, value, limit):
        if value > limit:
            over.append({"product": product, "value": value, "limit": limit})

    for rep in sorted((pdir / "analyses").glob("*.md")) if (pdir / "analyses").is_dir() else []:
        check("analyses/" + rep.name, _lines(rep), b["analysis_report_lines"])
    check("system_of_values.md", _lines(pdir / "system_of_values.md"), b["system_of_values_lines"])
    check("cognitive_patterns.md", _lines(pdir / "cognitive_patterns.md"), b["cognitive_patterns_lines"])
    check("behavioral_model/", _count_md(pdir / "behavioral_model", "BP-*.md"), b["behavioral_patterns"])
    kg = pdir / "knowledge_graph"
    check("knowledge_graph/", len(list(kg.rglob("*.md"))) if kg.is_dir() else 0, b["knowledge_graph_nodes"])
    merges = merge_candidates(pdir)
    return {"consolidate": bool(over or merges), "over_budget": over,
            "merge_candidates": merges, "budgets": b}
