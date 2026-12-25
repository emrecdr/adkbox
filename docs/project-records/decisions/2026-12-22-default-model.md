---
title: "Use gemini-3.8-flash as the default model, with retries"
status: accepted
date: 2026-12-22
applies_to:
  - "adk_apps/**/agent.py"
  - ".env.example"
rejected:
  - "gemini-2.5-flash - deprecated, and Google silently sends its requests to a Lite model"
  - "gemini-3.6-flash - stable, but older"
  - "gemini-3.5-flash-lite - cheapest, but the weakest reviews"
  - "A plain model name without retries - the SDK then tries once, and a 429 error fails the call"
revisit_when: "Google deprecates gemini-3.8-flash, sends its requests to another model, or lists a newer stable model for the same use"
supersedes: []
superseded_by:
---

## Context

The old default, `gemini-2.5-flash`, was deprecated. Both apps review and design code, so quality matters more than the lowest price.

## Decision

The default is `gemini-3.8-flash`. `ADK_MODEL` replaces it. `resolve_model()` gives each Gemini model a limited number of retries, and passes other model names through unchanged.

## Alternatives

The models were compared on Google's models page, not measured. The missing retries were found in the source of the SDK.

Evidence: `_docs/adkbox_audit_and_roadmap.md` in commit `5ff014f`.

## Consequences

Better reviews than with a Lite model, at a higher price. Google calls this model "previous-generation", so check the [models page](https://aistudio.google.com/docs/models) from time to time. Do not wait for a shutdown date or for the name "Flash". Google retired `gemini-3.7-flash` without a shutdown date, by sending its requests to another model. The Gemini 4 models do not use the name "Flash".

## Updates

- 2026-12-25: Google now names `gemini-helium` (stable since 2026-12-18) as the replacement for this model, so the condition to reopen this decision is true. We tried `gemini-helium` with a free key, and stay with the old default for now. Two of four real reviews failed: one at the limit of 120 seconds, one after six `503` answers. On the same day, `gemini-3.6-flash` finished one of these reviews in 36 seconds, and `gemini-3.8-flash` in 98 seconds. Try again when `gemini-helium` answers without `503` errors.
