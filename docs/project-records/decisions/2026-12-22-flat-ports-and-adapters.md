---
title: "Use flat ports and adapters without ceremony"
status: accepted
date: 2026-12-22
applies_to:
  - "agent_bridge/**"
  - "src/**"
rejected:
  - "Deep folder trees such as domain/entities or application/commands - ceremony without a use in a small project"
  - "Dependency injection container or service locator - the parts are connected by hand in one file"
  - "Abstract base classes for the ports - Protocol types need no inheritance"
  - "Mapper layers between data objects - the same frozen objects pass through all layers"
revisit_when: "One bridge module does two separate jobs and passes about 500 lines, or a second entry point needs other adapters"
supersedes: []
superseded_by:
---

## Context

The bridge depends on two external runtimes: `google-adk` and `pydantic-monty`. The rules of the sandbox must be testable without a network or an API key.

## Decision

One file for each layer: domain, ports, application, adapters, composition root. Imports point inward only, and tests check this. Ports are `typing.Protocol` types. `run_adk_sandbox.py` connects all parts.

## Alternatives

All four were considered only. They come from larger systems.

Evidence: `_docs/adkbox_spec.md` in commit `5ff014f`.

## Consequences

Tests pass a small fake gateway and need no patches. An adapter can be replaced without a change in the domain. The rules cost some discipline: an adapter must not read settings or print.
