# ADK Box (`adkbox`)

Run multiple standalone **Google ADK** agent applications locally—and let **VS Code GitHub Copilot** or **Gemini CLI / Gemini Code Assist** orchestrate them concurrently inside a type-checked Rust sandbox (`pydantic-monty`) with **zero MCP servers, zero A2A servers, and zero HTTP bridge processes**.

---

## Why This Project Exists

AI coding agents often waste context tokens and latency passing large intermediate payloads across multiple tool calls or background protocol servers. This repository gives you **two complementary ways** to use the exact same Google ADK agents from day one on **macOS** and **Windows**:

1. **Mode A — Standalone Google ADK (`adk_apps/`):** Develop, debug, and run each ADK app independently with standard ADK commands (`adk web`, `adk run`, `adk api_server`), full toolsets, sub-agents, workflow graphs, and `App`-level plugins.
2. **Mode B — Sandbox Mode (`agent_bridge/`):** Copilot and Gemini pipe a short Python script into a local sandboxed runner. Inside the sandbox, the script can read `/src` and the folders you add, read-only, fan out parallel calls across multiple ADK apps (`await asyncio.gather(...)`), chain/filter outputs in Python, and `print(...)` only the distilled answer back into chat context—while `GOOGLE_API_KEY` never enters the sandbox worker.

```text
Mode A (Standalone ADK)
  Terminal -> uv run adk web adk_apps
           -> uv run adk run adk_apps/reviewer

Mode B (Sandbox Mode for Copilot & Gemini)
  Copilot (AGENTS.md + .github/) / Gemini (GEMINI.md)
    │ pipes short Python script via stdin
    ▼
  agent_bridge/run_adk_sandbox.py  (Host Composition Root — holds GOOGLE_API_KEY)
    ├── Inner Sandbox: pydantic-monty Rust worker
    │     • Static type-check (`ty`) before execution
    │     • 32 MB RAM, 5s CPU, 100 recursion, 100 suspensions, 64 KiB output cap,
    │       600 s wall-clock limit per script
    │     • Read-only `/src` and the folders you add (`cap_std` traversal-proof);
    │       NO env, NO network
    └── Host RPC: await reviewer.ask(...) / await architect.ask(...)
          • Google ADK InMemoryRunner -> generativelanguage.googleapis.com
```

---

## Prerequisites

