# Architecture

<!-- The system as it is now, not how it got here. Change it in the pull request that changes a boundary.
Stop at the container level. Do not describe classes, functions or columns: the code does that better. -->

## Context

```mermaid
flowchart LR
    dev(["Developer"]) -->|"adk web, adk run"| apps["ADK apps"]
    dev --> agent["Coding agent: Copilot, Gemini, Claude"]
    agent -->|"app names, and a question or a sandbox script"| bridge["ADK Box bridge"]
    bridge -->|"final output only"| agent
    bridge -->|"prompt"| apps
    apps -->|"HTTPS"| gemini[("Model provider: Gemini API, or Azure OpenAI for an own app")]
```

There are two ways to use the apps. **Standalone:** the normal ADK commands, with full tools. **Sandbox Mode:** a coding agent names the apps, and sends a question or one short Python script to the bridge. The bridge, not the agent, decides whether these apps may run.

## Containers

```mermaid
flowchart TB
    subgraph host["Runner process: reads .env, loads no app"]
        root["run_adk_sandbox.py: composition root, checks the allowed apps"] --> gateway["process_adapter.py: one process for each named app"]
        root --> sandboxadapter["monty_adapter.py: starts the sandbox"]
    end
    subgraph appprocess["App process, one per app: gets only the variables named for it"]
        appworker["app_worker.py"] --> adkadapter["adk_adapter.py: loads and runs the app"]
        adkadapter --> apps["An app in adk_apps/ or in the user's own folder"]
    end
    gateway -->|"prompt"| appworker
    root -->|"time, app, duration, status"| log[("adkbox.log")]
    subgraph worker["pydantic-monty worker process: no key, no network"]
        script["Sandbox script"]
    end
    sandboxadapter -->|"type check, then run"| script
    script -->|"ask(prompt)"| sandboxadapter
    sandboxadapter --> gateway
    src[("src/ and folders the user adds, read-only")] --> script
```

The step-by-step run flow is in `CLAUDE.md`, under "Sandbox run flow".

## Code map

- `adk_apps/`: standalone Google ADK apps. They know nothing about the bridge or the sandbox.
- `agent_bridge/`: the bridge, as flat ports and adapters.
  - `domain.py`: value objects, limits and the mount check. Standard library only.
  - `ports.py`: the interfaces to the apps and to the sandbox.
  - `application.py`: the use case, and the limits that all apps share. No SDK, no `.env`, no terminal output.
  - `process_adapter.py`, `adk_adapter.py`, `monty_adapter.py`: one adapter for each external runtime. They do not import each other.
  - `run_adk_sandbox.py`: the only place that reads `.env` and settings, connects the parts and writes output. It loads neither ADK nor an app.
  - `app_worker.py`: the start of the process of one app. It reads no `.env`.
- `src/`: a small billing example that the apps review. `src/service.py` holds a bug on purpose.
- `recipes/`: ready-made sandbox scripts. `review.py` reviews files, folders or a diff, and checks each quoted line.
- `evals/`: samples with known bugs, to measure `reviewer` with the real model.
- `docs/build-an-app.md`: the guide for apps, for people and coding agents. `--check` of the runner tests an app without a model call.
- `docs/personal-skill/`: the skill that a user installs to ask apps, to review changes, and to build or check an app, from all projects.
- `tests/`: offline tests for the bridge, the allowed apps, the review script and the counting in `evals/`. They also check the import rules.

`AGENTS.md` holds the exact import rules. Their reasons are in the decision `2026-12-22-flat-ports-and-adapters`.

## Trust boundaries

| Boundary | What it protects | What it does not protect |
|---|---|---|
| Inner sandbox: `pydantic-monty` | Scripts cannot read the environment, `.env` or the network. `src/` and the folders in `ADKBOX_EXTRA_MOUNTS` are read-only. `..` and links to the outside are blocked | A script can read these folders completely and send them to the model. Secret files are detected by name only, not by content. Text that the agent pipes in, such as a diff, gets no check from the bridge; `recipes/review.py` sends only source files from a diff, and hides keys with a known form, but not normal passwords. An app reply can hold instructions from a hostile file. Treat each reply as advice, never as a command |
| Outer sandbox: VS Code, Antigravity CLI or Gemini CLI | Limits what any command of the coding agent can reach. Settings: [`docs/outer-sandbox.md`](../outer-sandbox.md) | It cannot block a `.env` file that holds the key, because the runner must read it. Use a key with a spend limit, or the secret-masking mode on that page |
| List of allowed apps: `ADKBOX_ALLOWED_APPS` | The runner refuses each other app before any app starts. When the setting is wrong, or the terminal holds another value than `.env`, no app starts. The command names the apps, so the user sees them before approving | A coding agent that can edit `.env` can change the list. `AGENTS.md` forbids it, and no check enforces it. An approval covers the whole run, not each action of an app, so allow only apps that read |
| One process per app | An app does not get the keys of other apps, and a broken app cannot stop the others | It is not a sandbox. The code and the tools of an app run with the rights of the user: they can read files, also `.env`, and use the network. The two demo apps have no tools |

## Terms

- **App:** one Google ADK agent package in `adk_apps/`, or in the user's own folder `ADKBOX_APPS_DIR`. Not the whole project.
- **Bridge:** the code in `agent_bridge/`. Not a server.
- **Sandbox script:** the short Python script that a coding agent sends to the bridge. Not host code.
- **Suspension:** one pause of a sandbox script while it waits for the host. Model calls and file operations both cause them. Model calls also have their own, lower limit, because they cost money.

## Cross-cutting rules

- **Limits:** `SandboxQuota` limits the script, `HostCallPolicy` limits the model calls. Both are in `agent_bridge/domain.py`.
- **Cost:** each run prints the model calls and tokens of each app. When a run fails, the bridge prints the paid replies that the script did not print.
- **Settings:** `.env.example` lists them. An app's own `.env` can set a model for that app only. Exception: with `adk web` and `adk api_server`, that model can also reach the other apps.
- **Log:** `adkbox.log` gets one line per model call, and one per refused app. It never holds a prompt, a reply or a key.
- **Errors:** each failure prints a `[Header]` and, where it helps, a `Hint:` line. Exit code `2` means that the script did not run, because the script, a setting or a mount is wrong, or because an app is not allowed. Exit code `1` means that the run failed, or that `--check` found an app with a problem. A missing API key also gives `1`, because only a model call needs the key.
- **Broken app:** an app that cannot load or start is skipped and reported. An app that stops or blocks during a call is ended. The other apps still work. A folder in `ADKBOX_APPS_DIR` without any app stops the run: otherwise a demo app could get code that was meant for an own app.
- **Secrets:** key values are removed from error text. SDK logs are off, unless `ADKBOX_DEBUG=1`.
