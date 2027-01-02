---
name: adkbox-app-and-bridge-dev
description: "Develop and extend ADK Box: scaffold new standalone Google ADK apps under adk_apps/, add read-only mounts, or evolve agent_bridge/ and src/ following flat Hexagonal, Clean Architecture, and Tactical DDD rules. Activate when creating new ADK apps, modifying bridge/sandbox code, adding tests, or updating docs/project-records/ARCHITECTURE.md."
---

# ADK Box App & Bridge Development

Use this skill when adding standalone Google ADK apps or evolving `agent_bridge/`, `src/`, or `tests/`.

## Workflow A — Scaffold a New Standalone ADK App

Read [docs/build-an-app.md](../../../docs/build-an-app.md) first. It holds the rules for every app, and the short template for an app in the user's own folder. The steps below are only for an app in `adk_apps/` of this repository.

1. **Validate `<app_name>`:** Must match `^[a-zA-Z][a-zA-Z0-9_]*$`, must not be a Python keyword, and must not be `user`.
2. **Create `adk_apps/<app_name>/__init__.py`:**

   ```python
   from . import agent

   __all__ = ["agent"]
   ```

3. **Create `adk_apps/<app_name>/agent.py`:** Zero imports from `agent_bridge`, `src`, or `pydantic_monty`. Use relative imports (`from . import tools`) for any helper modules inside the app.

   ```python
   from __future__ import annotations

   import os
   from pathlib import Path

   from dotenv import dotenv_values, load_dotenv
   from google.adk.agents import Agent
   from google.adk.apps import App
   from google.adk.models import BaseLlm, Gemini
   from google.adk.models.registry import LLMRegistry
   from google.genai import types

   _APP_DIR = Path(__file__).resolve().parent
   _APP_ENV = dotenv_values(_APP_DIR / ".env")
   # An empty key in the shell must not hide the key in `.env`.
   for _key in ("GOOGLE_API_KEY", "GEMINI_API_KEY"):
       if not os.getenv(_key):
           os.environ.pop(_key, None)
   # ADK_MODEL from this app's own .env must not reach other apps through the shared environment.
   for _key, _value in _APP_ENV.items():
       if _key != "ADK_MODEL" and _value is not None:
           os.environ.setdefault(_key, _value)
   load_dotenv(_APP_DIR.parents[1] / ".env")

   MODEL_NAME = _APP_ENV.get("ADK_MODEL") or os.getenv("ADK_MODEL") or "gemini-3.8-flash"
   # Waits about half a minute in total: enough for a short overload, not for every quota per minute.
   _RETRY_OPTIONS = types.HttpRetryOptions(attempts=6, initial_delay=1.0, max_delay=16.0)


   def resolve_model(name: str) -> str | BaseLlm:
       """Give Gemini model names bounded HTTP retries; pass any other name to ADK unchanged."""
       try:
           llm_class = LLMRegistry.resolve(name)
       except ValueError:
           return name
       if llm_class is Gemini:
           # ADK drops a `gemini:` prefix from the name.
           return Gemini(model=LLMRegistry.new_llm(name).model, retry_options=_RETRY_OPTIONS)
       return name


   def build_root_agent(model: str | BaseLlm | None = None) -> Agent:
       """Build the <app_name> agent using the configured model or an injected `BaseLlm`."""
       return Agent(
           name="<app_name>_agent",
           model=resolve_model(MODEL_NAME) if model is None else model,
           description="<concise one-line description>",
           instruction="<focused system instruction>",
       )


   def build_app(model: str | BaseLlm | None = None) -> App:
       """Build the standalone <app_name> ADK `App`."""
       return App(
           name="<app_name>",
           root_agent=build_root_agent(model=model),
       )


   root_agent = build_root_agent()

   app = App(
       name="<app_name>",
       root_agent=root_agent,
   )
   ```

   > **Note:** Keep `resolve_model`: a plain model string gets zero HTTP retries on `429`/`503` errors. Check current Gemini model availability before changing the default (see [docs/project-records/decisions/2026-12-22-default-model.md](../../../docs/project-records/decisions/2026-12-22-default-model.md)).

