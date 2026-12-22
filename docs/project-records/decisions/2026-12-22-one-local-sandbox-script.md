---
title: "Coding agents reach the apps through one local sandbox script"
status: accepted
date: 2026-12-22
applies_to:
  - "agent_bridge/**"
rejected:
  - "MCP or A2A servers, or a uvicorn HTTP bridge - background processes, and each large result passes through the chat"
  - "Docker, Kubernetes or a cloud sandbox such as E2B or Daytona - extra software or a second account, and a script needs a channel back to the host"
  - "A central ADK agent as orchestrator - it writes file content again as paid output tokens and adds model calls in series"
revisit_when: "Agents on another machine must use the apps, or a real script needs a Python feature that pydantic-monty 1.7.0 lacks and an ADK tool cannot replace"
supersedes: []
superseded_by:
---

## Context

Coding agents waste tokens and time when large results go through many tool calls. The apps must also keep working without the bridge.

## Decision

The coding agent sends one short Python script to a local runner. The script runs in a `pydantic-monty` worker process. It can call several apps, combine their answers in Python, and print only the final result. The host makes the model calls, so the API key never enters the worker.

## Alternatives

**Servers:** considered only. They are a non-goal in the specification.

**Containers and cloud sandboxes:** considered only. A script calls `ask()` on the host while it runs, so a container needs its own channel back to the host, probably a server. Docker is also extra software on each laptop. A cloud sandbox needs a second account and gives the code to one more company. Google already gets the code that a script puts into a prompt.

**Central ADK agent:** considered only, but checked in the ADK source. `AgentTool` passes the text that the router model writes, so file content could also be cut off. An agent that already has a parent cannot get a second one.

Evidence: `_docs/adkbox_spec.md` in commit `5ff014f`. Evidence: `_docs/adkbox_audit_and_roadmap.md` in commit `5ff014f`.

## Consequences

No server and no container to start. The script is limited to what `pydantic-monty` supports, which is less than normal Python. Each run pays the import time of ADK.
