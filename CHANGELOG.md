# Changelog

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
