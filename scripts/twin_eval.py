#!/usr/bin/env python3
"""Blind A/B evaluation: does behavior_brief.md make answers better for this person?

Standard library only. The model under test and the judge are *commands* you
pass in (prompt on stdin, answer on stdout), so the harness has no SDK or API
key dependency and the tests can use a fake responder.

  twin_eval.py run   --scenarios FILE --brief FILE --responder "CMD" --out DIR [--seed N]
      Ask every scenario twice (with and without the brief), shuffle the pair
      into A/B, and write DIR/blind.md, DIR/judgments.json (blank) and
      DIR/key.json (which side had the brief - do not open it before judging).

  twin_eval.py judge --out DIR --judge "CMD" [--brief FILE]
      Optional: fill DIR/judgments.json with an LLM judge instead of by hand.
      The judge sees the brief as the rubric, so this measures "fits the
      described person", which is weaker evidence than the person judging.

  twin_eval.py score --out DIR [--json]
      Unblind: wins / losses / ties for the brief and a two-sided sign test.

Example with Claude Code installed:
  python3 scripts/twin_eval.py run --scenarios examples/demo/eval/scenarios.json \\
      --brief ~/.claude/agent-twin/personalized/results/profile/behavior_brief.md \\
      --responder "claude -p" --out /tmp/twin-eval
  # open /tmp/twin-eval/blind.md, write A / B / tie into judgments.json, then
  python3 scripts/twin_eval.py score --out /tmp/twin-eval
"""
from __future__ import annotations

import argparse
import json
import random
import shlex
import subprocess
import sys
from math import comb
from pathlib import Path
from typing import Dict, List, Optional

BRIEF_FRAME = ("The text between the markers describes how the user likes to work. "
               "Use it silently to shape your answer; do not mention it.\n"
               "<<<BRIEF\n%s\nBRIEF>>>\n\n%s")
JUDGE_PROMPT = """You are judging two assistant answers for one specific person.
How that person likes to work:
<<<BRIEF
{brief}
BRIEF>>>

Their request:
{prompt}

Answer A:
{a}

Answer B:
{b}

Which answer would this person find more useful? Reply with exactly one word: A, B or tie."""


def ask(command: str, prompt: str, timeout: int = 300) -> str:
    proc = subprocess.run(shlex.split(command), input=prompt, capture_output=True,
                          text=True, encoding="utf-8", timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError("%r exited %d: %s" % (command, proc.returncode, proc.stderr.strip()[:300]))
    return proc.stdout.strip()


def load_scenarios(path: Path) -> List[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not all(isinstance(s, dict) and s.get("id") and s.get("prompt")
                                             for s in data):
        raise SystemExit("%s: expected a JSON list of {id, prompt}" % path)
    ids = [s["id"] for s in data]
    if len(set(ids)) != len(ids):
        raise SystemExit("%s: scenario ids must be unique" % path)
    return data


def run(scenarios: List[dict], brief: str, responder: str, out: Path, seed: Optional[int] = None) -> dict:
    rng = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)
    key: Dict[str, str] = {}
    rows = []
    blind = ["# Blind comparison", "",
             "For each request, decide which answer you would rather get. Write A, B or tie",
             "into judgments.json. Do not open key.json until you are done.", ""]
    for s in scenarios:
        plain = ask(responder, s["prompt"])
        briefed = ask(responder, BRIEF_FRAME % (brief.strip(), s["prompt"]))
        brief_side = rng.choice("AB")
        a, b = (briefed, plain) if brief_side == "A" else (plain, briefed)
        key[s["id"]] = brief_side
        rows.append({"id": s["id"], "prompt": s["prompt"], "A": a, "B": b})
        blind += ["## %s" % s["id"], "", "**Request:** %s" % s["prompt"], "",
                  "**Answer A**", "", a, "", "**Answer B**", "", b, ""]
    (out / "pairs.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "blind.md").write_text("\n".join(blind), encoding="utf-8")
    (out / "key.json").write_text(json.dumps(key, indent=2), encoding="utf-8")
    (out / "judgments.json").write_text(json.dumps({k: "" for k in key}, indent=2), encoding="utf-8")
    return key


def parse_verdict(text: str) -> str:
    word = (text.strip().split() or [""])[0].strip(".:*\"'").lower()
    return {"a": "A", "b": "B", "tie": "tie"}.get(word, "")


def judge(out: Path, judge_cmd: str, brief: str) -> Dict[str, str]:
    pairs = json.loads((out / "pairs.json").read_text(encoding="utf-8"))
    verdicts = {}
    for p in pairs:
        verdicts[p["id"]] = parse_verdict(ask(judge_cmd, JUDGE_PROMPT.format(
            brief=brief.strip(), prompt=p["prompt"], a=p["A"], b=p["B"])))
    (out / "judgments.json").write_text(json.dumps(verdicts, indent=2), encoding="utf-8")
    return verdicts


def sign_test(wins: int, losses: int) -> float:
    """Two-sided exact binomial p-value with ties dropped."""
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    p = sum(comb(n, i) for i in range(0, k + 1)) / 2 ** n
    return min(1.0, 2 * p)


def score(out: Path) -> dict:
    key = json.loads((out / "key.json").read_text(encoding="utf-8"))
    judgments = json.loads((out / "judgments.json").read_text(encoding="utf-8"))
    wins = losses = ties = 0
    missing = []
    for sid, brief_side in key.items():
        v = parse_verdict(str(judgments.get(sid, "")))
        if not v:
            missing.append(sid)
        elif v == "tie":
            ties += 1
        elif v == brief_side:
            wins += 1
        else:
            losses += 1
    judged = wins + losses + ties
    return {"judged": judged, "missing": missing, "brief_wins": wins, "brief_losses": losses,
            "ties": ties, "brief_win_rate": round(wins / (wins + losses), 3) if wins + losses else None,
            "sign_test_p": round(sign_test(wins, losses), 4)}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="twin_eval.py", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--scenarios", required=True, type=Path)
    r.add_argument("--brief", required=True, type=Path)
    r.add_argument("--responder", required=True, help='command that reads a prompt on stdin, e.g. "claude -p"')
    r.add_argument("--out", required=True, type=Path)
    r.add_argument("--seed", type=int)
    j = sub.add_parser("judge")
    j.add_argument("--out", required=True, type=Path)
    j.add_argument("--judge", required=True)
    j.add_argument("--brief", type=Path, help="defaults to the brief recorded by run")
    s = sub.add_parser("score")
    s.add_argument("--out", required=True, type=Path)
    s.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.cmd == "run":
        brief = args.brief.read_text(encoding="utf-8")
        key = run(load_scenarios(args.scenarios), brief, args.responder, args.out, args.seed)
        (args.out / "brief.md").write_text(brief, encoding="utf-8")
        print("Wrote %d blind pairs to %s. Judge blind.md, then run `score`." % (len(key), args.out))
    elif args.cmd == "judge":
        brief_path = args.brief or args.out / "brief.md"
        verdicts = judge(args.out, args.judge, brief_path.read_text(encoding="utf-8"))
        print("Judged %d pairs (%d unparseable)." % (len(verdicts), sum(1 for v in verdicts.values() if not v)))
    else:
        res = score(args.out)
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            print("Brief won %d, lost %d, tied %d of %d judged (win rate %s, sign test p=%s)%s" % (
                res["brief_wins"], res["brief_losses"], res["ties"], res["judged"],
                res["brief_win_rate"], res["sign_test_p"],
                ("; not judged yet: " + ", ".join(res["missing"])) if res["missing"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
