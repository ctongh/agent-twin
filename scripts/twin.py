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

Pipeline bookkeeping used by /run_pipeline (see scripts/pipeline_lib.py):
  twin.py resume-check [--json]    Step 0: which resume branch applies
  twin.py archive-state            Step 0: user declined a resume; archive every state file
  twin.py state SCOPE PHASE STATUS [--set KEY=JSON]... [--note TEXT]
                                   Atomically update a checkpoint. SCOPE is "global" or a session id
  twin.py state SCOPE --show       Print one state file
  twin.py estimate [SESSION...]    Step 2.1 soft cost line (default: the current queue)
  twin.py verify [--json]          Phase verify steps + Step 4 product counts; exit 1 if anything fails
  twin.py delta SESSION [--clusters FILE] [--json]
                                   Extend annotated.txt with new turns and write delta.txt (incremental input)
  twin.py budget [--json]          Products over their size budget or duplicated -> consolidate

Capture format (see scripts/capture_format.py):
  twin.py annotate SESSION [--clusters FILE] [--force]
                                   Render annotated.txt from conversation.json + chosen cluster starts
  twin.py validate SESSION|DIR     Check conversation.json and annotated.txt against TEMPLATE.md

Try it without your own data:
  twin.py demo --into DIR          Lay out the fictional examples/demo/ data as a data root in DIR,
                                   then `AGENT_TWIN_HOME=DIR twin.py status`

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

