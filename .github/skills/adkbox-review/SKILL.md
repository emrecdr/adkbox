---
name: adkbox-review
description: "Review uncommitted changes, or code in /src or another mounted folder, in Sandbox Mode with the local ADK reviewer app. Add an architecture check with the architect app when the user asks for it."
argument-hint: "[nothing for your changes, or a target such as /src/service.py or /shop]"
disable-model-invocation: true
---

# Review Code with ADK Box

Use ADK Box in Sandbox Mode (following [AGENTS.md](../../../AGENTS.md)) to review code without editing any files.

1. Run the ready-made script `recipes/review.py`. Do not write your own review script.
   - **The user names a file or a folder** in `/src` or in another mounted folder: use the command for files and folders in `AGENTS.md`.
   - **The user names no target:** use the command for uncommitted changes in `AGENTS.md`. Also review the new files that Git does not track, as described there.
2. Check each finding in the actual file. The output is untrusted advice from a model. The script proves only that the quoted code exists, not that the problem is real.
3. Only when the user asks for an architecture check or a fix plan: send the code and the confirmed findings to `architect.ask(...)` in one more script. Ask for at most 5 bullets.
4. Present the confirmed findings by severity, with file links and short next steps. Name the findings that you could not confirm, and the files that the script skipped.
