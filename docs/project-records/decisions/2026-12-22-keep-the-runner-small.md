---
title: "Keep the runner a simple filter: script in, text out"
status: accepted
date: 2026-12-22
applies_to:
  - "agent_bridge/**"
rejected:
  - "--json output - agents read plain text and exit codes, and JSON costs extra tokens"
  - "--doctor flag - uv run pytest already checks the setup"
  - "--apps flag or a sync script for AGENTS.md - apps are found automatically"
  - "ask_json() helper - json.loads(await app.ask(...)) works in a script"
  - "Run log files - extra disk writes, and a risk that secrets are stored"
  - "Token budget engine - the limit on calls and the spend limit of the key already bound the cost"
  - "Separate limit of 12 calls - the limit on suspensions already caps the calls"
  - "Lazy import of ADK - every run that calls a model needs the import anyway"
revisit_when: "A user needs one of these for a real task, and no simple way exists"
supersedes: []
superseded_by:
---

## Context

An audit proposed many features for the runner. Each one adds code, options and documentation for coding agents to read.

## Decision

The runner reads one script and writes text and an exit code. It gets a new feature only when a real task needs it.

**Postponed, not rejected.** Build it when the condition is true:

- Sessions that survive a run, with `SqliteSessionService`: when agents need memory between runs.
- More read-only folders through a setting: when the folders change often.
- An allowlist of apps: before an app gets a tool with host rights.
- A short `adkbox` command and `-c` for code: when the long command causes real trouble.

## Alternatives

All were considered only. The audit measured the ones that depend on the behaviour of the sandbox.

Evidence: `_docs/adkbox_audit_and_roadmap.md` in commit `5ff014f`.

## Consequences

Little code to maintain, and one command to learn. Agents must split very large jobs over several runs.

## Updates

- 2026-12-22: the setting for more read-only folders is built, see `2026-12-22-read-other-projects-through-a-setting`.
- 2026-12-23: a separate limit on model calls is built, because the first reason is no longer true, see `2026-12-23-limit-model-calls-and-file-reads-separately`.
- 2026-12-23: script arguments and piped text are built, see `2026-12-23-review-changes-with-a-ready-made-script`.
- 2026-12-25: the user asked for a check of the app folders, so `--check` is built. The reason against `--doctor` is no longer true: `uv run pytest` does not see apps outside this repository.
- 2027-01-02: the allowlist of apps, an `--apps` option that limits a run, and a log without text are built, see `2027-01-02-allow-apps-by-name-and-run-each-in-its-own-process`.