import capture_format  # noqa: E402
import pipeline_lib  # noqa: E402
from agent_twin_lib import (  # noqa: E402
    atomic_write_json,
    atomic_write_text,
    load_config,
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
# Pipeline bookkeeping
# ---------------------------------------------------------------------------


def _print_json(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def cmd_resume_check(args) -> int:
    result = pipeline_lib.resume_check()
    if args.json:
        _print_json(result)
    else:
        print("%s%s" % (result["decision"], ("\n" + result["prompt"]) if result.get("prompt") else ""))
    return 0


def cmd_archive_state(args) -> int:
    moved = pipeline_lib.archive_all_states()
    print("\n".join("archived: " + m for m in moved) if moved else "No state files to archive.")
    return 0


def _parse_sets(pairs: List[str]) -> dict:
    out = {}
    for pair in pairs:
        key, sep, raw = pair.partition("=")
        if not sep or not key:
            raise SystemExit("--set expects KEY=VALUE, got %r" % pair)
        try:
            out[key] = json.loads(raw)
        except ValueError:
            out[key] = raw  # bare strings need no quoting
    return out


def cmd_state(args) -> int:
    path, _phases = pipeline_lib.state_path(args.scope)
    if args.show or not args.phase:
        state = pipeline_lib.load_state(path)
        _print_json(state if state is not None else {"missing": str(path)})
        return 0
    if not args.status:
        raise SystemExit("state: give PHASE and STATUS, or --show")
    try:
        state = pipeline_lib.set_phase(args.scope, args.phase, args.status,
                                       _parse_sets(args.set), args.note or "")
    except ValueError as e:
        raise SystemExit("state: %s" % e)
    print("%s: %s -> %s" % (args.scope, args.phase, state["phases"][args.phase]))
    return 0


def cmd_estimate(args) -> int:
    ids = args.sessions or [s["session_id"] for s in list_sessions() if s["queued"]]
    result = pipeline_lib.estimate(ids)
    if args.json:
        _print_json(result)
    else:
        print(result["line"])
    return 0


def cmd_verify(args) -> int:
    result = pipeline_lib.verify_products()
    if args.json:
        _print_json(result)
    else:
        for c in result["checks"]:
            print("  [%s] %-8s %-24s %s" % ("ok" if c["ok"] else "!!", c["phase"], c["product"], c["detail"]))
        print("All products verified." if result["ok"] else "Verification failed.")
    return 0 if result["ok"] else 1


def cmd_delta(args) -> int:
    clusters = json.loads(Path(args.clusters).read_text(encoding="utf-8")) if args.clusters else None
    try:
        result = pipeline_lib.prepare_delta(args.session, clusters)
    except ValueError as e:
        raise SystemExit("delta: %s" % e)
    if args.json:
        _print_json(result)
    elif result["mode"] == "none":
        print("%s: nothing new since the last analysis (%d turns)." % (args.session, result["total_turns"]))
    elif result["mode"] == "full":
        print("%s: never analyzed; analysts read %s" % (args.session, result["input_path"]))
    else:
        print("%s: %d new turn(s); analysts read %s (%d of %d bytes)" % (
            args.session, result["new_turns"], result["input_path"], result["bytes_delta"], result["bytes_full"]))
    return 0


def cmd_budget(args) -> int:
    result = pipeline_lib.budget_report(budgets=load_config().get("budgets"))
    if args.json:
        _print_json(result)
        return 0
    if not result["consolidate"]:
        print("Within budget; nothing to consolidate.")
        return 0
    for o in result["over_budget"]:
        print("  over budget: %-28s %d > %d" % (o["product"], o["value"], o["limit"]))
    for m in result["merge_candidates"]:
        print("  possible duplicate (%s, %.2f): %s ~ %s" % (m["kind"], m["similarity"], m["a"], m["b"]))
    return 0


def _session_path(ref: str) -> Path:
    p = Path(ref)
    if p.is_dir():
        return p
    p = sessions_dir() / ref
    if not p.is_dir():
        raise SystemExit("No session %r (looked in %s)" % (ref, sessions_dir()))
    return p


def cmd_annotate(args) -> int:
    d = _session_path(args.session)
    turns = read_json(d / "conversation.json", default=None)
    errors = capture_format.validate_conversation(turns)
    if errors:
        raise SystemExit("conversation.json is invalid:\n  " + "\n  ".join(errors))
    out = d / "annotated.txt"
    if out.exists() and not args.force:
        raise SystemExit("%s already exists (use --force to overwrite)" % out)
    clusters = None
    if args.clusters:
        clusters = json.loads(Path(args.clusters).read_text(encoding="utf-8"))
    try:
        text = capture_format.render_annotated(turns, clusters)
    except ValueError as e:
        raise SystemExit("clusters: %s" % e)
    atomic_write_text(out, text)
    n = len(capture_format.parse_annotated(text)[0])
    print("Wrote %s (%d turns, %d clusters)" % (out, len(turns), n))
    return 0


def cmd_validate(args) -> int:
    d = _session_path(args.session)
    turns = read_json(d / "conversation.json", default=None)
    ann = d / "annotated.txt"
    if ann.exists():
        errors = capture_format.validate_pair(turns, ann.read_text(encoding="utf-8"))
    else:
        errors = capture_format.validate_conversation(turns) + ["annotated.txt: missing"]
    if errors:
        print("\n".join(errors))
        return 1
    print("OK: %d turns, annotated.txt matches conversation.json" % len(turns))
    return 0


DEMO_DIR = Path(__file__).resolve().parent.parent / "examples" / "demo"
DEMO_SESSION = "2026-01-15_demo"


def install_demo(root: Path, force: bool = False) -> Path:
    """Copy the fictional demo session + profile into a data root at `root`."""
    personalized = root / "personalized"
    if personalized.exists() and any(personalized.iterdir()) and not force:
        raise SystemExit("%s already has data; pick an empty --into directory (or --force)" % personalized)
    sess = personalized / "saves" / "session" / DEMO_SESSION
    sess.mkdir(parents=True, exist_ok=True)
    turns = json.loads((DEMO_DIR / "session" / "conversation.json").read_text(encoding="utf-8"))
    clusters = json.loads((DEMO_DIR / "session" / "clusters.json").read_text(encoding="utf-8"))
    atomic_write_json(sess / "conversation.json", turns)
    atomic_write_text(sess / "annotated.txt", capture_format.render_annotated(turns, clusters))
    atomic_write_json(sess / "session_meta.json", {"turn_count": len(turns), "source": "demo", "redactions": 0})
    prof = personalized / "results" / "profile"
    if prof.exists():
        shutil.rmtree(prof)
    shutil.copytree(DEMO_DIR / "profile", prof)
    stamp = pipeline_lib.now_iso()
    atomic_write_json(sess / "pipeline_state.json", {
        "session_id": DEMO_SESSION, "conversation_turns_at_analysis": len(turns),
        "started_at": stamp, "updated_at": stamp,
        "phases": {p: "complete" for p in pipeline_lib.SESSION_PHASES},
        "phase1_iterations": 1, "phase1_escalated": False, "notes": "demo data"})
    atomic_write_json(prof / "pipeline_state.json", {
        "last_session_id": DEMO_SESSION, "started_at": stamp, "updated_at": stamp,
        "phases": {p: "complete" for p in pipeline_lib.GLOBAL_PHASES},
        "phase1_iteration_count": 1, "phase1_meta_critic_verdict": "accept",
        "phase1_escalated": False, "notes": "demo data"})
    return root


def cmd_demo(args) -> int:
    root = install_demo(Path(args.into).expanduser().resolve(), args.force)
    print("Demo data root ready: %s" % root)
    print("Try:  AGENT_TWIN_HOME=%s python3 %s status" % (root, Path(__file__).resolve()))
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
    p = sub.add_parser("resume-check")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_resume_check)
    p = sub.add_parser("archive-state")
    p.set_defaults(fn=cmd_archive_state)
    p = sub.add_parser("state")
    p.add_argument("scope", help='"global" or a session id')
    p.add_argument("phase", nargs="?")
    p.add_argument("status", nargs="?", choices=pipeline_lib.STATUSES)
    p.add_argument("--set", action="append", default=[], metavar="KEY=JSON")
    p.add_argument("--note", default="")
    p.add_argument("--show", action="store_true")
    p.set_defaults(fn=cmd_state)
    p = sub.add_parser("estimate")
    p.add_argument("sessions", nargs="*")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_estimate)
    p = sub.add_parser("verify")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_verify)
    p = sub.add_parser("delta")
    p.add_argument("session")
    p.add_argument("--clusters", help="cluster starts for the new turns (JSON file)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_delta)
    p = sub.add_parser("budget")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_budget)
    p = sub.add_parser("annotate")
    p.add_argument("session", help="session id or directory")
    p.add_argument("--clusters", help='JSON file: [{"label": "...", "start": 1}, ...]')
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_annotate)
    p = sub.add_parser("validate")
    p.add_argument("session", help="session id or directory")
    p.set_defaults(fn=cmd_validate)
    p = sub.add_parser("demo")
    p.add_argument("--into", required=True, help="directory to use as AGENT_TWIN_HOME")
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_demo)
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
