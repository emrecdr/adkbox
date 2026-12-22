# Project story

<!--
How the project got here. Add one entry when a milestone closes, the direction changes or a phase is abandoned.
Not for each pull request. At most ten lines for each entry. Newest entry last. Link to records, do not repeat them.

Format:
  YYYY-MM-DD: milestone name (commit)       <- write this line as a level-two heading
  - Where we stood:
  - What we set out to do:
  - What happened:
  - What changed our mind:                  <- link the decisions, incidents and lessons
  - Where we stand now:
-->

## 2026-12-22: first commit (5ff014f)
- Where we stood: a specification, two apps (`reviewer`, `architect`), the bridge, and an audit with several wrong claims.
- What we set out to do: check every claim, then make the bridge robust with small fixes.
- What happened: a second validation removed the wrong claims. The planned fixes and CI for macOS, Windows and Linux were added. Then the main use became clear: GitHub Copilot on Windows. Script files, text encoding and certificates got attention for that reason. The simplify pass and the code review found nine more problems, and all were fixed.
- What changed our mind: the shared `adk_core/` package lost its reasons, see decision `2026-12-22-no-shared-app-package`. Wrong claims had almost led to it, see lesson `2026-12-22-prove-sdk-claims`. A certificate fix was removed again: the Gemini client already uses the certificates of the system.
- Where we stand now: a last simplify pass and code review are done, and the quality gates pass locally. CI has not run yet.
