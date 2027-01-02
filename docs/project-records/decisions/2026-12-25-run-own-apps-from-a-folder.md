---
title: "The user keeps their own apps in a folder outside this repository"
status: accepted
date: 2026-12-25
applies_to:
  - "agent_bridge/run_adk_sandbox.py"
  - "agent_bridge/adk_adapter.py"
  - ".env.example"
  - "pyproject.toml"
rejected:
  - "Only the folder adk_apps/ in this repository - it is public, so one wrong git add publishes a company app"
  - "Command option such as --apps-dir - the coding agent would choose which code runs on the host"
  - "Several folders in one setting - nobody needs a second one yet"
  - "Use the demo app when an own app with the same name is broken - code meant for Azure would go to Google"
  - "Copilot models through LiteLLM github_copilot - no clear statement of GitHub allows this route"
  - "The openai package for everybody - the demo apps do not need it"
revisit_when: "Two own apps need packages that do not fit in one environment, or the user needs apps from two folders"
supersedes: []
superseded_by:
---

## Context

The product is the runner, and `reviewer` and `architect` are only demo apps. The main use is GitHub Copilot in VS Code on Windows, with projects in Azure DevOps. The runner loaded apps only from `adk_apps/` in this public repository. The discovery code could already read another folder; only a setting was missing.

An app with the Azure OpenAI model of Google ADK also ran without a change of the runner. But the runner hid only Google keys in error texts, and printed an Azure key that a test server had repeated.

## Decision

`ADKBOX_APPS_DIR` in `.env` names one folder with own apps. They load beside the apps in `adk_apps/`. An own app replaces the app with the same name, also when it is broken. The runner hides the value of each environment variable whose name ends in `_API_KEY`. The package for Azure OpenAI is optional: `uv sync --extra openai`.

## Alternatives

All were considered only. Azure OpenAI was tried with a local test server, not with a real Azure resource.

## Consequences

Company apps can stay in a private repository, and their code can go to Azure instead of Google. The worst consequence: the code of an own app runs with the rights of the user, outside the sandbox. An agent that can edit files could change `.env`: `AGENTS.md` forbids it, but no check enforces it. All apps share the packages of one environment. A key in a variable with another name, such as `AZURE_CLIENT_SECRET`, is not hidden.

## Updates

- 2026-12-25: a folder without an app now stops the run. Before, a folder one level too high gave no message, and the demo app got the code. An app without `__init__.py` now loads, as in ADK.
- 2027-01-02: an own app must also be in `ADKBOX_ALLOWED_APPS`, and gets only the variables named there, see `2027-01-02-allow-apps-by-name-and-run-each-in-its-own-process`. The runner now also hides the values of variables such as `AZURE_CLIENT_SECRET`.
