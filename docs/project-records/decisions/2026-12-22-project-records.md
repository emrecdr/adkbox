---
title: "Keep project records in docs/project-records with one small checker"
status: accepted
date: 2026-12-22
applies_to:
  - "docs/project-records/**"
rejected:
  - "devt plugin - too heavy and too complex for new projects"
  - "Record files spread over docs/ and scripts/ - they mix with the project's own documents and scripts"
revisit_when: "After two months of use, nobody can name a case where a record changed what an agent did"
supersedes: []
superseded_by:
---

## Context

AI agents write most of the code. A new session does not know why earlier choices were made. It can then propose a rejected option again, or break a rule that nobody wrote down. GitHub Copilot, Gemini and Claude must all follow the same rules.

## Decision

All records live in `docs/project-records/`: vision, hard rules, architecture, story, decisions, incidents and lessons. `AGENTS.md` tells every agent when to read and write them. One Python script with no dependencies checks the format and shows the records for a path or a name.

The files in `_docs/` are temporary files from the first development phase. The content that still matters was copied into these records and `docs/outer-sandbox.md`. Do not update `_docs/` any more.

## Alternatives

The `devt` plugin was used in earlier projects. It has many agents, workflows and a search database, and that is too heavy here.

Files spread over `docs/` and `scripts/` were considered only.

## Consequences

Agents find earlier decisions and rejected options before they plan. Each important choice costs one short file, or two lines in a commit message. A person must read and accept each decision. If nobody reads the records, they become noise: then remove the folder.

## Updates

- 2026-12-22: the folder `_docs/` is removed. Its files stay readable in commit `5ff014f`.
