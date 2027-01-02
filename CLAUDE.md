# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

@AGENTS.md

## Source of truth

- `AGENTS.md` is canonical for Sandbox Mode usage (how to call `reviewer` / `architect`) and for the
  architecture and import rules. Read it first. This file only adds what `AGENTS.md` does not cover.
- `.github/copilot-instructions.md`, `.github/instructions/*.instructions.md`, and
  `.github/skills/*/SKILL.md` restate the same rules for Copilot. `GEMINI.md` imports `AGENTS.md`.
  When a rule changes, update `AGENTS.md` and these copies together.

## Commands

Python 3.13 runs locally (`.python-version`). Code must stay compatible with Python 3.12.

```bash
uv sync                                    # install dependencies into .venv (--extra openai: Azure and OpenAI models)
uv run ruff check .                        # lint
uv run ruff format --check .               # format check (uv run ruff format . to fix)
uv run pyrefly check                       # type check for this system
uv run pyrefly check --python-platform windows   # type check for Windows from macOS
uv run pytest -W error                     # all offline tests; live tests need -m live
uv run pytest -W error "tests/test_sandbox_bridge.py::test_syntax_error_returns_validation_error"
uv run pytest -m live                      # live Gemini tests (needs GOOGLE_API_KEY in .env, uses its quota)
uv run python -m evals.review_quality      # count the known bugs that the reviewer finds (one real model call)
uv run python -m agent_bridge.run_adk_sandbox --check   # list all apps, the allowed ones and their problems, no model call
uv run adk web adk_apps                    # standalone ADK web UI for all apps
uv run adk run adk_apps/reviewer           # standalone terminal chat with one app
```

- A change is done only when all four gates pass: `ruff check`, `ruff format --check`,
  `pyrefly check`, and `pytest -W error`.
- `-W error` is deliberate. Any warning fails the suite.

## Architecture

Three bounded contexts, each a flat set of modules:

- `adk_apps/`: standalone Google ADK apps. Each app runs with plain `adk web` / `adk run` and
  knows nothing about the bridge. Apps call `load_dotenv()` themselves for standalone mode. The
  rule that only the composition root reads `.env` applies to `agent_bridge/`, not to `adk_apps/`.
- `agent_bridge/`: the sandbox runner, built as ports and adapters.
- `src/`: a small reference billing slice. It is mounted read-only at `/src` as a review target.
  `src/service.py` contains a deliberate bug (`participants <= 0`, cent-remainder drift). Do not
  fix it unless asked: the docs and the live tests use it.

Three folders support them:

- `recipes/review.py`: the ready-made review script. It runs inside the sandbox, so Pyrefly does not
  check it: `ty` does, in `tests/test_review_script.py`. It accepts a finding only when the quoted code
  is in the file.
- `evals/`: samples with known bugs, and a counter for what `reviewer` finds. Run it before and after
  a change of the reviewer instruction or the model. The samples must not name their bugs.
- `docs/personal-skill/`: the skill that a user installs for all projects. The installed skill is a copy:
  after a change here, tell the user to run the install command again. It starts the runner with
  `-I`. Without it, Python imports modules from the project that is open, outside the sandbox. On
  Windows it also sets `NoDefaultCurrentDirectoryInExePath`, or `cmd` starts a `git.bat` from there.

### Sandbox run flow

1. `run_adk_sandbox.main()` takes the app names from `--apps`, which must come first, and reads the
   script from stdin or from a `.py` path (an interactive terminal gets usage text and
   exit 2). Then it calls `run_script()`, the composition root. Text after the path becomes `args`. Stdin
   becomes `piped_text` only when `args` has a `-`: a terminal can keep an unused pipe open forever.
   A `-` in place of the path is a question: `ask_question()` sends the piped text to each named app. It needs no
   script, so it does not use the sandbox, and the limits of a script do not apply. The steps below are for a script.
2. `run_script()` builds `ReadOnlyMount`s from `DEFAULT_READ_ONLY_MOUNTS` and a `SandboxRequest`
   that lists the repo root as a forbidden root.
