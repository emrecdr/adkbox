---
title: "The command names the apps, the runner checks them, and each app runs in its own process"
status: accepted
date: 2027-01-02
applies_to:
  - "agent_bridge/run_adk_sandbox.py"
  - "agent_bridge/process_adapter.py"
  - "agent_bridge/app_worker.py"
  - "agent_bridge/application.py"
  - "agent_bridge/adk_adapter.py"
  - ".env.example"
rejected:
  - "MCP server as the entry point - a background process, and its tools also need an access check of their own"
  - "A router model inside ADK Box that chooses the app - a model call more, and a text in the question can change its choice"
  - "Call by name in a script, such as adk.ask(name) - the command already shows the names, and each app keeps its type check"
  - "All found apps may run - a new folder would be enough to run new code with a key"
  - "A list of secret variables to hide - one forgotten name gives a key to every app"
  - "All apps in the process of the runner - each app can then read the keys of all apps"
  - "One process per call - a follow-up question in the same session would lose its history"
  - "Log with questions and answers - the file would collect company code and personal data"
  - "A generated sandbox script for a simple question - one broken app stopped all apps, and long answers were cut off"
  - "The allowed list from the terminal - a coding agent controls the terminal, and the user does not see its variables"
revisit_when: "The user needs an app that changes something, an app needs its own Python packages, or agents on another machine must use the apps"
supersedes: []
superseded_by:
---

## Context

The user wants one entry point for all their ADK apps, mostly from GitHub Copilot in VS Code on Windows. The user asked which side must be responsible for the choice of an app. Before this change, each run loaded every app in one process. That process held all keys.

Guidance of OWASP for agents and of the MCP specification agree: a model may propose a tool, but fixed code must check each use. Microsoft says that instructions for a model are no security boundary.

## Decision

- Copilot proposes the apps in the command: `--apps stock,tax`. The user sees the names before approving.
- The runner checks each name against `ADKBOX_ALLOWED_APPS` in `.env`. One wrong name or one wrong entry stops the run before any app starts. Without the setting, only the demo apps may run.
- Each named app runs in its own process, with a few system variables and the variables that the user names for it.
- `adkbox.log` gets one line per call: time, app, duration and status.
- A simple question goes directly to the named apps, without a script. The question stays data.
- The list counts only in `.env`. When the terminal holds another value, the run stops.
- An allowed app only reads. This is a rule in `docs/build-an-app.md`, not a check.

## Alternatives

The generated script for a question was tried: a code review showed the two problems above. The others were considered only.

Two options were rejected in `2026-12-22-keep-the-runner-small`, and the facts are now different:

- `--apps` was rejected as a way to list the apps. Here it limits a run, and shows the apps to the user.
- Log files were rejected because they can hold secrets. This log has no field for text.

Measured on macOS: an app process starts in about one second, and most of this time is the import of ADK. Apps start at the same time. A run without an app is faster than before, because the runner no longer imports ADK.

## Consequences

A wrong choice of Copilot can only reach an app that the user allowed. A broken app no longer stops the others.

The worst consequence: a user can trust this too much. A process is no sandbox. The code of an app can still read all files of the user, also the `.env` with all keys. An agent that can edit `.env` can also change the list. The strongest argument against this decision: each own app now needs one more line in `.env`, and the runner has two more modules.

We notice a mistake when users allow every app without reading the list, or when `[App Not Allowed]` is a common reason for a failed run.
