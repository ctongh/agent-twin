#!/usr/bin/env python3
"""agent-twin helper CLI (standard library only, Python 3.8+).

Deterministic bookkeeping that the SKILLs used to do by hand in the model's
context — cheaper, faster and not prone to misreading a JSON field.

  twin.py status [--json]          Inventory: sessions, queue, profile freshness, next step
  twin.py queue  [--json]          The /run_pipeline session queue (run_pipeline Step 1 rules)
  twin.py snapshot [--label TEXT]  Archive the current profile into results/history/<UTC>/
  twin.py history [--json]         List profile snapshots, newest first
  twin.py diff [OLD] [NEW]         Diff the brief + pattern/node sets between two versions
                                   (defaults: latest snapshot vs current profile;
                                    either side may be a snapshot id or "current")

Data root: $HOME/.claude/agent-twin (override with AGENT_TWIN_HOME).
"""
from __future__ import annotations

import argparse
import difflib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_twin_lib import (  # noqa: E402
    atomic_write_json,
    history_dir,
    profile_dir,
    read_json,
    sessions_dir,
    turn_count,
)

PRODUCTS = ("behavior_brief.md", "system_of_values.md", "cognitive_patterns.md",
            "knowledge_graph", "behavioral_model")
STALE_DAYS = 30


# ---------------------------------------------------------------------------
# Session inventory / queue
# ---------------------------------------------------------------------------


def list_sessions() -> List[dict]:
    """Every capture under saves/session/ that has a conversation.json, oldest first."""
    base = sessions_dir()
    if not base.is_dir():
        return []
    out = []
    for d in sorted(p for p in base.iterdir() if p.is_dir()):
        conv = d / "conversation.json"
        if not conv.exists():
            continue
        state = read_json(d / "pipeline_state.json", default=None)
        meta = read_json(d / "session_meta.json", default={}) or {}
        turns = turn_count(d)
        analyzed_at = None
        analysts_done = False
        if isinstance(state, dict):
            analysts_done = (state.get("phases") or {}).get("analysts") == "complete"
            analyzed_at = state.get("conversation_turns_at_analysis")
        if not isinstance(state, dict):
            reason = "never analyzed"
        elif not analysts_done:
            reason = "interrupted"
        elif isinstance(analyzed_at, int) and turns > analyzed_at:
            reason = "new turns (%d -> %d)" % (analyzed_at, turns)
        else:
            reason = None
        out.append({
            "session_id": d.name,
            "path": str(d),
            "source": meta.get("source", "unknown"),
            "turn_count": turns,
            "annotated": (d / "annotated.txt").exists(),
            "redactions": meta.get("redactions", 0),
            "mtime": datetime.fromtimestamp(conv.stat().st_mtime, timezone.utc).isoformat(timespec="seconds"),
            "queued": reason is not None,
            "queue_reason": reason,
        })
    return out


def profile_status() -> dict:
    pdir = profile_dir()
    brief = pdir / "behavior_brief.md"
    status: Dict[str, object] = {"profile_dir": str(pdir), "products": {}}
    for name in PRODUCTS:
        p = pdir / name
        if p.is_dir():
            status["products"][name] = len(list(p.rglob("*.md")))  # type: ignore[index]
        else:
            status["products"][name] = p.exists()  # type: ignore[index]
    if brief.exists():
        mtime = datetime.fromtimestamp(brief.stat().st_mtime, timezone.utc)
        age = (datetime.now(timezone.utc) - mtime).days
        status.update(brief_updated=mtime.isoformat(timespec="seconds"), brief_age_days=age,
                      brief_lines=len(brief.read_text(encoding="utf-8").splitlines()),
                      brief_stale=age > STALE_DAYS)
    gstate = read_json(pdir / "pipeline_state.json", default=None)
    if isinstance(gstate, dict):
        status["global_phases"] = gstate.get("phases", {})
    return status


def next_step(sessions: List[dict], profile: dict) -> str:
    if not sessions:
        return "/counselor  (no captured conversations yet)"
    queued = [s for s in sessions if s["queued"]]
    phases = profile.get("global_phases") or {}
    if any(v == "in_progress" for v in phases.values()):
        return "/run_pipeline  (resume the interrupted run)"
    if queued:
        return "/run_pipeline  (%d session(s) waiting)" % len(queued)
    if not profile["products"].get("behavior_brief.md"):
        return "/run_pipeline"
    if profile.get("brief_stale"):
        return "/counselor, then /run_pipeline  (brief is over %d days old)" % STALE_DAYS
    return "/load_persona  (profile is up to date)"


def cmd_status(args) -> int:
    sessions = list_sessions()
    profile = profile_status()
    report = {"sessions": sessions, "profile": profile,
              "snapshots": len(list_snapshots()), "next": next_step(sessions, profile)}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print("Captured sessions: %d (%d queued for analysis)"
          % (len(sessions), sum(s["queued"] for s in sessions)))
    for s in sessions:
        flag = ("  <- " + s["queue_reason"]) if s["queued"] else ""
        print("  %-28s %4d turns  %-12s%s" % (s["session_id"], s["turn_count"], s["source"], flag))
    print("\nProfile: %s" % profile["profile_dir"])
    for name, v in profile["products"].items():
        shown = ("%d files" % v) if isinstance(v, int) and not isinstance(v, bool) else ("yes" if v else "missing")
        print("  %-22s %s" % (name, shown))
    if "brief_updated" in profile:
        print("  brief: %s lines, updated %s (%d days ago)%s" % (
            profile["brief_lines"], profile["brief_updated"][:10], profile["brief_age_days"],
            "  [stale]" if profile["brief_stale"] else ""))
    print("Snapshots in history: %d" % report["snapshots"])
    print("\nNext: %s" % report["next"])
    return 0


