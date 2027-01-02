---
name: adkbox-verify
description: "Run the complete ADK Box verification suite: Ruff, Pyrefly, Pytest -W error, CLI sandbox smoke checks, the check of all apps, ADK AgentLoader, outer sandbox JSON settings, and the project records check."
argument-hint: "[optional scope or focus]"
disable-model-invocation: true
---

# Verify ADK Box

Run ADK Box's full verification suite (do not modify source files unless the user explicitly asks to fix a failure):

1. `uv run ruff check .`
2. `uv run ruff format --check .`
3. `uv run pyrefly check`
4. `uv run pytest -W error -v`
5. Subprocess CLI smoke checks via `.venv/bin/python -m agent_bridge.run_adk_sandbox` (Windows: `.venv\Scripts\python.exe -m agent_bridge.run_adk_sandbox`):
   - Empty stdin → exit `2`
   - Read `/src/service.py` → exit `0`
   - `from adk import reviewer\nawait reviewer.ask(123)` with `--apps reviewer` → exit `2` with `[TypeCheck Error]`
   - Any text with `--apps no_such_app -` → exit `2` with `[App Not Allowed]`
   - `from pathlib import Path\nPath("/src/../.env").read_text()` → exit `1` with `[Sandbox Runtime Error]`
   - `--check` in place of a script → exit `0` with one `[App OK]` line per allowed app
6. Standalone ADK loader check: `AgentLoader("adk_apps").list_agents()`.
7. Settings check against [docs/outer-sandbox.md](../../../docs/outer-sandbox.md): confirm every ```` ```json ```` block parses cleanly with `json.loads`.
8. Project records check: `python3 docs/project-records/tools/records.py check` (Windows: `python`).

Report a concise pass/fail summary table with exact exit codes, test counts, and any failing diagnostic output.
