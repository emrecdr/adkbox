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

## 2026-12-22: first phase on GitHub (1a0f996)
- Where we stood: all gates passed on one Mac. Nothing had run on Windows.
- What we set out to do: publish to GitHub, prove Windows and macOS in CI, and add these project records.
- What happened: CI passed on Windows, Linux and macOS. It found a self-test that failed only on Windows. An unstable test showed a real bug: a model call could start after the script had ended. GitHub often had no free Mac, so some runs show a cancelled macOS job.
- What changed our mind: the apps could review only the sample code. The user can now add folders of other projects, see decision `2026-12-22-read-other-projects-through-a-setting`.
- Where we stand now: no real Gemini answer and no real Copilot session on Windows is proven yet. Left for later: sessions that survive a run, an allowlist of apps, and a short console command. Details: `_docs/adkbox_audit_and_roadmap.md` in commit `5ff014f`.

## 2026-12-23: review your own changes in any project (f61514a)
- Where we stood: a script could read other projects through a setting. It could not review uncommitted changes, and each agent wrote its own review script.
- What we set out to do: make the review of changes work in any project, without a setting, and check what the model reports.
- What happened: `recipes/review.py` now reviews files, folders and diffs, and lists a finding apart when its quoted code does not exist. A personal skill brings it to all projects. The runner refuses more names of secret files. `evals/` can count the known bugs that `reviewer` finds.
- What changed our mind: one ready-made script replaced the scripts of the agents, see decision `2026-12-23-review-changes-with-a-ready-made-script`. One limit for model calls and file reads was too low, see decision `2026-12-23-limit-model-calls-and-file-reads-separately`.
- Where we stand now: the offline tests pass on Windows, macOS and Linux. The first real Gemini reviews finished on 2026-12-24, with `gemini-3.6-flash`, because the default model was overloaded on both days. The first real run of the review script did not confirm a correct finding: Gemini had left out the first `/` of the file name. The script now accepts such a name. No real Copilot session on Windows is proven yet.

## 2026-12-25: your own apps, outside this repository (ffd2305)
- Where we stood: the review of changes worked in any project. The runner loaded apps only from this public repository.
- What we set out to do: serve the main use first, which is GitHub Copilot in VS Code on Windows, with projects in Azure DevOps.
- What happened: own apps can stay in a private folder and can use Azure OpenAI. `--check` lists all apps and their problems without a model call. `docs/build-an-app.md` is the one guide for people and coding agents. The review script hides keys with a known form.
- What changed our mind: `reviewer` and `architect` are only demo apps, and the product is the runner, see `VISION.md` and decision `2026-12-25-run-own-apps-from-a-folder`. A switch to `gemini-helium` was taken back after failed reviews, see decision `2026-12-22-default-model`.
- Where we stand now: the offline tests pass on Windows, macOS and Linux. No real call to Azure and no real Copilot session on Windows is proven yet.