def cmd_queue(args) -> int:
    queue = [s for s in list_sessions() if s["queued"]]
    if args.json:
        print(json.dumps(queue, ensure_ascii=False, indent=2))
    else:
        for s in queue:
            print("%s\t%s" % (s["session_id"], s["queue_reason"]))
    return 0


# ---------------------------------------------------------------------------
# Profile history
# ---------------------------------------------------------------------------


def list_snapshots() -> List[dict]:
    hdir = history_dir()
    if not hdir.is_dir():
        return []
    snaps = []
    for d in sorted((p for p in hdir.iterdir() if p.is_dir()), reverse=True):
        meta = read_json(d / "snapshot.json", default={}) or {}
        snaps.append({"id": d.name, "path": str(d), "label": meta.get("label", ""),
                      "created_at": meta.get("created_at", "")})
    return snaps


def take_snapshot(label: str = "") -> Optional[Path]:
    """Copy current products into history/<UTC timestamp>/. None if nothing to save."""
    pdir = profile_dir()
    present = [n for n in PRODUCTS if (pdir / n).exists()]
    if not present:
        return None
    now = datetime.now(timezone.utc)
    sid = now.strftime("%Y%m%dT%H%M%SZ")  # no colons: Windows-safe
    dest = history_dir() / sid
    n = 1
    while dest.exists():
        n += 1
        dest = history_dir() / ("%s-%d" % (sid, n))
    dest.mkdir(parents=True)
    for name in present:
        src = pdir / name
        if src.is_dir():
            shutil.copytree(src, dest / name)
        else:
            shutil.copy2(src, dest / name)
    atomic_write_json(dest / "snapshot.json", {
        "created_at": now.isoformat(timespec="seconds"), "label": label, "products": present})
    return dest


def cmd_snapshot(args) -> int:
    dest = take_snapshot(args.label or "")
    if dest is None:
        print("Nothing to snapshot: no profile products in %s" % profile_dir())
        return 0
    print("Snapshot saved: %s" % dest)
    return 0


def cmd_history(args) -> int:
    snaps = list_snapshots()
    if args.json:
        print(json.dumps(snaps, ensure_ascii=False, indent=2))
        return 0
    if not snaps:
        print("No snapshots yet. /run_pipeline takes one automatically before it rebuilds.")
        return 0
    for s in snaps:
        print("%s  %s" % (s["id"], s["label"]))
    return 0


def _resolve_version(ref: Optional[str], default: str) -> Path:
    ref = ref or default
    if ref == "current":
        return profile_dir()
    if ref == "latest":
        snaps = list_snapshots()
        if not snaps:
            raise SystemExit("No snapshots in %s" % history_dir())
        return Path(snaps[0]["path"])
    p = history_dir() / ref
    if not p.is_dir():
        raise SystemExit("Unknown snapshot %r. Run `twin.py history` to list ids." % ref)
    return p


def _node_set(root: Path, product: str) -> set:
    base = root / product
    if not base.is_dir():
        return set()
    return {str(p.relative_to(base)).replace("\\", "/") for p in base.rglob("*.md")}


def diff_versions(old: Path, new: Path) -> str:
    lines: List[str] = []
    ob, nb = old / "behavior_brief.md", new / "behavior_brief.md"
    a = ob.read_text(encoding="utf-8").splitlines() if ob.exists() else []
    b = nb.read_text(encoding="utf-8").splitlines() if nb.exists() else []
    brief_diff = list(difflib.unified_diff(a, b, "brief@" + old.name, "brief@" + new.name, lineterm=""))
    lines.append("== behavior_brief.md ==")
    lines.extend(brief_diff or ["(no change)"])
    for product in ("behavioral_model", "knowledge_graph"):
        before, after = _node_set(old, product), _node_set(new, product)
        added, removed = sorted(after - before), sorted(before - after)
        changed = sorted(
            f for f in before & after
            if (old / product / f).read_bytes() != (new / product / f).read_bytes())
        lines.append("\n== %s: +%d added, -%d removed, ~%d changed =="
                     % (product, len(added), len(removed), len(changed)))
        lines.extend("  + " + f for f in added)
        lines.extend("  - " + f for f in removed)
        lines.extend("  ~ " + f for f in changed)
    return "\n".join(lines)


def cmd_diff(args) -> int:
    old = _resolve_version(args.old, "latest")
    new = _resolve_version(args.new, "current")
    print(diff_versions(old, new))
    return 0


# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="twin.py", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("status", cmd_status), ("queue", cmd_queue), ("history", cmd_history)):
        p = sub.add_parser(name)
        p.add_argument("--json", action="store_true")
        p.set_defaults(fn=fn)
    p = sub.add_parser("snapshot")
    p.add_argument("--label", default="")
    p.set_defaults(fn=cmd_snapshot)
    p = sub.add_parser("diff")
    p.add_argument("old", nargs="?", help="snapshot id, 'latest' (default) or 'current'")
    p.add_argument("new", nargs="?", help="snapshot id or 'current' (default)")
    p.set_defaults(fn=cmd_diff)
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")  # zh-TW briefs on Windows consoles
        except Exception:
            pass
    args = build_parser().parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
