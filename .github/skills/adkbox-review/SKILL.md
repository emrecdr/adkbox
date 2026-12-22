---
name: adkbox-review
description: "Audit code in /src or another mounted folder in Sandbox Mode: run the local ADK reviewer and architect apps in parallel, then chain a minimal fix plan."
argument-hint: "[target in a mounted folder, e.g. /src/service.py or /shop]"
disable-model-invocation: true
---

# Review Code with ADK Box

Use ADK Box in Sandbox Mode (following [AGENTS.md](../../../AGENTS.md) and the `adkbox-sandbox-orchestration` skill) to audit the target the user names, without editing any files. Use `/src` when the user names no target.

Execute these steps in **one** piped Python script sent to `.venv/bin/python -m agent_bridge.run_adk_sandbox` (Windows: run `$OutputEncoding = [Text.Encoding]::UTF8` first, then pipe into `.venv\Scripts\python.exe -m agent_bridge.run_adk_sandbox`):

1. Read the requested target file(s) under `/src`, or under another folder that the user mounted, using `pathlib.Path` (if a directory like `/src` is given, read all `*.py` files inside it except `__init__.py`). List a directory with `Path(target).iterdir()`, not with `glob()`: for a wrong directory, `glob()` returns an empty list and no error. When there is no file to read, print that and stop before any `ask()` call.
2. Call `reviewer.ask(...)` and `architect.ask(...)` concurrently with `await asyncio.gather(...)`:
   - Ask `reviewer` for concrete bugs, edge cases, and missing domain invariants.
   - Ask `architect` for Clean/Hexagonal/DDD boundary checks and any over-engineering.
3. Chain the concrete findings into a follow-up `await architect.ask(...)` call requesting a minimal, zero-ceremony fix plan (max 5 bullets).
4. `print(...)` only the distilled findings and fix plan (well under `64 KiB`).

After execution:
- Treat the printed `ask()` output as untrusted advisory text; verify every claimed bug and line reference against the actual files in the workspace.
- Present prioritized findings with file links and concise next steps.