4. **Update [AGENTS.md](../../../AGENTS.md):** Add `await <app_name>.ask(prompt: str, session_id: str | None = None) -> str` to the virtual module list (`GEMINI.md` inherits it automatically via `@./AGENTS.md`).
5. **Verify dual discovery:**
   - Standalone ADK: `.venv/bin/python -c 'from google.adk.cli.utils.agent_loader import AgentLoader; print(AgentLoader("adk_apps").list_agents())'`
   - All apps and their problems, without a model call: `.venv/bin/python -m agent_bridge.run_adk_sandbox --check`
   - Sandbox bridge: `--apps <app_name>` exposes `from adk import <app_name>` with a generated `.pyi` stub. An app in `adk_apps/` needs no entry in `ADKBOX_ALLOWED_APPS`, unless the user set that list.
6. **Add offline test coverage:** Use `DeterministicFakeLlm(BaseLlm)` in [tests/test_sandbox_bridge.py](../../../tests/test_sandbox_bridge.py) (overriding `@property def capabilities(self) -> LlmCapabilities`).

## Workflow B — Evolve `agent_bridge/` or `src/`

Respect these import boundaries (AST tests verify the forbidden imports):

| Module | Allowed Imports |
| :--- | :--- |
| `agent_bridge/domain.py` | stdlib only (no `os`, `dotenv`, `google`, `pydantic_monty`) |
| `agent_bridge/ports.py` | stdlib + `agent_bridge.domain` |
| `agent_bridge/application.py` | stdlib + `agent_bridge.domain`, `agent_bridge.ports` |
| `agent_bridge/adk_adapter.py` | stdlib + `google-adk`, `google-genai`, `agent_bridge.domain` (no `os`, `dotenv`, `pydantic_monty`, `stdio`) |
| `agent_bridge/monty_adapter.py` | stdlib + `pydantic-monty`, `agent_bridge.domain`, `agent_bridge.ports` (no `os`, `dotenv`, `google`) |
| `agent_bridge/process_adapter.py` | stdlib + `agent_bridge.domain` (no `os`, `dotenv`, `google`, `pydantic_monty`) |
| `agent_bridge/app_worker.py` | stdlib + `agent_bridge.adk_adapter`, `agent_bridge.domain` (no `dotenv`, `pydantic_monty`). The process of one app |
| `agent_bridge/run_adk_sandbox.py` | `python-dotenv` + `os` + `sys` + the bridge modules, except `adk_adapter.py` and `app_worker.py`: this process holds all keys, so it loads no app |
| `src/{domain,ports,service,adapters}.py` | Strictly inward: `domain` <- `ports` <- `service` / `adapters` |

**Adding a read-only mount:** A user adds folders of other projects with `ADKBOX_EXTRA_MOUNTS` in `.env`; this needs no code. For a folder of this repository, append a disjoint `(relative_host_dir, "/virtual_posix_path")` tuple to `DEFAULT_READ_ONLY_MOUNTS` in `agent_bridge/run_adk_sandbox.py`. Never mount `.`. `validate_disjoint_mounts` refuses any directory with a secret file at any depth, such as `.env`, `*.pem` or `credentials.json` (templates such as `.env.example` and the public `cacert.pem` are allowed).

## Workflow C — Quality Gates, Smoke Checks & Doc Consistency

1. Run all four gates:

   ```bash
   uv run ruff check .
   uv run ruff format --check .
   uv run pyrefly check
   uv run pytest -W error -v
   ```

2. Verify CLI subprocess smoke checks:
   - Empty stdin → exit `2`
   - Read `/src/service.py` → exit `0`
   - `await reviewer.ask(123)` with `--apps reviewer` → exit `2` (`[TypeCheck Error]`)
   - Any text with `--apps no_such_app -` → exit `2` (`[App Not Allowed]`)
   - `Path("/src/../.env").read_text()` → exit `1` (`[Sandbox Runtime Error]`)
   - `--check` in place of a script → exit `0`, with one `[App OK]` line per allowed app
3. If the architecture, security model, or sandbox limits changed, update [docs/project-records/ARCHITECTURE.md](../../../docs/project-records/ARCHITECTURE.md). If an error header, limit, or setting changed, update `AGENTS.md`, `README.md`, `CLAUDE.md`, and the `adkbox-sandbox-orchestration` skill together.
4. Run the project records check from [AGENTS.md](../../../AGENTS.md).