* **Python `3.13`** (supports Python `>=3.12`)
* **[`uv`](https://docs.astral.sh/uv/)** package and environment manager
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

`.env.example` also lists the optional settings: parallel calls, seconds per call, seconds per script, and [folders of your own projects](#review-your-own-projects). To give one app its own model, set `ADK_MODEL` in `adk_apps/<app>/.env`; it wins over the shared value. Keep `ADK_MODEL` in the shared `.env` too. Without it, `adk web` can give one app's model to other apps, because ADK loads each app's `.env` into the shared environment.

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

Pipe a short Python script that reads `/src/service.py` inside `pydantic-monty`, fans out to `reviewer` and `architect` concurrently, chains the review into a fix plan, and prints only the final summary:

**macOS (zsh/bash):**

```bash
.venv/bin/python -m agent_bridge.run_adk_sandbox <<'PY'
import asyncio
from pathlib import Path
from adk import architect, reviewer

code_text = Path("/src/service.py").read_text()
review, status = await asyncio.gather(
    reviewer.ask(f"List bugs in 1 line:\n{code_text}"),
    architect.ask("Reply with only the word READY."),
)
plan = await architect.ask(f"Propose a 1-sentence domain-layer fix for: {review}")
print(f"{status.strip()} | {plan.strip()}")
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
review, status = await asyncio.gather(
    reviewer.ask(f"List bugs in 1 line:\n{code_text}"),
    architect.ask("Reply with only the word READY."),
)
plan = await architect.ask(f"Propose a 1-sentence domain-layer fix for: {review}")
print(f"{status.strip()} | {plan.strip()}")
'@ | .venv\Scripts\python.exe -m agent_bridge.run_adk_sandbox
```

Keep the first line. Windows PowerShell 5.1 pipes ASCII by default and turns every other character of your script into `?`, with no error.

**Any system, from a file:** save the script as a UTF-8 `.py` file and pass its path, for example `.venv/bin/python -m agent_bridge.run_adk_sandbox review.py`.

Once `.env` is configured, you can also run the automated live Gemini integration tests. They use the quota of your key:

```bash
uv run pytest -m live
```

---

## Using ADK Box in VS Code (GitHub Copilot)

In VS Code you don't run the sandbox commands yourself. You ask Copilot in chat, and Copilot writes a short Python script and runs it through the ADK Box runner in the integrated terminal.

### How it works

1. You ask Copilot something like *"Use adkbox to review `/src/service.py`."*
2. Copilot reads [`AGENTS.md`](./AGENTS.md), which tells it how to call the runner and which ADK apps exist.
3. Copilot writes a Python script and runs it in the terminal, e.g. `.venv/bin/python -m agent_bridge.run_adk_sandbox <<'PY' … PY`.
4. The script runs inside the sandbox, calls `reviewer` / `architect`, and prints only the final answer.
5. Copilot reads that output and answers you in chat.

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

- Copilot proposes a terminal command starting with `.venv/bin/python -m agent_bridge.run_adk_sandbox` (Windows: `.venv\Scripts\python.exe -m agent_bridge.run_adk_sandbox`).
- After you click **Allow**, the terminal prints `READY`, and Copilot confirms in chat.
- In the response's references list, `AGENTS.md` appears as a used instruction file.

### Approving the terminal command

By default Copilot asks before every terminal command. You have two options:

* **Click Allow each time.** This is the safest option, because you see every script before it runs.
* **Auto-approve only the ADK Box runner.** Add this to your **user** `settings.json`. Copilot sessions do not read this rule from the workspace `.vscode/settings.json`:

  ```jsonc
  {
    "chat.tools.terminal.autoApprove": {
      // macOS / Linux
      "/^\\.venv/bin/python -m agent_bridge\\.run_adk_sandbox\\b/": true,
      // Windows (PowerShell)
      "/^\\.venv\\\\Scripts\\\\python\\.exe -m agent_bridge\\.run_adk_sandbox\\b/": true
    }
  }
  ```

  VS Code checks each sub-command separately, so anything chained with `&&`, `;` or `|` still asks for approval. Keep the `^` at the start of each rule. Without it, a harmful command that only mentions the runner is approved too.

  On Windows, VS Code always asks when a command sets a variable, and the documented pipe sets `$OutputEncoding`. To use the rule there, tell Copilot to save the script as a UTF-8 `.py` file and pass its path. If VS Code still prompts, just click **Allow**. Approving this runner is relatively low-risk because the script runs inside the sandbox: no environment variables, no network, read-only access to `/src` and the folders you add, and CPU, memory and output limits. **Never** auto-approve everything (`"/.*/": true`).

### Built-in Copilot Agents & Skills (`.github/`)

This repository ships ready-to-use VS Code GitHub Copilot customizations for both **running** and **developing** ADK Box. Inspect or manage them anytime via Command Palette → **Chat: Open Customizations**.

* **Custom Agents (Agent Picker):**
  * **`adkbox-runner`** — Read-only + terminal-execute specialist that orchestrates `reviewer` and `architect` in Sandbox Mode without editing workspace files.
  * **`adkbox-developer`** — Full engineering specialist for scaffolding new `adk_apps/*`, evolving `agent_bridge/` / `src/`, writing offline tests, and running the quality gates.
* **Skills you start yourself (type `/` in Copilot Chat):**
  * `/adkbox-review` — Run `reviewer` and `architect` in parallel on code in `/src` or in a folder you added, and chain a minimal fix plan.
  * `/adkbox-new-app` — Scaffold, register in `AGENTS.md`, and verify a new standalone Google ADK app.
  * `/adkbox-verify` — Run Ruff, Pyrefly, `pytest -W error`, CLI smoke checks, ADK `AgentLoader`, the JSON settings blocks in `docs/outer-sandbox.md`, and the project records check.
* **On-Demand Skills (loaded automatically or via `/<skill-name>`):**
  * [`adkbox-sandbox-orchestration`](./.github/skills/adkbox-sandbox-orchestration/SKILL.md) — Sandbox script recipes, `pydantic-monty` rules, exit-code recovery, and untrusted-output safety.
  * [`adkbox-app-and-bridge-dev`](./.github/skills/adkbox-app-and-bridge-dev/SKILL.md) — App scaffolding templates, flat Hexagonal import rules, mount safety, and verification workflows.
* **Project-Records Skills (`.github/skills/`):** `record-decision`, `record-problem`, and `audit-records` write and check the files in [`docs/project-records/`](./docs/project-records/README.md).
* **Always-On & Path-Scoped Instructions:**
  * [`.github/copilot-instructions.md`](./.github/copilot-instructions.md) — Repo-wide baseline linking canonical `AGENTS.md`.
  * `.github/instructions/*.instructions.md` — Auto-applied rules scoped to `adk_apps/**`, `agent_bridge/**`, `src/**`, `tests/**`, and `docs/**`.

### Example prompts

* *"Use adkbox to run the `reviewer` app on `/src/service.py` and list edge cases and missing domain invariants."*
* *"Use adkbox to run `reviewer` and `architect` in parallel on `/src/domain.py` and `/src/service.py`, then propose a minimal fix."*
* *"Use adkbox: ask `reviewer` for bugs in `/src/service.py`, pass its answer to `architect` for a 3-step refactoring plan, and print only the plan."*

**Tips:**

* Say **"adkbox"** or name the app (`reviewer`, `architect`). Otherwise Copilot may just review the file itself.
* Ask for *"print only the final summary"* to keep the chat short. That is the point of Sandbox Mode.
* `session_id` only lasts for one script run. Each run starts fresh, so put follow-up questions in the same script.
* Sessions in `adk web` (Mode A) and Sandbox Mode (Mode B) are separate. A chat in the web UI is not visible to `ask()`.

### What a good run looks like

```text
$ .venv/bin/python -m agent_bridge.run_adk_sandbox <<'PY'
from pathlib import Path
from adk import reviewer

code_text = Path("/src/service.py").read_text()
print(await reviewer.ask(f"List edge cases in 3 bullets:\n{code_text}"))
PY
- participants <= 0 raises ZeroDivisionError or yields a negative share
- ...
```

Exit codes Copilot will see:

* `0`: success.
* `2`: Copilot's script failed validation or the type check. This is normal; Copilot should fix the script and rerun it. For `[Mount Error]` or `[Configuration Error]`, fix the mount or the setting in `.env` yourself.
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
| Exit code `2` with `[TypeCheck Error]`              | Copilot passed wrong types. Ask it to *"fix the script and rerun"*.                                                                                                                   |
| Accents, arrows or `€` arrive as `?` on Windows        | Windows PowerShell 5.1 piped the script as ASCII. Run `$OutputEncoding = [Text.Encoding]::UTF8` before the pipe, or pass a script file. |
| Replies show garbled characters on Windows              | PowerShell read the output in an old code page. Run `[Console]::OutputEncoding = [Text.Encoding]::UTF8` first. |
| `is not UTF-8 text`                                      | The script or `.env` was saved in another encoding, for example by `>` in Windows PowerShell 5.1. Save it as UTF-8. |
| `CERTIFICATE_VERIFY_FAILED` behind a company proxy       | Gemini calls use the operating system's certificate store. Ask IT to install the proxy's root certificate there, or set `SSL_CERT_FILE` in `.env` to a PEM file that contains it. |
| `OSStatus -26276` on macOS                              | The terminal sandbox blocks the macOS certificate service. Set `SSL_CERT_FILE=/etc/ssl/cert.pem` in `.env`. |
| `uv sync` fails to build `pydantic-monty` on a Windows ARM laptop | That package has no Windows ARM version. Run `uv sync --python cpython-3.13-windows-x86_64` to use x64 Python. |
| `uv sync` gets `403` from `files.pythonhosted.org`       | Your network allows only a company package index. Set `UV_DEFAULT_INDEX` to its URL and run `uv sync`. Do not commit the `uv.lock` changes this makes. |
| `No script on stdin` with usage text                    | The runner was started without a piped script. Ask Copilot to pipe the script (heredoc `<<'PY' … PY` on macOS, a here-string piped with `\|` on Windows). |
| `suspension limit 100 exceeded`                         | The script made too many `ask()` calls or file operations. A call costs one suspension, or two inside `asyncio.gather`. Each file operation costs one. Ask Copilot to make at most 45 parallel calls or split the work across runs. |
| `Permission denied: '/…'`                               | The script used a path outside the readable folders. The `Hint:` line names them. Add your own folder with [`ADKBOX_EXTRA_MOUNTS`](#review-your-own-projects). |
| `[Output Limit Exceeded]`                               | The script printed more than 64 KiB; only the head and tail are shown. Ask Copilot to print a short summary instead. |
| `[Script Timeout]`                                      | The script ran longer than the wall-clock limit (`ADK_SCRIPT_TIMEOUT_SECS` in `.env`, default 600 s). Ask Copilot to make fewer sequential calls, or raise the limit. |
| `[Sandbox Error]` with `failed to spawn`                 | The sandbox program did not start. Check that antivirus software or an outer sandbox does not block it, then run `uv sync` in a normal terminal. |
| `[App Skipped] <app>: …`                                | That app failed to load or start: its `agent.py` raised an error, defines no valid `app` / `root_agent`, or has a wrong plugin setup. The other apps still work. Fix the app, then check it with `uv run adk run adk_apps/<app>`. |
| `[App Cleanup Failed] …`                                | An app raised an error while it shut down, after the script ended. The script's output and exit code are still valid, so do not rerun it. Fix the app's plugin or toolset. |
| You need the full ADK logs                              | ADK and GenAI logs are hidden by default. Start the runner with `ADKBOX_DEBUG=1` in front of the command (for example `ADKBOX_DEBUG=1 .venv/bin/python -m agent_bridge.run_adk_sandbox`). In PowerShell, run `$env:ADKBOX_DEBUG = "1"` first. |
| `stopped before it finished its reply` or `returned no text` | The model's reply was cut off or empty. Ask Copilot to request a shorter answer or split the prompt. |
| `timed out after 120.0s`                                | One `ask()` call took too long. Ask for a shorter answer, or raise `ADK_CALL_TIMEOUT_SECS` in `.env`. |

### Gemini Code Assist in VS Code

Gemini Code Assist's agent mode reads [`GEMINI.md`](./GEMINI.md), which imports `@./AGENTS.md`. The setup, prompts and troubleshooting above apply unchanged. Open the repository root, switch Gemini Code Assist chat to agent mode, and use the same "Use adkbox …" prompts.

## Using ADK Box with Gemini CLI

Run `gemini` from the repository root. Run `/memory show` to confirm the `AGENTS.md` instructions are loaded, then use the same "Use adkbox …" prompts. Enable Gemini CLI's own sandbox with the settings in [`docs/outer-sandbox.md`](./docs/outer-sandbox.md).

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
│   ├── application.py              # RunSandboxScriptUseCase (pure orchestration, no stdio/SDKs)
│   ├── adk_adapter.py              # Driven Google ADK auto-discovery + InMemoryRunner adapter
│   ├── monty_adapter.py            # Driven pydantic-monty adapter + dynamic `.pyi` stub builder
│   └── run_adk_sandbox.py          # Pure Composition Root & CLI entrypoint (UTF-8 stdio, .env)
├── src/                            # Bounded Context 3: Reference Hexagonal + DDD Billing Slice (/src)
│   ├── domain.py                   # Money, InvoiceLine, Invoice Value Objects & aggregate
│   ├── ports.py                    # InvoiceRepositoryPort Protocol
│   ├── service.py                  # SplitInvoiceUseCase (intentional edge-case review target)
│   └── adapters.py                 # InMemoryInvoiceRepository adapter
├── tests/
│   └── test_sandbox_bridge.py      # Offline AST boundary, DDD invariant, FakeAgentGateway & live tests
└── docs/
    ├── outer-sandbox.md            # Optional VS Code & Gemini CLI sandbox settings
    └── project-records/            # Vision, hard rules, architecture, story, decisions & lessons
```

All inward dependency rules (`adapters -> application/service -> ports -> domain`, plus zero coupling from `adk_apps/` to `agent_bridge/` or `src/`) are mechanically enforced by AST tests in [`tests/test_sandbox_bridge.py`](./tests/test_sandbox_bridge.py).

---

## Extending the Project

### Add a New Standalone ADK App (3 Steps — Zero Bridge Boilerplate)

1. Create `adk_apps/<new_app>/__init__.py` (`from . import agent`) and `adk_apps/<new_app>/agent.py` exposing `build_root_agent`, `build_app`, `root_agent`, and `app = App(name="<new_app>", root_agent=root_agent)` (or run `/adkbox-new-app` in VS Code Copilot Chat).
   * Use a valid non-keyword Python identifier starting with a letter for `<new_app>` (letters, digits, underscores—no hyphens, not `user`) matching `app.name`.
   * Use relative imports (`from . import tools`) inside `adk_apps/<new_app>/`.
2. Add one line documenting `await <new_app>.ask(...)` to [`AGENTS.md`](./AGENTS.md). `agent_bridge` auto-discovers the new app and generates its `.pyi` type stub automatically!
3. Run `uv run ruff check . && uv run ruff format --check . && uv run pyrefly check && uv run pytest -W error`.

### Review Your Own Projects

By default, a script can read only the sample code in `/src`. Name the source folders of your own projects in `.env`, without quotes:

```env
ADKBOX_EXTRA_MOUNTS=/shop=C:\work\shop\src;/api=C:\work\api\src
```

On macOS, write for example `/shop=/Users/me/work/shop/src`. In a `.env` file, a space before `#` starts a comment. When a folder name contains them, put the whole value in single quotes: `'/shop=C:\work\shop #2\src'`. Without the quotes, the runner could read a different folder. Then ask Copilot: *"Use adkbox to review `/shop/orders.py`."* Scripts can read these folders, but never change them.

- **Choose a source folder, not a whole project.** The runner refuses a folder that contains a `.env` or `.env.*` file at any depth (templates such as `.env.example` are allowed). It does not detect other secret files, such as `*.pem`.
- **Your code goes to Google.** A script sends the text that it passes to `ask()` to the Gemini API. With a free key, Google can use this text to improve its products, and people can read it. Different rules apply to a key with active billing, and to users in the European Economic Area, Switzerland and the United Kingdom. Read [Google's terms](https://aistudio.google.com/docs/terms) before you send confidential code.

To make a folder of this repository readable for everybody, append disjoint `(relative_host_dir, virtual_posix_path)` pairs (for example, `("tests", "/tests")`) to `DEFAULT_READ_ONLY_MOUNTS` in [`agent_bridge/run_adk_sandbox.py`](./agent_bridge/run_adk_sandbox.py). Never mount the repository root (`.`). The same rule for `.env` files applies.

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
| `python3 docs/project-records/tools/records.py check` | Check the project records (Windows: `python`) |
| `uv run adk web adk_apps`      | Start standalone Google ADK Developer Web UI                                                                                            |

---

## Troubleshooting & FAQ

* **Why run `.venv/bin/python -m agent_bridge.run_adk_sandbox` instead of `uv run ...` in Sandbox Mode?**
  Outer IDE/CLI sandboxes restrict network access (blocking `pypi.org`) and certain user cache directories. Invoking the virtual environment's Python binary directly avoids `uv` resolution checks inside restricted sandboxes; install or update packages with `uv sync` / `uv add` from a normal unsandboxed terminal.
* **What do the sandbox runner exit codes mean?**
  * `0` — Script type-checked and executed cleanly.
  * `1` — Sandbox runtime error (e.g., blocked path outside the readable folders, memory/CPU/output cap exceeded, wall-clock timeout, or upstream ADK error).
  * `2` — Pre-execution validation failure (empty `stdin`, no piped script, a wrong script path, a script or `.env` that is not UTF-8, `ty` static type-check failure, Python syntax error, a malformed setting in `.env`, a mount directory that is missing or cannot be read, or a mount that is not allowed, such as one that contains a `.env` file).
* **Why can't I `import httpx` or use `async with` inside a piped sandbox script?**
  `pydantic-monty` is a minimal Rust Python interpreter designed for safe orchestration. Use its built-in stdlib modules (`asyncio` (`gather`, `sleep`), `pathlib`, `json`, `re`, `csv`, `collections`, `dataclasses`, `itertools`, `functools`, `math`) inside piped scripts, and place rich third-party tools or SDK integrations inside standalone `adk_apps/<app>/` tools on the host.
