---
name: twin_status
description: One-screen dashboard of the user's agent-twin data — captured sessions, which ones are waiting for analysis, which profile products exist and how fresh the brief is — ending with the single recommended next command. Read-only. Use when the user asks where things stand, what to run next, or whether their profile is up to date.
---

# twin_status

A read-only dashboard. It never modifies files and never loads the persona.

## Step 1 — Find Python

Try `python3 --version`, then `python --version`, then `py --version`. Record the first that works as `<PYTHON>`. If none work, fall back to Step 3.

## Step 2 — Run the helper

```bash
<PYTHON> "${CLAUDE_PLUGIN_ROOT}/scripts/twin.py" status
```

The helper applies the same queue rules as `/run_pipeline` Step 1, so "queued" here means exactly what the pipeline would pick up. Show its output to the user in a fenced block, then add one sentence in the user's language that restates the `Next:` line and why. Do not add anything else.

## Step 3 — Fallback without Python

Resolve the data root as described in `CLAUDE.md` (`DATA_ROOT="$(bash -c 'echo $HOME')/.claude/agent-twin/personalized"`). Glob `saves/session/*/conversation.json` for the session count and `results/profile/` for which of `behavior_brief.md`, `system_of_values.md`, `cognitive_patterns.md`, `knowledge_graph/`, `behavioral_model/` exist. Report those two facts and the brief's last-modified date. Suggest `/counselor` if there are no sessions, `/run_pipeline` if there is no brief, otherwise `/load_persona`.

## Out of scope

- Running anything the dashboard recommends. The user decides.
- Printing profile contents — that is `/show_persona`.
