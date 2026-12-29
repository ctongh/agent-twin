# Changelog

## 0.3.0

Lowers the barrier to entry and the token cost, and moves the remaining deterministic pipeline logic out of prompts.

### Added
- **No-install browser demo** (`demo/index.html`): sample profile from a fictional conversation, a blind with/without-brief comparison, and "try your own" that parses a pasted conversation (claude.ai export, Claude Code JSONL or plain text), redacts secrets with the same rules as the plugin and builds a one-pass prompt (`prompts/quick_twin.md`) for any AI chat. No network requests.
- **Incremental analysis**: `twin.py delta` extends `annotated.txt` with new turns (existing clusters and turn ids untouched) and writes `delta.txt`, so analysts read only what is new. The four analysts know how to merge it into their existing reports. `twin.py estimate` and the session-start reminder count only new turns.
- **Consolidation instead of append**: `twin.py budget` flags over-budget products and near-duplicate behavior patterns / graph nodes; the new `profile-consolidator` agent rewrites them into one current version, recording what changed. Budgets are configurable (`config.json` → `budgets`).
- **SessionStart hook** (`scripts/session_start.py`): opt-in auto-load of the brief (`autoload_brief`) and a one-line reminder with the token estimate when sessions are waiting (`nudge`). It never starts the pipeline. Excluded projects get neither.
- **Pipeline bookkeeping in code** (`scripts/pipeline_lib.py`, `scripts/capture_format.py`), exposed as `twin.py resume-check`, `archive-state`, `state`, `estimate`, `verify`, `annotate`, `validate`. `/run_pipeline` calls them instead of hand-editing JSON, with the manual steps kept as a fallback.
- **Evaluation harness** (`scripts/twin_eval.py`): blind A/B run with and without the brief, optional LLM judge, sign-test scoring. Sample scenarios in `examples/demo/eval/`.
- **Sample data** (`examples/demo/`, fictional) and `twin.py demo --into DIR`.
- **CI** (`.github/workflows/tests.yml`): unittest on Linux, macOS and Windows, Python 3.8–3.13, plus a check that `demo/data.js` is current. Tests grew from 29 to 69, including an end-to-end run through the CLI.

### Changed
- `/load_persona` and the README no longer describe auto-load and incremental runs as out of scope.
- `annotated.txt` AI summaries are cut at 120 characters including the ellipsis.


## 0.2.0

### Fixed
- **Transcript capture no longer fragments replies.** Claude Code writes tool results as `role: user` events; the old parser treated each one as a new human turn, so any reply that used a tool was split into several turns with an empty `user`. Analysts read those as real turns. Sidechain (subagent) traffic, harness meta messages and `<system-reminder>` / command-output wrappers are now skipped too.
- `/save_session` ran `scripts/autosave_session.py` by a relative path, which only resolved when the shell happened to sit in the plugin folder. It now uses `${CLAUDE_PLUGIN_ROOT}`.
- `/run_pipeline`'s queue checked a per-session `phases.final` key that the per-session state file never has, so every session was re-queued on every run. It now checks `phases.analysts`.
- `/run_pipeline` generated `annotated.txt` with `[Cluster 01]` headers that don't match `TEMPLATE.md`; it now follows the template the analysts cite turns by.
- `TEMPLATE.md` referenced a non-existent `agents/orchestrator.md`.

### Changed
- The Stop hook uses the `transcript_path` Claude Code hands it instead of scanning every project folder, and skips work when the transcript hasn't changed since the last capture (the hook fires after every reply).
- Truncation (save_session Step 4) is implemented in the script instead of being left to the model.
- Agents use the `sonnet` model alias instead of a pinned model id, so they follow model updates.
- Shared Python helpers moved to `scripts/agent_twin_lib.py`; `AGENT_TWIN_HOME` overrides the data root.

### Added
- **Secret redaction** before any capture is written (API keys, tokens, JWTs, private keys, `password=…`).
- **Autosave opt-outs**: `.agent-twin-ignore` marker, `exclude_paths` / `autosave` in `config.json`, `AGENT_TWIN_AUTOSAVE=0`.
- **`/persona_history`** — `/run_pipeline` now snapshots the profile before each rebuild; list snapshots and diff any two versions (brief line by line, plus added/removed/changed behaviour patterns and graph nodes).
- **`/twin_status`** — one-screen dashboard of sessions, analysis queue, profile freshness and the next command to run.
- `scripts/twin.py` helper CLI (`status`, `queue`, `snapshot`, `history`, `diff`) and a stdlib `unittest` suite under `tests/` (transcript parsing, redaction, truncation, autosave, CLI, plugin-structure consistency).
