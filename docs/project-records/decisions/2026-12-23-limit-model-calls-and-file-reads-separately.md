---
title: "Limit model calls and file reads separately"
status: accepted
date: 2026-12-23
applies_to:
  - "agent_bridge/domain.py"
  - "agent_bridge/adk_adapter.py"
rejected:
  - "Only raise the limit on suspensions - one wrong loop could then start hundreds of paid calls"
  - "Keep one limit of 100 suspensions - a script cannot review a folder of about 100 files"
  - "A setting in .env for the limit on calls - nobody needs another value yet"
revisit_when: "A real review needs more than 50 model calls in one run"
supersedes: []
superseded_by:
---

## Context

One limit of 100 suspensions covered model calls and file operations together. The record `2026-12-22-keep-the-runner-small` rejected a separate limit on calls, because the limit on suspensions already capped them. That was true for the small sample in `src/`. Scripts can now read other projects. A test script stopped after 98 file reads and one model call. The user's real source folders hold up to 87 Python files.

## Decision

`SandboxQuota` allows 1,000 suspensions. `HostCallPolicy` allows 50 model calls for each script. The gateway refuses a later call with an error that the script can catch, so the replies before it stay usable.

## Alternatives

Raising only the suspensions: considered only. Keeping one limit: tried, see the test script above. A setting: considered only.

## Consequences

A script can read hundreds of files. Reading 300 files took about half a second in a test. The highest number of paid calls stays about the same as before: 49 parallel calls fitted into the old limit, or 100 calls one after the other. We notice a wrong number when users see `at most 50 model calls`.
