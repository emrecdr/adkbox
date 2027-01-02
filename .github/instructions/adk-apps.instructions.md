---
name: Standalone Google ADK Apps
description: Bounded-context isolation, factory patterns, and naming rules for standalone ADK apps under adk_apps/.
applyTo: "adk_apps/**"
---

# Standalone Google ADK Apps Rules (`adk_apps/`)

[docs/build-an-app.md](../../docs/build-an-app.md) is the full guide for every app. The rules below are for the apps in this repository.

- **Zero bridge/sandbox coupling:** Never import `agent_bridge`, `src`, or `pydantic_monty` inside `adk_apps/`. This invariant is enforced by `test_adk_apps_bounded_context_has_zero_bridge_src_or_monty_imports` in [tests/test_sandbox_bridge.py](../../tests/test_sandbox_bridge.py).
- **Package & naming conventions:**
  - Folder name `<app_name>` must be a valid non-keyword Python identifier matching `^[a-zA-Z][a-zA-Z0-9_]*$` (underscores only, no hyphens, not `user`).
  - `App(name="<app_name>", ...)` must match its parent directory name exactly.
- **Relative intra-app imports:** Always use relative imports (`from . import tools`) inside `adk_apps/<app_name>/` so both standalone `uv run adk web adk_apps` (`AgentLoader`) and `agent_bridge.adk_adapter.load_app` resolve submodules identically.
- **Testable factory pattern:**
  - `__init__.py` exports `from . import agent` and `__all__ = ["agent"]`.
  - `agent.py` defines `build_root_agent(model: str | BaseLlm | None = None) -> Agent` and `build_app(model: str | BaseLlm | None = None) -> App`, plus module-level `root_agent = build_root_agent()` and `app = App(name="<app_name>", root_agent=root_agent)`.
  - The default model goes through `resolve_model(MODEL_NAME)` so Gemini models get bounded HTTP retries; a plain model string gets none. Copy it from the `adkbox-app-and-bridge-dev` skill template.
  - `ADK_MODEL` in `adk_apps/<app_name>/.env` applies only to that app and wins over the shared value. Never load it into `os.environ`. ADK itself does so under `adk web` and `adk api_server`, so keep `ADK_MODEL` in the shared `.env` too; each app then gets its own or the shared value. Other values in that file still reach all apps.
- **Host tool privilege awareness:** Tools attached to an ADK `Agent` run on the host process outside `pydantic-monty`. Keep tools narrow, deterministic, and free of ambient secret leaks. Use only tools that read: the user approves a whole run, not each action.
- **Keep the agent index in sync:** When adding or renaming an app, update [AGENTS.md](../../AGENTS.md) with `await <app_name>.ask(prompt: str, session_id: str | None = None) -> str`.
