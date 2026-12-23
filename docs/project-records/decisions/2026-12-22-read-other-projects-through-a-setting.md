---
title: "The user names readable folders of other projects in .env"
status: accepted
date: 2026-12-22
applies_to:
  - "agent_bridge/run_adk_sandbox.py"
  - ".env.example"
rejected:
  - "Command option such as --mount - the coding agent would choose the folder, and could send a private one to Google"
  - "Always mount the current folder - most project folders contain a .env file, so the runner refuses them"
revisit_when: "Users change the setting many times a day, or a script must read a folder that cannot be named before the run"
supersedes: []
superseded_by:
---

## Context

A script could read only `src/`, the small sample in this repository. To review other code, a coding agent had to paste it into the script. That costs the tokens that this project wants to save. The sandbox itself could already read a folder outside the repository; only a setting was missing.

## Decision

`ADKBOX_EXTRA_MOUNTS` in `.env` holds `/NAME=ABSOLUTE_FOLDER` pairs with `;` between them. The user writes it once. All mount rules stay: read-only, no overlap, and no folder with a `.env` file. When a script uses a wrong path, the error names the readable folders, so the agent can correct itself.

## Alternatives

Both were considered only. The auto-approve rule in the README also matches the runner with extra options. A command option would then let the agent add any folder without a question to the user. The rule does not match a command that sets a variable first.

## Consequences

The apps can review real projects. More private code can reach Google, so the README links the terms for free and paid keys. The runner still detects only `.env` files as secret, not key files such as `*.pem`. An agent that can edit files could change `.env` itself: `AGENTS.md` forbids it, but no check enforces it. We notice a wrong choice when users ask for a command option, or when a secret file was readable.

## Updates

- 2026-12-23: the runner now refuses more names of secret files, such as `*.pem` and `credentials.json`. The user approved this change of RULE-003.
- 2026-12-23: `cacert.pem` is allowed again. It holds only public certificates, and it blocked most projects with a Python environment. The user approved this change of RULE-003.
- 2026-12-23: the auto-approve rule in the README no longer matches a command with options. The main reason against a command option stays: the coding agent would choose the folder.