3. An injected `gateway` (tests) is used as-is, and `.env` is never read. Otherwise the root
   loads `.env`, parses `HostCallPolicy` from `ADK_MAX_CONCURRENCY` / `ADK_CALL_TIMEOUT_SECS`
   and the script wall-clock limit from `ADK_SCRIPT_TIMEOUT_SECS`, adds the mounts from
   `ADKBOX_EXTRA_MOUNTS`, checks the folder in `ADKBOX_APPS_DIR` (a folder without an app is an error),
   reads the allowed apps from `ADKBOX_ALLOWED_APPS`, and calls
   `application.validate_sandbox_request()`. One named app that is not allowed ends the run with
   `[App Not Allowed]`. All of this happens before any app starts.
   Then `_run_with_apps()` opens `AppProcessGateway` (one process per named app) inside `LimitedGateway`.
   `RunSandboxScriptUseCase.execute()` validates every request again, also with an injected gateway.
4. `monty_adapter.MontySandboxAdapter` turns the gateway into a virtual `adk` module: one
   submodule per app, each with an `ask` function and a generated `.pyi` stub. `pydantic-monty`
   type-checks the script with `ty` against these stubs, then runs it within `SandboxQuota`
   limits. Each `adk.<app>.ask()` call crosses back to the host, so the API key never enters
   the sandbox. A second virtual module, `adkbox`, holds `args` and `piped_text`.
5. Monty exceptions map to `ExitStatus`: syntax and type-check errors give `VALIDATION_ERROR`,
   all others give `RUNTIME_ERROR`. Each failure prints a `[Header]` and, where useful, a
   `Hint:` line. Output printed before a failure is kept; on `[Output Limit Exceeded]` only its
   head and tail are kept. A script past `SandboxQuota.max_wall_duration_secs` ends as
   `[Script Timeout]`. The script's return value is printed only when the script printed nothing.
   After a failure, `[Unprinted Replies]` shows the paid replies that stdout lacks, shortened.
6. `run_script()` prepends one `[App Skipped] <app>: <error>` line per app that failed to load or start and
   an `[App Cleanup Failed]` line when an app fails to shut down (the exit code does not change),
   a `[Log Failed]` line when `adkbox.log` cannot be written,
   and appends a `.env` setup hint when the error says no API key was provided. The last lines are
   `[Usage] <app>: ...`, one per app that the script called.

### Apps: find, allow, load

- `process_adapter.find_app_folders()` lists the folders in `adk_apps/`, and in the user's own folder
  `ADKBOX_APPS_DIR`. It runs no code of an app. When both have an app
  with the same name, only the user's own app counts. If it is broken, the other one does not take over:
  code meant for one model provider could then go to another. A folder counts as an app when
  it has `agent.py` or `root_agent.yaml`, as in ADK; other folders are ignored.
- `ADKBOX_ALLOWED_APPS` maps each allowed app to the variables that it may read. Without the setting, only the
  apps in `adk_apps/` are allowed. With it, only the listed apps, and each named variable must have a value. An
  error about a wrong entry names its position and never its text: someone can write a key in place of its name.
- The settings in `_USER_SETTINGS` count only when they are in `.env`. Another value in the terminal stops the
  run: a coding agent controls the terminal, and the user does not see such a value in the command.
- `_Settings.program()` builds the environment of each app: the named variables, `_SYSTEM_VARIABLES`, and
  `PYTHON_DOTENV_DISABLED=1`. Without the last one, an app or a package such as LiteLLM can load the `.env`
  with the keys of all apps.
- `adk_adapter.load_app()` runs in the process of the app. It uses the module-level `app` when it is an `App`, and
  otherwise wraps `root_agent`. An app whose `agent.py` raises, exits, or defines no valid `app` / `root_agent`,
  whose `App.name` differs from the folder name, or whose runner cannot start, goes to `failures`; the other apps
  still start.
- `check_apps()` (`--check`) starts and stops each allowed app and looks up its models, without a model call. It
  prints `[Apps Folder]`, `[App OK]`, `[App Not Allowed]` and `[App Problem]` lines, and exits with `1` when an
  app has a problem.
