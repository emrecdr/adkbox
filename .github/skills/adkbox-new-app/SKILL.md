---
name: adkbox-new-app
description: "Scaffold a new standalone Google ADK application under adk_apps/, register it in AGENTS.md, and verify discovery and offline tests."
argument-hint: "<app_name>: <role, instructions, and optional host tools>"
disable-model-invocation: true
---

# Scaffold a New ADK App

This repository is public. When the app is only for the user or their company, create it in their own folder instead (README, "Keep Your Own Apps Outside This Repository"), and skip steps 3 and 4.

Scaffold a new standalone Google ADK application in `adk_apps/` following the `adkbox-app-and-bridge-dev` skill and `.github/instructions/adk-apps.instructions.md`.

Checklist:

1. Validate the requested app name against `AppName` rules (`^[a-zA-Z][a-zA-Z0-9_]*$`, non-keyword, not `user`). Ask for clarification before editing if the name or role is ambiguous.
2. Create `adk_apps/<app_name>/__init__.py` (`from . import agent`, `__all__ = ["agent"]`) and `adk_apps/<app_name>/agent.py` exposing `build_root_agent(model: str | BaseLlm | None = None) -> Agent`, `build_app(model: str | BaseLlm | None = None) -> App`, `root_agent`, and `app = App(name="<app_name>", root_agent=root_agent)`.
   - Zero imports from `agent_bridge`, `src`, or `pydantic_monty`.
   - Use relative imports for any intra-app helper modules.
   - Resolve the default model with `resolve_model(MODEL_NAME)` from the skill template, so Gemini models get bounded retries.
3. Register `await <app_name>.ask(prompt: str, session_id: str | None = None) -> str` in [AGENTS.md](../../../AGENTS.md).
4. Add offline discovery and `DeterministicFakeLlm` test coverage in [tests/test_sandbox_bridge.py](../../../tests/test_sandbox_bridge.py).
5. Verify standalone ADK discovery via `AgentLoader("adk_apps").list_agents()`, and run all four quality gates (`uv run ruff check .`, `uv run ruff format --check .`, `uv run pyrefly check`, `uv run pytest -W error -v`).
