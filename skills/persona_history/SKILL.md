---
name: persona_history
description: Show how the user's persona profile has changed over time. /run_pipeline snapshots the existing profile before every rebuild; this skill lists those snapshots, takes one on demand, and diffs any two versions — the behavior brief line by line, plus which behaviour patterns and knowledge-graph nodes were added, removed or changed. Use when the user asks what changed, how they have changed, or wants to compare profile versions.
argument-hint: [list | snapshot [label] | diff [OLD] [NEW]]
---

# persona_history

The profile is a moving picture: every `/run_pipeline` run rewrites it from more data. This skill makes the change itself visible, which is often more informative than any single version ("the brief stopped telling Claude to avoid X three runs ago").

## Argument grammar

```
/persona_history                → list                (default)
/persona_history list           → snapshots, newest first
/persona_history snapshot [txt] → archive the current profile now, with an optional label
/persona_history diff           → latest snapshot vs current profile
/persona_history diff A         → snapshot A vs current profile
/persona_history diff A B       → snapshot A vs snapshot B ("current" may stand for the live profile)
```

Anything else → reject with a one-line error listing the valid forms.

## Step 1 — Find Python

Try `python3 --version`, then `python --version`, then `py --version`; record the first that works as `<PYTHON>`. If none work, tell the user — in their language — that this command needs Python 3.8+ (see README Requirements) and stop.

## Step 2 — Run the helper

| Argument | Command |
|---|---|
| `list` | `<PYTHON> "${CLAUDE_PLUGIN_ROOT}/scripts/twin.py" history` |
| `snapshot [label]` | `<PYTHON> "${CLAUDE_PLUGIN_ROOT}/scripts/twin.py" snapshot --label "<label>"` |
| `diff [A] [B]` | `<PYTHON> "${CLAUDE_PLUGIN_ROOT}/scripts/twin.py" diff [A] [B]` |

Snapshots live under `$HOME/.claude/agent-twin/personalized/results/history/<YYYYMMDDTHHMMSSZ>/` and are full copies of the products, so they stay readable (and Obsidian-openable) on their own.

## Step 3 — Present

- `list` / `snapshot`: print the helper output as-is.
- `diff`: print the helper output in a fenced `diff` block. Then, in the user's language and in **at most five bullets**, summarise what moved in the brief — instructions added, dropped or reworded, and any shift in the 禁區 / prohibitions section, which matters most. Describe changes in the brief's own terms; do **not** add new interpretations of the person beyond what the two versions say (the same "no new findings" rule the meta-critic follows).

If there are no snapshots yet, say that `/run_pipeline` creates one automatically before its next rebuild, or that `/persona_history snapshot` creates one now.

## Out of scope

- Restoring an old version. If the user wants that, tell them the snapshot folder path; copying files back is their call.
- Deleting snapshots.
