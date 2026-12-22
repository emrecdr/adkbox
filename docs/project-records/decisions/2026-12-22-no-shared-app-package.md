---
title: "Each app keeps its own setup, and scripts import apps by name"
status: accepted
date: 2026-12-22
applies_to:
  - "adk_apps/**"
  - "agent_bridge/ports.py"
  - "agent_bridge/monty_adapter.py"
rejected:
  - "Small adk_core package with adk.APPS and adk.ask(name) - a new package and a second way to call apps, for only two apps"
  - "Large adk_core package with base class, export() and catalog scanner - two contracts for one thing, and fragile code"
  - "adk.ask_many() on the host - it bypasses the limit on model calls"
  - "Shared code in adk_apps/_shared/ - adk run and adk api_server list the folder as an app"
revisit_when: "About four apps exist, or apps need shared tools"
supersedes: []
superseded_by:
---

## Context

The two apps repeat the same setup for the model, `.env` and retries. The repeated part is about half of each `agent.py`. A shared package was proposed twice.

## Decision

Each app keeps its own setup in its `agent.py`. A script imports the apps that it needs, for example `from adk import reviewer`. To choose an app by name, a script uses a normal dict. To survive one failed call, it uses the `safe()` helper in `AGENTS.md`.

When apps later share real code, put it in a new top-level package next to `adk_apps/`, not inside it.

## Alternatives

**Small package:** considered only, with a written design. Its main example failed its own type check. It would remove the repeated setup and give a place for shared tools.

**Large package:** considered only. Most of its stated reasons were wrong when they were tested.

**`_shared` folder:** considered only, but checked in the ADK loader source.

Evidence: `_docs/adkbox_audit_and_roadmap.md` in commit `5ff014f`. Evidence: `_docs/adkbox_validation_and_recommendations.md` in commit `5ff014f`.

## Consequences

The code stays small, and each app can be copied or deleted alone. A new app repeats the setup, so a fix there must be made in each app and in the template of the `adkbox-app-and-bridge-dev` skill. A new app also needs one line in `AGENTS.md`; a test checks that.
