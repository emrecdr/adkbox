---
name: adkbox-new-app
description: "Build a new Google ADK app for ADK Box, in the user's own folder or in adk_apps/, and check it without a model call. Use it when the user wants to create, build or add an ADK app or agent."
argument-hint: "<app_name>: <role, instructions, and optional host tools>"
disable-model-invocation: true
---

# Build a New ADK App

Follow [docs/build-an-app.md](../../../docs/build-an-app.md). It is the only full guide: the files, the template, the rules and the check. Do not build an app from memory.

1. Read the whole guide.
2. Ask when the name, the role or the folder of the app is not clear. This repository is public: a company app belongs in the user's own folder, never in `adk_apps/`.
3. Work through "Checklist for coding agents" at the end of the guide.
4. Only for an app in `adk_apps/`: also follow section 8 of the guide, then run all four quality gates (`uv run ruff check .`, `uv run ruff format --check .`, `uv run pyrefly check`, `uv run pytest -W error -v`).
