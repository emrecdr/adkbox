# ADK Box (`adkbox`)

**A second opinion from Gemini on your code, inside the coding agent you already use. Plus your own review apps.**

GitHub Copilot, Claude Code or Antigravity CLI runs one local command. The `reviewer` app sends your change to Gemini. ADK Box checks that each quoted line is really in your code, and returns a short list. Example output:

```text
$ git diff HEAD | .venv/bin/python -m agent_bridge.run_adk_sandbox --apps reviewer recipes/review.py -
Confirmed findings: 1. Files reviewed: 1.
[HIGH] src/service.py:25 A participant count of 0 raises ZeroDivisionError
  Code: amount=total.amount / Decimal(participants),
  Fix: Refuse a participant count below 1
```

- **Another model looks at your code.** Gemini can see a bug that the agent that wrote the code does not see.
- **Works in all your projects.** [Install one skill](#review-your-own-projects), then say *"use adkbox to review my changes"*.
- **One entry point for your own apps.** Each app is a normal Google ADK app. It also runs alone with `adk web` and `adk run`. Company apps can [stay outside this repository](#build-your-own-apps), and can use Azure OpenAI.
- **You decide which apps run.** Copilot names the apps in the command, so you see them before you approve. ADK Box refuses each app that is not in your list. Each app runs in its own process, and gets only its own key.
- **Nothing runs in the background.** There are no MCP servers, no A2A servers and no containers. Scripts run in a type-checked Rust sandbox (`pydantic-monty`) that never sees your API key.

---

## Why This Project Exists

AI coding agents often waste context tokens and latency passing large intermediate payloads across multiple tool calls or background protocol servers. This repository gives you two ways to use the same Google ADK agents, on **macOS** and **Windows**:

1. **Mode A — Standalone Google ADK (`adk_apps/`):** Develop, debug, and run each ADK app independently with standard ADK commands (`adk web`, `adk run`, `adk api_server`), full toolsets, sub-agents, workflow graphs, and `App`-level plugins.
2. **Mode B — Sandbox Mode (`agent_bridge/`):** Copilot and Gemini send a question, or a short Python script, to a local sandboxed runner. Inside the sandbox, the script can read `/src` and the folders you add, read-only, fan out parallel calls across multiple ADK apps (`await asyncio.gather(...)`), chain/filter outputs in Python, and `print(...)` only the distilled answer back into chat context—while `GOOGLE_API_KEY` never enters the sandbox worker.

```text
Mode A (Standalone ADK)
  Terminal -> uv run adk web adk_apps
           -> uv run adk run adk_apps/reviewer

Mode B (Sandbox Mode for Copilot & Gemini)
  Copilot (AGENTS.md + .github/) / Gemini (GEMINI.md)
    │ names the apps, and sends a question or a short Python script
    ▼
  agent_bridge/run_adk_sandbox.py  (Host Composition Root — reads .env)
    ├── Checks each named app against your list, before any app starts
    ├── Inner Sandbox: pydantic-monty Rust worker
    │     • Static type-check (`ty`) before execution
    │     • 32 MB RAM, 5s CPU, 100 recursion, 1,000 suspensions, 50 model
    │       calls, 64 KiB output cap, 600 s wall-clock limit per script
    │     • Read-only `/src` and the folders you add (`cap_std` traversal-proof);
    │       NO env, NO network
    └── One process per app: await reviewer.ask(...) / await architect.ask(...)
          • Gets only the variables that you name for it, such as its own key
          • Google ADK InMemoryRunner -> generativelanguage.googleapis.com
```

---

## Prerequisites

* **Python `3.13`** (supports Python `>=3.12`)
* **[`uv`](https://docs.astral.sh/uv/)** `0.12` or newer, the package and environment manager
* A scoped **[Google Gemini API key](https://aistudio.google.com/apikey)** *(required only for live LLM calls—all offline architecture, type-check, and sandbox tests run without an API key)*

---

## 5-Minute Quickstart (First-Time Users)

### 1. Install Dependencies & Verify Offline (No API Key Required)

Run these commands from the repository root:

```bash
uv sync
uv run pytest
```

All tests should pass in a few seconds. The live Gemini tests do not run by default. This confirms that your Python environment, `pydantic-monty` Rust worker, static type-checker (`ty`), `/src` read-only mount confinement, and architectural boundaries all work out of the box.

### 2. Configure Your Gemini API Key (For Live Calls)

Copy `.env.example` to `.env` and set a scoped `GOOGLE_API_KEY` (with spend limits configured in Google AI Studio / Cloud Console):

**macOS (zsh/bash):**

```bash
cp .env.example .env
```

**Windows (PowerShell):**

```powershell
Copy-Item .env.example .env
```

Edit `.env`:

```env
GOOGLE_API_KEY=your_real_scoped_gemini_api_key
ADK_MODEL=gemini-3.8-flash
```

`.env.example` also lists the optional settings: parallel calls, seconds per call, seconds per script, [folders of your own projects](#review-your-own-projects), [a folder with your own apps, and the list of apps that may run](#build-your-own-apps). To give one app its own model, set `ADK_MODEL` in `adk_apps/<app>/.env`; it wins over the shared value. Keep `ADK_MODEL` in the shared `.env` too. Without it, `adk web` can give one app's model to other apps, because ADK loads each app's `.env` into the shared environment.

### 3. Try Mode A: Standalone Google ADK Web UI & CLI

Launch the interactive browser UI hosting both `reviewer` and `architect`:

```bash
uv run adk web adk_apps
```

Open the local URL printed in your terminal (typically `http://127.0.0.1:8000`) and select **`reviewer`** or **`architect`** from the dropdown, or chat directly in your terminal:

```bash
uv run adk run adk_apps/reviewer
```

### 4. Try Mode B: Sandbox Mode from Your Terminal

Review the sample code with the ready-made script. `src/service.py` contains a bug on purpose:

```bash
.venv/bin/python -m agent_bridge.run_adk_sandbox --apps reviewer recipes/review.py /src
```

On Windows, start the line with `.venv\Scripts\python.exe`. The last line, `[Usage]`, shows the model calls and tokens of the run. `--apps` names the apps that may run, with a comma between them. It must come first.

To ask one or more apps a question, save it in a UTF-8 file. Each app gets the whole file, and each answer stands under the name of its app:

```bash
.venv/bin/python -m agent_bridge.run_adk_sandbox --apps reviewer,architect - < question.txt
```

```powershell
cmd /c 'type question.txt | .venv\Scripts\python.exe -m agent_bridge.run_adk_sandbox --apps reviewer,architect -'
```

You can also write your own script. This one asks `reviewer` and `architect` at the same time, chains their answers into a fix plan, and prints only the plan:

**macOS (zsh/bash):**

```bash
.venv/bin/python -m agent_bridge.run_adk_sandbox --apps reviewer,architect <<'PY'
import asyncio
from pathlib import Path
from adk import architect, reviewer

code_text = Path("/src/service.py").read_text()
bugs, design = await asyncio.gather(
    reviewer.ask(f"{code_text}\n\nList the bugs in 1 line."),
    architect.ask(f"{code_text}\n\nName the weakest boundary in 1 line."),
)
print(await architect.ask(f"{bugs}\n{design}\n\nPropose a 1-sentence fix for each point."))
PY
```

**Windows (PowerShell):**

```powershell
$OutputEncoding = [Text.Encoding]::UTF8
@'
import asyncio
from pathlib import Path
from adk import architect, reviewer

code_text = Path("/src/service.py").read_text()
bugs, design = await asyncio.gather(
    reviewer.ask(f"{code_text}\n\nList the bugs in 1 line."),
    architect.ask(f"{code_text}\n\nName the weakest boundary in 1 line."),
)
print(await architect.ask(f"{bugs}\n{design}\n\nPropose a 1-sentence fix for each point."))
'@ | .venv\Scripts\python.exe -m agent_bridge.run_adk_sandbox --apps reviewer,architect
```

Keep the first line. Windows PowerShell 5.1 pipes ASCII by default and turns every other character of your script into `?`, with no error.

**Any system, from a file:** save the script as a UTF-8 `.py` file and pass its path, for example `.venv/bin/python -m agent_bridge.run_adk_sandbox --apps reviewer my_script.py`. Text after the path reaches the script as `args`, and a `-` gives it the piped text as `piped_text`. Import both from `adkbox`; [`recipes/review.py`](./recipes/review.py) shows how.

Once `.env` is configured, you can also run the automated live Gemini integration tests. They use the quota of your key:

```bash
uv run pytest -m live
```

---

## Using ADK Box in VS Code (GitHub Copilot)

In VS Code you don't run the sandbox commands yourself. You ask Copilot in chat, and Copilot runs the ADK Box runner in the integrated terminal.

### How it works

1. You ask Copilot something like *"Use adkbox to review `/src/service.py`."*
2. Copilot reads [`AGENTS.md`](./AGENTS.md), which tells it how to call the runner and which ADK apps exist.
3. Copilot names the apps in the command, for example `--apps reviewer`. You see the names before you approve. For a review, it runs the ready-made `recipes/review.py`. For a question, it sends a text file. Only for several steps does it write a Python script.
4. ADK Box checks the names against [your list of allowed apps](#build-your-own-apps). One app that is not allowed stops the whole run, before any app starts.
5. A question goes directly to the named apps. A script runs inside the sandbox, calls the named apps, and prints only the final answer.
6. Copilot reads that output and answers you in chat.

### One-time setup

1. Complete Quickstart steps 1–2 (`uv sync` and a `.env` with your `GOOGLE_API_KEY`).
2. Open the **repository root** in VS Code (**File → Open Folder…**). Copilot only picks up `AGENTS.md` from the workspace root, not from a parent folder.
3. Select the project interpreter: Command Palette → **Python: Select Interpreter** → `.venv`.
4. In the Chat view, open **Session Target** and select **Copilot**. Copilot then loads `AGENTS.md`, `.github/copilot-instructions.md`, and `.github/instructions/*.instructions.md`. The older **Local** target is deprecated.
5. Open Copilot Chat (**⌃⌘I** on macOS, **Ctrl+Alt+I** on Windows) and select **Agent**. **Ask** uses read-only tools only.

### Check that it works

Ask Copilot:

> Use adkbox to ask `architect` to reply with only the word READY.

You should see:

- Copilot proposes a terminal command with `-m agent_bridge.run_adk_sandbox --apps architect`.
- After you click **Allow**, the terminal prints `=== architect ===` and `READY`, and Copilot confirms in chat.
- In the response's references list, `AGENTS.md` appears as a used instruction file.

### Approving the terminal command

By default Copilot asks before every terminal command. You have two options:

* **Click Allow each time.** This is the safest option, because you see the apps and the script before they run.
* **Auto-approve only `reviewer` with a saved script.** Add this to your **user** `settings.json`. Copilot sessions do not read this rule from the workspace `.vscode/settings.json`:

  ```jsonc
  {
    "chat.tools.terminal.autoApprove": {
      // macOS / Linux
      "/^\\.venv/bin/python -m agent_bridge\\.run_adk_sandbox --apps reviewer [\\w./-]+\\.py( [\\w/][\\w./-]*)*$/": true,
      // Windows (PowerShell)
      "/^\\.venv\\\\Scripts\\\\python\\.exe -m agent_bridge\\.run_adk_sandbox --apps reviewer [\\w.:\\\\/-]+\\.py( [\\w/][\\w.:\\\\/-]*)*$/": true
    }
  }
  ```

  These rules match only the app `reviewer`, and a saved `.py` script with plain arguments, for example `--apps reviewer recipes/review.py /src/service.py`. Every other app still asks for approval. Keep it so for an app with tools: its tools run outside the sandbox. Tell Copilot to save its script as a UTF-8 `.py` file and to pass the path. A piped script, a piped diff, `< FILE` and `$(...)` still ask for approval. Keep it so: VS Code approves some commands that read files by default, and such a command can send any file through a pipe. Keep the `^` and the `$` in each rule. Without them, a harmful command that only mentions the runner is approved too.

  Approving this runner is relatively low-risk because the script runs inside the sandbox: no environment variables, no network, read-only access to `/src` and the folders you add, and CPU, memory and output limits. One risk stays: a script can contain text that the agent already read, and it can send this text to the model provider of `reviewer`. **Never** auto-approve everything (`"/.*/": true`).

### Built-in Copilot Agents & Skills (`.github/`)

This repository ships ready-to-use VS Code GitHub Copilot customizations for both **running** and **developing** ADK Box. Inspect or manage them anytime via Command Palette → **Chat: Open Customizations**.

* **Custom Agents (Agent Picker):**
  * **`adkbox-runner`** — Read-only + terminal-execute specialist that orchestrates `reviewer` and `architect` in Sandbox Mode without editing workspace files.
  * **`adkbox-developer`** — Full engineering specialist for scaffolding new `adk_apps/*`, evolving `agent_bridge/` / `src/`, writing offline tests, and running the quality gates.
* **Skills you start yourself (type `/` in Copilot Chat):**
  * `/adkbox-review` — Review your uncommitted changes, a whole branch, or code in `/src` or in a folder you added.
  * `/adkbox-new-app` — Build a new Google ADK app, in your own folder or in `adk_apps/`, and check it without a model call.
  * `/adkbox-verify` — Run Ruff, Pyrefly, `pytest -W error`, CLI smoke checks, the check of all apps, ADK `AgentLoader`, the JSON settings blocks in `docs/outer-sandbox.md`, and the project records check.
* **On-Demand Skills (loaded automatically or via `/<skill-name>`):**
  * [`adkbox-sandbox-orchestration`](./.github/skills/adkbox-sandbox-orchestration/SKILL.md) — Sandbox script recipes, `pydantic-monty` rules, exit-code recovery, and untrusted-output safety.
  * [`adkbox-app-and-bridge-dev`](./.github/skills/adkbox-app-and-bridge-dev/SKILL.md) — App scaffolding templates, flat Hexagonal import rules, mount safety, and verification workflows.
* **Project-Records Skills (`.github/skills/`):** `record-decision`, `record-problem`, and `audit-records` write and check the files in [`docs/project-records/`](./docs/project-records/README.md).
* **Always-On & Path-Scoped Instructions:**
  * [`.github/copilot-instructions.md`](./.github/copilot-instructions.md) — Repo-wide baseline linking canonical `AGENTS.md`.
  * `.github/instructions/*.instructions.md` — Auto-applied rules scoped to `adk_apps/**`, `agent_bridge/**`, `src/**`, `tests/**`, and `docs/**`.

### Example prompts

* *"Use adkbox to review my uncommitted changes."*
* *"Use adkbox to run the `reviewer` app on `/src/service.py` and list the edge cases."*
* *"Use adkbox to run `reviewer` and `architect` in parallel on `/src/domain.py` and `/src/service.py`, then propose a minimal fix."*
* *"Use adkbox: ask `reviewer` for bugs in `/src/service.py`, pass its answer to `architect` for a 3-step refactoring plan, and print only the plan."*

**Tips:**

* Say **"adkbox"** or name the app (`reviewer`, `architect`). Otherwise Copilot may just review the file itself.
* Ask for *"print only the final summary"* to keep the chat short. That is the point of Sandbox Mode.
* `session_id` only lasts for one script run. Each run starts fresh, so put follow-up questions in the same script.
* Sessions in `adk web` (Mode A) and Sandbox Mode (Mode B) are separate. A chat in the web UI is not visible to `ask()`.

### What a good run looks like

```text
$ .venv/bin/python -m agent_bridge.run_adk_sandbox --apps reviewer <<'PY'
from pathlib import Path
from adk import reviewer

code_text = Path("/src/service.py").read_text()
print(await reviewer.ask(f"{code_text}\n\nList edge cases in 3 bullets."))
PY
- participants <= 0 raises ZeroDivisionError or yields a negative share
- ...
```

Exit codes Copilot will see:

* `0`: success.
* `2`: Copilot's script failed validation or the type check. This is normal; Copilot should fix the script and rerun it. For `[App Not Allowed]`, `[Mount Error]` or `[Configuration Error]`, change the setting in `.env` yourself.
* `1`: runtime error. Read the `[Header]` and the `Hint:` line, for example `[Sandbox Runtime Error]`, `[Output Limit Exceeded]`, or `[Script Timeout]`.

### Optional: VS Code agent sandbox (defense in depth)

* **Inner sandbox (`pydantic-monty`):** isolates every piped sandbox script from `.env`, `os.environ`, third-party packages and network sockets automatically.
* **Outer sandbox (VS Code agent sandbox):** set `"chat.agent.sandbox.enabled": "on"` to restrict what *any* agent terminal command can access, for example blocking `~/.ssh`, `~/.aws`, `~/.config/gcloud` and limiting outbound domains to `generativelanguage.googleapis.com`. Copy-paste macOS and Windows templates, including the optional `chat.agent.sandbox.credentials.envVars` secret-masking proxy, are in [`docs/outer-sandbox.md`](./docs/outer-sandbox.md). Run `/sandbox policy` in Copilot Chat to check the active policy.

### Troubleshooting in VS Code

| Symptom                                                 | Fix                                                                                                                                                                                     |
| :------------------------------------------------------ | :-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Copilot reviews the file itself and never runs adkbox   | Say "use adkbox" explicitly, check you're in **Agent** mode, and check `AGENTS.md` appears in the references. Add it manually via **Add Context → AGENTS.md** if needed. |
| Copilot runs `uv run …` and it fails or is blocked   | Reply: *"Use `.venv/bin/python -m agent_bridge.run_adk_sandbox` as described in AGENTS.md."*                                                                                        |
| `No module named agent_bridge` or no `.venv` folder | Run `uv sync` in a normal terminal, then re-select the `.venv` interpreter.                                                                                                         |
| `No API key was provided`                             | Create `.env` from `.env.example` (Quickstart step 2). `.env` is read on every run, so you don't need to restart VS Code.                                                         |
| Exit code `2` with `[TypeCheck Error]`              | Copilot passed wrong types, or imported an app that the command does not name after `--apps`. Ask it to *"fix the script and rerun"*. |
| `[App Not Allowed] <app>`                               | The app is not in your list, or has no folder. No app was started. To allow it, [add it to `ADKBOX_ALLOWED_APPS`](#build-your-own-apps). |
| `[Log Failed] …`                                        | The runner could not write `adkbox.log`, for example because an outer sandbox blocks it. The result is valid. |
| Accents, arrows or `€` arrive as `?` on Windows        | Windows PowerShell 5.1 piped the script as ASCII. Run `$OutputEncoding = [Text.Encoding]::UTF8` before the pipe, or pass a script file. |
| Replies show garbled characters on Windows              | PowerShell read the output in an old code page. Run `[Console]::OutputEncoding = [Text.Encoding]::UTF8` first. |
| `is not UTF-8 text`                                      | The script or `.env` was saved in another encoding, for example by `>` in Windows PowerShell 5.1. Save it as UTF-8. |
| `CERTIFICATE_VERIFY_FAILED` behind a company proxy       | Gemini calls use the operating system's certificate store. Ask IT to install the proxy's root certificate there, or set `SSL_CERT_FILE` in `.env` to a PEM file that contains it. |
| `OSStatus -26276` on macOS                              | The terminal sandbox blocks the macOS certificate service. Set `SSL_CERT_FILE=/etc/ssl/cert.pem` in `.env`. |
| `uv sync` fails to build `pydantic-monty` on a Windows ARM laptop | That package has no Windows ARM version. Run `uv sync --python cpython-3.13-windows-x86_64` to use x64 Python. |
| `uv sync` gets `403` from `files.pythonhosted.org`       | Your network allows only a company package index. Set `UV_DEFAULT_INDEX` to its URL and run `uv sync`. Do not commit the `uv.lock` changes this makes. |
| `uv` says `filtered by exclude-newer`                     | `uv` takes a new release only after a waiting period (`exclude-newer` in `pyproject.toml`). Use an older version, or wait. A company index that gives no upload times makes `uv` refuse every package. Then set `UV_EXCLUDE_NEWER` to `false` together with `UV_DEFAULT_INDEX`. This turns the waiting period off. |
| `No script on stdin` with usage text                    | The runner was started without a piped script. Ask Copilot to pipe the script (heredoc `<<'PY' … PY` on macOS, a here-string piped with `\|` on Windows). |
| `at most 50 model calls`                                 | The script made too many `ask()` calls. Ask Copilot to split the work across runs. |
| `suspension limit 1000 exceeded`                        | The script made too many file operations. Ask Copilot to name a smaller folder. |
| `429` or `[RESOURCE_EXHAUSTED]`                         | A quota or a spending limit of your key is reached. The `Hint:` line says which one: a quota per minute returns after one minute, and a daily quota returns at midnight Pacific time. You change a spending limit in Google AI Studio. A free key has a small daily quota. A key with active billing has a larger one. |
| `[Mount Error]` with `it contains the secret file`      | A folder in `ADKBOX_EXTRA_MOUNTS` holds a file such as `.env`, `*.pem` or `credentials.json`. Name a source folder without it. |
| `[Unprinted Replies]`                                   | The script failed after it got these replies. They are paid. Copilot should use them instead of asking again. |
| `Permission denied: '/…'`                               | The script used a path outside the readable folders. The `Hint:` line names them. Add your own folder with [`ADKBOX_EXTRA_MOUNTS`](#review-your-own-projects). |
| `[Output Limit Exceeded]`                               | The script printed more than 64 KiB; only the head and tail are shown. Ask Copilot to print a short summary instead. |
| `[Script Timeout]`                                      | The script ran longer than the wall-clock limit (`ADK_SCRIPT_TIMEOUT_SECS` in `.env`, default 600 s). Ask Copilot to make fewer sequential calls, or raise the limit. |
| `[Sandbox Error]` with `failed to spawn`                 | The sandbox program did not start. Check that antivirus software or an outer sandbox does not block it, then run `uv sync` in a normal terminal. |
| `[No Answer] <app>`                                      | That app did not start or failed. The answers of the other apps are complete and paid, so do not ask those apps again. |
| `has a value in the terminal`                           | A setting such as `ADKBOX_ALLOWED_APPS` is set in the terminal. Only `.env` counts. Open a new terminal, or remove the variable. |
| `The process of ADK app … ended before it answered`      | The code of that app stopped its own process. The other apps still work. Run the app alone with `adk web` to find the cause. |
| `blocked its own time limit`                            | The code of that app waited without `await`, so the runner stopped the app. [The guide](./docs/build-an-app.md) shows `asyncio.to_thread`. |
| `[App Skipped] <app>: …`                                | That app failed to load or start. For example, its folder name is not allowed, its `agent.py` raised an error or defines no valid `app` / `root_agent`, or its plugin setup is wrong. The other apps still work. Run the runner with `--check` to see each problem, and fix it with [the guide](./docs/build-an-app.md). |
| `[Configuration Error] ADKBOX_APPS_DIR …`                | The setting names a wrong folder. It must be the full path of the folder that holds your app folders. |
| `[App Cleanup Failed] …`                                | An app raised an error while it shut down, after the script ended. The script's output and exit code are still valid, so do not rerun it. Fix the app's plugin or toolset. |
| You need the ADK logs                                   | ADK and GenAI logs are hidden by default. Start the runner with `ADKBOX_DEBUG=1` in front of the command (for example `ADKBOX_DEBUG=1 .venv/bin/python -m agent_bridge.run_adk_sandbox --apps reviewer …`). In PowerShell, run `$env:ADKBOX_DEBUG = "1"` first. |
| `stopped before it finished its reply` or `returned no text` | The model's reply was cut off or empty. The error shows the start of a reply that was cut off. Ask Copilot to request a shorter answer or split the prompt. |
| `timed out after 120.0s`                                | One `ask()` call took too long. Ask for a shorter answer, or raise `ADK_CALL_TIMEOUT_SECS` in `.env`. An overloaded Gemini can be the cause too: `ADKBOX_DEBUG=1` shows each error that was retried. When it shows none, Gemini did not answer at all: try again later. |

### Gemini Code Assist in VS Code

Gemini Code Assist's agent mode reads [`GEMINI.md`](./GEMINI.md), which imports `@./AGENTS.md`. The setup, prompts and troubleshooting above apply unchanged. Open the repository root, switch Gemini Code Assist chat to agent mode, and use the same "Use adkbox …" prompts.

## Using ADK Box with Antigravity CLI or Gemini CLI

Google [replaced Gemini CLI with Antigravity CLI](https://developers.googleblog.com/an-important-update-transitioning-gemini-cli-to-antigravity-cli/). Gemini CLI still works with a company license or a paid API key. Run `agy` or `gemini` from the repository root, and use the same "Use adkbox …" prompts. Both read `AGENTS.md`. Their sandbox settings are in [`docs/outer-sandbox.md`](./docs/outer-sandbox.md).

---

## Project Structure & Architecture

The codebase applies a **lean, flat blend of Hexagonal (Ports & Adapters), Clean/Onion Architecture, and Tactical DDD**—strictly avoiding deep Java-style folder trees, DI frameworks, or redundant mapper ceremony:

```text
.
├── .github/                        # VS Code GitHub Copilot customizations (usage & development)
│   ├── copilot-instructions.md     # Always-on repo-wide baseline linking AGENTS.md
│   ├── instructions/               # Path-scoped rules (adk_apps, agent_bridge/src, tests/docs)
│   ├── skills/                     # On-demand skills, plus /adkbox-review, /adkbox-new-app, /adkbox-verify
│   ├── agents/                     # Custom agents (adkbox-runner, adkbox-developer)
│   ├── hooks/                      # Shows the project records to Copilot while it works
│   ├── pull_request_template.md    # Asks for the decisions in a change
│   └── workflows/                  # CI on macOS, Windows & Linux; records check; setup for Copilot's cloud agent
├── .claude/                        # Claude Code hooks
├── AGENTS.md                       # Canonical Sandbox Mode & architecture rules (Copilot & Gemini)
├── CLAUDE.md                       # Claude Code guidance: commands, run flow, test & sync rules
├── GEMINI.md                       # Imports @./AGENTS.md for zero-drift Gemini support
├── README.md                       # First-time user quickstart & reference guide
├── pyproject.toml                  # uv + hatchling + ruff + pyrefly + pytest configuration
├── .env.example                    # Environment variable template
├── adk_apps/                       # Bounded Context 1: Standalone Google ADK Applications
│   ├── reviewer/agent.py           # Code reviewer ADK App (zero bridge/monty imports)
│   └── architect/agent.py          # Software architect ADK App (zero bridge/monty imports)
├── agent_bridge/                   # Bounded Context 2: Flat Hexagonal sandbox bridge
│   ├── domain.py                   # Pure frozen Value Objects & mount/quota invariants
│   ├── ports.py                    # Structural `typing.Protocol` ports (AgentGatewayPort, CodeSandboxPort)
│   ├── application.py              # Use case and the limits on model calls (no stdio/SDKs)
│   ├── monty_adapter.py            # Driven pydantic-monty adapter + dynamic `.pyi` stub builder
│   ├── process_adapter.py          # Finds the apps, and starts one process for each named app
│   ├── app_worker.py               # The process of one app: loads it and answers the runner
│   ├── adk_adapter.py              # Driven Google ADK adapter: loads an app, runs InMemoryRunner
│   └── run_adk_sandbox.py          # Pure Composition Root & CLI entrypoint (.env, allowed apps, log)
├── src/                            # Bounded Context 3: Reference Hexagonal + DDD Billing Slice (/src)
│   ├── domain.py                   # Money, InvoiceLine, Invoice Value Objects & aggregate
│   ├── ports.py                    # InvoiceRepositoryPort Protocol
│   ├── service.py                  # SplitInvoiceUseCase (intentional edge-case review target)
│   └── adapters.py                 # InMemoryInvoiceRepository adapter
├── recipes/
│   └── review.py                   # Ready-made sandbox script: reviews files, folders or a diff
├── evals/                          # Counts how many known bugs the reviewer finds (uses the real model)
├── tests/
│   ├── test_sandbox_bridge.py      # Offline AST boundary, DDD invariant, FakeAgentGateway & live tests
│   ├── test_allowed_apps.py        # Which apps may run, what each one may know, and broken apps
│   ├── conftest.py                 # Keeps your own folders and settings out of all tests
│   ├── test_review_script.py       # Runs recipes/review.py and the personal skill, offline
│   └── test_review_quality.py      # Checks the counting in evals/, offline
└── docs/
    ├── build-an-app.md             # How to build an app: files, template, rules and check
    ├── outer-sandbox.md            # Optional sandbox settings of VS Code, Antigravity CLI and Gemini CLI
    ├── personal-skill/             # Template of the skill that you install for all your projects
    └── project-records/            # Vision, hard rules, architecture, story, decisions & lessons
```

All inward dependency rules (`adapters -> application/service -> ports -> domain`, plus zero coupling from `adk_apps/` to `agent_bridge/` or `src/`) are mechanically enforced by AST tests in [`tests/test_sandbox_bridge.py`](./tests/test_sandbox_bridge.py).

---

## Extending the Project

### Build Your Own Apps

**[`docs/build-an-app.md`](./docs/build-an-app.md) explains it step by step**, for people and for coding agents: the files, a template to copy, the rules, a check, a model of Azure OpenAI, and how to use a normal Python program. In VS Code Copilot Chat, start with `/adkbox-new-app`.

This repository is public, so keep a company app in a folder of your own, for example in a repository in Azure DevOps. Name that folder in `.env`, without quotes:

```env
ADKBOX_APPS_DIR=C:\work\company-agents\apps
```

Without this setting, the runner uses only `adk_apps/`. With it, the runner uses both folders, and an own app replaces the app with the same name. The code of an app runs on your computer with your rights, so name only a folder that you trust.

**Allow each app.** When this list exists, only its apps may run. After `=`, name the variables that an app may read, never the key itself. [Section 1 of the guide](./docs/build-an-app.md#1-choose-the-folder) has the rules:

```env
ADKBOX_ALLOWED_APPS=reviewer=GOOGLE_API_KEY;stock_checker=AZURE_OPENAI_API_KEY,AZURE_OPENAI_ENDPOINT
```

- **Check each change of `.env`.** Copilot is told never to change this file, but ADK Box cannot prevent it. A value from the terminal does not count: when it differs from the file, the run stops.
- **A process of its own is not a full sandbox.** It hides the keys of your other apps. The code of an app can still read your files.
- **See what ran.** Each call adds one line to `adkbox.log` in this folder: time, app, duration and result. The log never holds a question, an answer or a key. Delete it when you like.

Check all apps at any time. This calls no model and costs nothing. On macOS, use `.venv/bin/python`:

```powershell
.venv\Scripts\python.exe -m agent_bridge.run_adk_sandbox --check
```

### Review Your Own Projects

**Your changes, in any project.** Install the personal skill once, from the folder of this repository. Your coding agent can then review the changes of the project that you have open. This needs no setting in `.env`.

macOS:

```bash
mkdir -p "$HOME/.copilot/skills/adkbox"
skill="$(cat docs/personal-skill/SKILL.md)"
printf '%s\n' "${skill//<ADKBOX>/$PWD}" > "$HOME/.copilot/skills/adkbox/SKILL.md"
```

Windows (PowerShell):

```powershell
New-Item -ItemType Directory -Force "$HOME\.copilot\skills\adkbox" | Out-Null
$skill = [IO.File]::ReadAllText("$PWD\docs\personal-skill\SKILL.md").Replace("<ADKBOX>", "$PWD")
[IO.File]::WriteAllText("$HOME\.copilot\skills\adkbox\SKILL.md", $skill)
```

For Claude Code, use `.claude` instead of `.copilot`. For Antigravity CLI or Gemini CLI, use `.gemini`. Then open your project and ask: *"Use adkbox to review my changes."* Before a pull request, ask: *"Use adkbox to review my branch."* The installed skill is a copy. Run the command again when you move this repository, or when `docs/personal-skill/SKILL.md` changes.

**Whole files and folders.** By default, a script can read only the sample code in `/src`. Name the source folders of your own projects in `.env`, without quotes:

```env
ADKBOX_EXTRA_MOUNTS=/shop=C:\work\shop\src;/api=C:\work\api\src
```

On macOS, write for example `/shop=/Users/me/work/shop/src`. In a `.env` file, a space before `#` starts a comment. When a folder name contains them, put the whole value in single quotes: `'/shop=C:\work\shop #2\src'`. Without the quotes, the runner could read a different folder. Then ask Copilot: *"Use adkbox to review `/shop/orders.py`."* Scripts can read these folders, but never change them.

- **Choose a source folder, not a whole project.** The runner refuses a folder that contains a file with the name of a secret file, at any depth: `.env` and `.env.*`, private keys such as `*.pem` and `id_rsa`, and login files such as `.npmrc` and `credentials.json`. Templates such as `.env.example` and the public certificate file `cacert.pem` are allowed. The runner checks names, not content, and it does not check a diff that you pipe in. The review script `recipes/review.py` also hides keys and tokens with a known form, such as those of Azure DevOps, Azure, GitHub and Google. It cannot recognize a normal password.
- **Your code goes to Google.** A script sends the text that it passes to `ask()` to the Gemini API. With a free key, Google can use this text to improve its products, and people can read it. Different rules apply to a key with active billing, and to users in the European Economic Area, Switzerland and the United Kingdom. Read [Google's terms](https://aistudio.google.com/docs/terms) before you send confidential code.

To make a folder of this repository readable for everybody, append disjoint `(relative_host_dir, virtual_posix_path)` pairs (for example, `("tests", "/tests")`) to `DEFAULT_READ_ONLY_MOUNTS` in [`agent_bridge/run_adk_sandbox.py`](./agent_bridge/run_adk_sandbox.py). Never mount the repository root (`.`). The same rule for secret files applies.

---

## Quality Gates & Useful Commands

Run `git config core.hooksPath docs/project-records/tools` once in each new clone. Git then checks the project records before each commit.

| Command                          | Purpose                                                                                                                                 |
| :------------------------------- | :-------------------------------------------------------------------------------------------------------------------------------------- |
| `uv run ruff check .`          | Lint all Python files (rules are in `pyproject.toml`) |
| `uv run ruff format --check .` | Verify consistent code formatting                                                                                                       |
| `uv run pyrefly check`         | Run static type-checking (`Python 3.12+` compatibility)                                                                               |
| `uv run pytest -W error`         | Run all offline tests treating warnings as errors                                                                                       |
| `uv run pytest -m live`        | Run the live end-to-end Gemini tests (needs `GOOGLE_API_KEY`, uses its quota)                                                           |
| `uv run python -m evals.review_quality` | Count the known bugs that `reviewer` finds in `evals/samples`. Run it before and after a change of the instruction or the model (one model call) |
| `python3 docs/project-records/tools/records.py check` | Check the project records (Windows: `python`) |
| `.venv/bin/python -m agent_bridge.run_adk_sandbox --check` | List all apps with their models and problems, and the apps that are not allowed, without a model call (Windows: `.venv\Scripts\python.exe`) |
| `uv run adk web adk_apps`      | Start standalone Google ADK Developer Web UI                                                                                            |

---

## Troubleshooting & FAQ

* **Why run `.venv/bin/python -m agent_bridge.run_adk_sandbox` instead of `uv run ...` in Sandbox Mode?**
  Outer IDE/CLI sandboxes restrict network access (blocking `pypi.org`) and certain user cache directories. Invoking the virtual environment's Python binary directly avoids `uv` resolution checks inside restricted sandboxes; install or update packages with `uv sync` / `uv add` from a normal unsandboxed terminal.
* **What do the sandbox runner exit codes mean?**
  * `0` — Script type-checked and executed cleanly.
  * `1` — Sandbox runtime error (e.g., blocked path outside the readable folders, memory/CPU/output cap exceeded, wall-clock timeout, or upstream ADK error). With `--check`: at least one app has a problem.
  * `2` — Pre-execution validation failure (empty `stdin`, no piped script, a wrong script path, a script or `.env` that is not UTF-8, `ty` static type-check failure, Python syntax error, a question that is not UTF-8, an app that is not allowed, a wrong setting in `.env`, such as an `ADKBOX_APPS_DIR` folder without an app, a mount directory that is missing or cannot be read, or a mount that is not allowed, such as one that contains a secret file).
* **Why can't I `import httpx` or use `async with` inside a piped sandbox script?**
  `pydantic-monty` is a minimal Rust Python interpreter designed for safe orchestration. Use its built-in stdlib modules (`asyncio` (`gather`, `sleep`), `pathlib`, `json`, `re`, `csv`, `collections`, `dataclasses`, `itertools`, `functools`, `math`) inside piped scripts, and place rich third-party tools or SDK integrations in the tools of an app, which run on the host. [The guide for apps](./docs/build-an-app.md) shows how.
