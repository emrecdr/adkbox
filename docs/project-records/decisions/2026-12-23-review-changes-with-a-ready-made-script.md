---
title: "Review changes with one ready-made script that takes arguments and piped text"
status: accepted
date: 2026-12-23
applies_to:
  - "recipes/**"
  - "docs/personal-skill/**"
  - "agent_bridge/run_adk_sandbox.py"
rejected:
  - "Each agent writes its own review script - it costs tokens in each session, and nothing checks the findings"
  - "A review command on the host, such as adkbox review - a second program beside the sandbox, with its own rules for files"
  - "Mount the open project automatically - most project folders contain a .env file, so the runner refuses them"
  - "Always read stdin beside a script file - a terminal can keep an unused pipe open, and the runner would wait forever"
  - "A structured output schema in the reviewer app - free questions to the same app would then stop working"
revisit_when: "Users need the findings in another program, for example as comments on a pull request"
supersedes: []
superseded_by:
---

## Context

The most common task is a review of the user's own changes. The runner could not do it: it ignored piped text when a script file was given, and a script file got no arguments. Each agent wrote a new script, and a model can report code that does not exist.

## Decision

A script file can import `args` and `piped_text` from the virtual module `adkbox`. The runner reads stdin only for a `-` argument. `recipes/review.py` uses both: it reviews files, folders or a git diff. It accepts a finding only when the quoted code is in the file, and it corrects the line number from that quote. A personal skill gives the same command to an agent in any project.

## Alternatives

A script by each agent: tried until now. The other options: considered only.

## Consequences

A review of changes needs no mount and no setting. The agent chooses the text that it pipes in, so the mount check does not protect a diff. The script therefore sends only source files from a diff. An agent could already paste any text into a script, so this opens no new way out.

The runner must start with `python -I` in other projects. Without it, a test project replaced a module of the runner and ran its own code on the host. On Windows, `cmd` also looks for `git` in the open project first, so the skill turns that off. The quote check proves that the code exists, not that the problem is real. `evals/review_quality.py` measures that part. We notice a wrong choice when agents still write their own review scripts.