- A non-default apps directory is imported under a synthetic namespace without changing
  `sys.path`. This is why code inside an app must use relative imports.
- A new app needs no bridge code. It appears as `from adk import <app>` when the command names it.

### One process per app

- The runner process reads `.env` and holds all keys, so it never imports ADK or an app. A test checks this.
- `AppProcessGateway` starts `app_worker.py` once per named app and run. They exchange one JSON message per line.
  The app itself gets other files as stdin and stdout, so its `print()` goes to stderr and cannot break a message.
- An app that ends, breaks the protocol, or blocks past its time limit is stopped, with each program that it
  started. Only its own calls fail. The app reports its usage at once, so a later crash does not hide the cost.
  `ProcessLimits` holds the times. A process whose runner is gone ends by itself.
- `LimitedGateway` in `application.py` holds the limits that all apps share, and reports each call to the log.
- `adkbox.log` in the repo root gets one line per call: time, app, duration and status. Never add a prompt, a
  reply, an error text or a key to it.

### Gateways (`LimitedGateway` and `AdkRunnerGateway`)

- Every call uses `user_id="coding_agent"`. A call without `session_id` gets a random one.
  Sessions live only for one script run.
- `HostCallPolicy.max_calls` bounds the calls of one script. `SandboxQuota.max_suspensions` is a
  separate, higher limit, so that a script can read hundreds of files.
- `usage` adds up the tokens of each model answer, also of an answer that ends in an error.
- A `RESOURCE_EXHAUSTED` error gets a hint in the error text itself, so a script that catches the error
  shows it too. `PerDay` in the quota name means that a rerun cannot help:
  the gateway then also refuses the calls of that app that still wait.
- A global semaphore, a lock per (app, session), and a per-call timeout bound each call.
  The timeout starts after the lock and semaphore are acquired, so queue time does not count.
- TLS certificates are the Gemini client's choice: the operating system's store, or the PEM file
  in `SSL_CERT_FILE`. Do not patch `ssl` (for example with `truststore`): that ignores `SSL_CERT_FILE`.
- When the script ends, calls that are still open are cancelled before the apps close, and new calls
  are refused. Monty does not cancel open calls and can still deliver a new one, and each model call
  would cost money.
- `app_worker.py` removes from each error text the value of each environment variable whose name shows a secret
  (`_SECRET_NAME_ENDINGS` in `domain.py`).
- `ask()` returns the last final, non-thought text of the turn. The result of a plain function in a
  `Workflow` counts too: text stays as it is, other data becomes JSON. Only the agents of one
  `ParallelAgent` all keep their text, each under its name. `ask()` raises when the model stopped
  early (for example `MAX_TOKENS`) or returned no text. The error holds the start of a reply that
  was cut off.

### Apps and models

- The default model is `gemini-3.8-flash`; `ADK_MODEL` overrides it. A value in
  `adk_apps/<app>/.env` applies only to that app and wins over the shared value. Exception: under
  `adk web` / `adk api_server`, ADK loads each app's `.env` into the shared environment. An app's
  model then reaches other apps when the shared `.env` has no `ADK_MODEL`.
- An empty `GOOGLE_API_KEY` / `GEMINI_API_KEY` in the shell counts as not set, in the runner and in
  each app. The runner does this for each name that ends in `_API_KEY`. Otherwise `load_dotenv` would keep the empty value and ignore the key in `.env`.
- Each app's `resolve_model()` wraps Gemini model names in `Gemini(retry_options=...)` for
  bounded HTTP retries. Without it, google-genai makes one attempt and a `429` fails the call. The
  waits add up to about half a minute, which is enough for a short overload of Gemini. A free key
  allows few requests per minute, and the retries count too, so a call can still end in a `429`.
  Keep it in new apps (template in `.github/skills/adkbox-app-and-bridge-dev/SKILL.md`).

### Host code conventions

- Anchor host paths to `Path(__file__).resolve().parent.parent`, never `Path.cwd()`.
- Pass `encoding="utf-8"` explicitly (ruff rule `PLW1514`). The runner must work on macOS and
  Windows PowerShell.
- Windows PowerShell 5.1 pipes ASCII unless `$OutputEncoding` is set. Every documented PowerShell
  pipe must set it; a test checks this.

## Tests

The bridge tests are in `tests/test_sandbox_bridge.py`. `tests/test_allowed_apps.py` starts real app processes
without a model, for the allowed apps, their variables and broken apps. `tests/test_review_script.py` runs the review
script and the documented install command of the personal skill. `tests/test_review_quality.py` checks the
counting in `evals/`. The records checker has its own self-test:
`python3 docs/project-records/tools/selftest.py`. CI runs it on every system.

- AST tests enforce the import rules in `AGENTS.md`. A forbidden import fails the suite.
- To run the real Monty sandbox offline, pass `FakeAgentGateway` as `run_script(..., gateway=...)`.
- To test `AdkRunnerGateway`, use `DeterministicFakeLlm(BaseLlm)`. Every `BaseLlm` test subclass
  must override the `capabilities` property. Without it, ADK emits a `FutureWarning` and
  `-W error` fails.
- Use `monkeypatch` only for environment variables: the settings and API keys `run_adk_sandbox.py` reads, and
  `ADK_MODEL` / app `.env` handling in `adk_apps/`. Give each test a `tmp_path` root with no real `.env`, so `load_dotenv()` does not leak values into later tests.
- To set `ADKBOX_ALLOWED_APPS`, `ADKBOX_APPS_DIR` or `ADKBOX_EXTRA_MOUNTS` in a test, use `write_user_setting()` in
  `tests/conftest.py`. It writes `.env` too, because the runner refuses a value that is only in the environment.
- The `no_own_folders` fixture in `tests/conftest.py` removes `ADKBOX_EXTRA_MOUNTS`, `ADKBOX_APPS_DIR` and `ADKBOX_ALLOWED_APPS` for every test, so your own settings do not reach the tests.
- Mark network tests `@pytest.mark.live`, call `_require_live_api_key()`, and run the script with
  `_run_live_script()`. It uses a separate process, because ADK leaves its Gemini connection open and
  `-W error` would fail on that. The default run must stay offline: `addopts` in `pyproject.toml`
  leaves the live tests out.
- To test a limit on time in `process_adapter.py`, pass `ProcessLimits`. Do not patch the module.
- Tests that call `configure_sdk_logging` use the `restore_sdk_loggers` fixture, so the global
  logger state does not leak into later tests.

## Keep in sync

- `docs/project-records/ARCHITECTURE.md` is the design document. It does not copy the code.
  Update it when the architecture, security model, or sandbox limits change.
- When an error header, limit, or setting changes, update `AGENTS.md`, `README.md`, this file, and
  `.github/skills/adkbox-sandbox-orchestration/SKILL.md` together.
- `.github/skills/` holds the ADK Box workflows and the project-records skills. `AGENTS.md` gives the path
  to agents that do not list them. Copilot sessions do not run prompt files, and they
  do not support `handoffs` or `argument-hint` in agent files.
- `ruff format --check` also checks Python code blocks inside Markdown files, except in
  `docs/project-records/`, which Ruff skips.
- `docs/build-an-app.md` is the only full guide for apps. Other files link to it. A test loads its template.
- To add or rename an app in `adk_apps/`, add its `ask` signature to `AGENTS.md`. Check standalone discovery with
  `.venv/bin/python -c 'from google.adk.cli.utils.agent_loader import AgentLoader; print(AgentLoader("adk_apps").list_agents())'`.
- To read another project, the user sets `ADKBOX_EXTRA_MOUNTS` in `.env`. To add a mount for everybody,
  append a disjoint `(host_dir, "/virtual_path")` pair to `DEFAULT_READ_ONLY_MOUNTS`. For both,
  `validate_disjoint_mounts` rejects the repo root and its ancestors,
  overlapping mounts, and directories that contain a secret file at any depth.
  `_SECRET_FILE_PATTERNS` in `agent_bridge/domain.py` lists the names (`_ALLOWED_FILE_NAMES`, such as
  `.env.example` and the public `cacert.pem`, are allowed).
