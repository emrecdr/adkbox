# Project Specification: ADK Box — Multi-App Standalone Google ADK + Sandbox Mode for GitHub Copilot & Gemini

> This document describes the design, security model, and verification of ADK Box. The source files are the source of truth: the [Implementation Map](#5-implementation-map) links to them instead of copying them.

## 1. Project Overview, Requirements & Goals

### What We Want to Do

Build a modular **Python 3.12+ (targeting Python 3.13)** repository applying only the **high-leverage parts of Onion, Hexagonal (Ports & Adapters), Clean Architecture, and Tactical DDD—kept flat, simple, and free of Java-style ceremony**—across strictly decoupled layers:

1. **Multiple Standalone Google ADK Applications (`adk_apps/`):** Each app lives in its own standard ADK package directory (bounded context) and can be developed, tested, run, and deployed completely independently using native ADK commands (`adk web adk_apps`, `adk run adk_apps/<app_name>`, `adk api_server adk_apps`) with full access to Python libraries, sub-agents, workflow graphs, custom tools, and `App`-level plugins. The starter apps (`reviewer` and `architect`) are tuned to review and design lean Clean/Hexagonal/DDD code without over-engineering.

2. **A Thin Sandbox Mode Adapter (`agent_bridge/`):** A flat Ports & Adapters bridge (`domain.py` -> `ports.py` -> `application.py` -> `adk_adapter.py` / `monty_adapter.py`, wired inside the `run_adk_sandbox.py` composition root) enabling both **VS Code GitHub Copilot Agent** and **Gemini (Gemini CLI / Gemini Code Assist)** to orchestrate one or multiple ADK apps in a single short Python script piped into a local sandboxed runner—without using MCP (Model Context Protocol) or A2A (Agent-to-Agent) servers.

3. **A Minimal Reference Slice (`src/`):** A 4-file flat Hexagonal + Tactical DDD billing example (`domain.py`, `ports.py`, `service.py`, `adapters.py`) mounted read-only at `/src` for Sandbox Mode reviews and architectural checks.

### Core Goals

1. **Unrestricted Standalone ADK Apps:** Every app inside `adk_apps/` must have **zero** imports from `agent_bridge/`, `src/`, or `pydantic_monty`. Deleting `agent_bridge/` must leave all ADK apps 100% functional.

2. **Pragmatic Hexagonal / Clean / Tactical DDD Without Over-Engineering:**
   * Flat modules per bounded context—no deep `domain/entities/`, `application/commands/handlers/`, DI containers, or ABC hierarchies.
   * Pure frozen/slotted `@dataclass` Value Objects (`AppName`, `ReadOnlyMount`, `SandboxQuota`, `HostCallPolicy`, `Money`, `InvoiceLine`, `Invoice`) enforcing invariants once ("parse, don't validate").
   * Structural `typing.Protocol` ports (`AgentGatewayPort`, `CodeSandboxPort`, `InvoiceRepositoryPort`) enabling zero-`monkeypatch` tests with lightweight in-memory fakes.
   * Strict inward dependency rule verified automatically by AST tests.

3. **Multi-App Orchestration in Code:** Copilot and Gemini can call multiple ADK apps concurrently (`asyncio.gather`) or chain outputs from one app into another inside a single Python script, printing only the final distilled result to chat context.

4. **Zero Protocol Overhead:** No MCP servers, no `.mcp.json`, no A2A servers, no Agent Cards, and no `uvicorn` bridges.

5. **Defense-in-Depth Sandboxing:**
   * **Inner Sandbox (`pydantic-monty`):** Runs agent-generated sandbox scripts in an isolated Rust worker subprocess with strict memory/CPU/recursion/suspension/output-byte caps, static type-checking (`ty`) before execution, `cap_std`-confined read-only access to `./src`, and **zero access** to `os.environ`, `.env`, or the network.
   * **Outer Sandbox (Host/IDE Sandbox):** Restricts coding-agent terminal commands at the OS level (VS Code Agent Sandbox for Copilot; Gemini CLI sandbox + ignore rules for Gemini) to protect sensitive host directories and constrain network egress.

6. **Layered Secret Protection:** `GOOGLE_API_KEY` never crosses into the `pydantic-monty` worker boundary. On the host side, `.geminiignore` and IDE exclusions keep `.env` out of coding-agent file indexing, scoped Gemini API keys with spend limits bound blast radius, and an optional VS Code `credentials.envVars` proxy mode masks `GOOGLE_API_KEY` from outer-sandboxed terminal commands altogether.

7. **Day-1 Cross-Platform & Dual-Agent Parity:** Everything works out of the box on **both macOS and Windows** (including explicit UTF-8 stdio handling for PowerShell), and for **both GitHub Copilot and Gemini**, with deterministic `uv`, `ruff`, `pyrefly`, and `pytest` quality gates.

### Functional & Non-Functional Requirements

* **Runtime:** Supports Python `>=3.12`, with **Python 3.13** pinned as the primary development target and static analysis enforcing `3.12` compatibility.
* **Tooling:** `uv` (env & package management), `hatchling` (editable local build so `-m` invocation and `src.*` imports work from any directory), `ruff` (linting & formatting), `pyrefly` (static type checking), and `pytest` + `pytest-asyncio` (automated offline & live verification).
* **OS Support (Day 1):** Full first-class support for **macOS** (zsh/bash) and **Windows 11** (PowerShell / WSL2). All paths in host Python code must use `pathlib.Path` anchored to the repository root (never `Path.cwd()`).
* **AI Coding Agent Support (Day 1):** Full first-class support for **GitHub Copilot** (`AGENTS.md`) and **Gemini** (`GEMINI.md` importing `@./AGENTS.md` to eliminate instruction drift).
* **Zero-Boilerplate Multi-App Discovery:** Auto-discover standalone ADK apps under `adk_apps/` (starter set: `reviewer` and `architect`) and expose each as a typed nested virtual module under `adk` (e.g., `from adk import reviewer, architect`; `await reviewer.ask(...)`) with dynamically generated `.pyi` stubs for `ty`.
* **Deterministic Verification:** All file paths, imports, build configs, and verification commands are explicit, so a coding agent can verify the project without guesswork.

### Explicit Non-Goals (DO NOT IMPLEMENT)

* **DO NOT** create an MCP server, `.mcp.json`, or `.vscode/mcp.json`.
* **DO NOT** create an A2A server, Agent Card, or `uvicorn` HTTP server.
* **DO NOT** import `pydantic_monty`, `agent_bridge`, or `src` anywhere inside `adk_apps/`.
* **DO NOT** introduce deep DDD subpackage trees, DI containers, or speculative abstractions.
* **DO NOT** use Docker, Kubernetes, or AGNTCY/SHADI.
* **DO NOT** mount the repository root (`.`) into `pydantic-monty` (this would expose `.env`).

---

## 2. Architecture & Security Model

```text
Mode A: Standalone Google ADK (Unrestricted Host Python 3.13 / 3.12+)
  User Terminal (macOS / Windows)
    -> `uv run adk web adk_apps`
    -> `uv run adk run adk_apps/reviewer`
    -> `uv run adk api_server adk_apps`
       └── Runs `adk_apps/*/agent.py` directly (full tools, UI streaming, plugins)

Mode B: Sandbox Mode (VS Code Copilot & Gemini — macOS & Windows)
+-----------------------------------------------------------------------+
| Coding Agent: GitHub Copilot (AGENTS.md) OR Gemini (GEMINI.md)        |
|  - Outer Sandbox: VS Code Agent Sandbox / Gemini CLI Sandbox          |
|  - Sensitive host dirs (~/.ssh, ~/.aws, gcloud) DENIED                |
|  - .geminiignore / IDE exclusions prevent indexing .env               |
|                                                                       |
|  1. Reads AGENTS.md (directly or via @./AGENTS.md in GEMINI.md)       |
|  2. Pipes generated Python script (UTF-8) into:                       |
|     - macOS:   .venv/bin/python -m agent_bridge.run_adk_sandbox       |
|     - Windows: .venv\Scripts\python.exe -m agent_bridge.run_adk_sandbox
+-----------------------------------+-----------------------------------+
                                    | stdin (Python code)
                                    v
+-----------------------------------------------------------------------+
| Composition Root: agent_bridge/run_adk_sandbox.py                     |
|  - Only place for .env loading, env config parsing & stdio output     |
|  - Wires RunSandboxScriptUseCase + MontySandboxAdapter +              |
|    AdkRunnerGateway (or FakeAgentGateway in offline tests)            |
|                                                                       |
|  Inward Dependency Rings (enforced by AST tests):                     |
|    domain.py (frozen Value Objects, invariants, zero SDK imports)     |
|       ^                                                               |
|    ports.py (AgentGatewayPort, CodeSandboxPort Protocols)             |
|       ^                                                               |
|    application.py (RunSandboxScriptUseCase — pure orchestration)      |
|       ^                                                               |
|    adk_adapter.py (Google ADK InMemoryRunner) | monty_adapter.py      |
|                                               | (pydantic-monty)      |
+-----------------------------------------------+-----------------------+
         |                                      |
         v (Host RPC: prompt -> str)            v (MountDir read-only: /src)
  adk_apps/reviewer & adk_apps/architect    src/{domain,ports,service,adapters}.py
  (generativelanguage.googleapis.com)       (Flat Hexagonal + DDD reference slice)
```

### Architectural Rationale: Pragmatic Onion / Hexagonal / Clean / DDD (Keep vs. Skip)

The repository combines the highest-leverage ideas from **Onion**, **Hexagonal (Ports & Adapters)**, **Clean Architecture**, and **Tactical/Strategic DDD** while deliberately omitting enterprise ceremony:

* **What We Keep (High-Leverage Boundaries):**
  * **Strategic DDD — Bounded-Context Isolation:** `adk_apps/<app>/`, `agent_bridge/`, and `src/` are separate bounded contexts. `adk_apps/` has **zero** imports from `agent_bridge/`, `src/`, or `pydantic_monty`, preserving 100% standalone `adk web` / `adk run` / `adk api_server` execution.
  * **Tactical DDD Lite — Frozen Value Objects ("Parse, Don't Validate"):** Small `@dataclass(frozen=True, slots=True)` Value Objects (`AppName`, `ReadOnlyMount`, `SandboxQuota`, `HostCallPolicy`, `Money`, `InvoiceLine`, `Invoice`) enforce domain invariants once at construction inside zero-dependency `domain.py` modules instead of scattering regexes, `Decimal` rounding, and bounds checks across adapters.
  * **Hexagonal — Structural Ports (`typing.Protocol`) & Driven Adapters:** External runtimes (`google-adk` `InMemoryRunner` and `pydantic-monty` worker pools) sit behind narrow structural protocols (`AgentGatewayPort`, `CodeSandboxPort`, `InvoiceRepositoryPort`). Tests inject a small `FakeAgentGateway` directly—eliminating `monkeypatch` hooks—and swapping in SQLite `SqliteSessionService` (or SQLAlchemy `DatabaseSessionService`) or localhost `adk api_server` HTTP adapters requires zero changes to `domain.py`, `ports.py`, `application.py`, or `monty_adapter.py`.
  * **Onion / Clean Architecture — Strict Inward Dependencies & Pure Composition Root:** Source dependencies point strictly inward (`adapters -> application/service -> ports -> domain`). All side effects—`.env` loading, `os.getenv()` parsing, UTF-8 `stdio` reconfiguration, and stream output—live exclusively in `agent_bridge/run_adk_sandbox.py`.

* **What We Deliberately Skip (Anti-Over-Engineering Rules):**
  * **No Java/C#-style deep folder sprawl:** Use flat single-file rings (`domain.py`, `ports.py`, `application.py`, `adk_adapter.py`, `monty_adapter.py`)—never nested `domain/entities/`, `application/commands/handlers/`, or `infrastructure/repositories/` directory trees.
  * **No DI containers, service locators, or ABC inheritance hierarchies:** Wire concrete adapters explicitly in `run_adk_sandbox.py` and rely on structural `typing.Protocol` typing so driven adapters do not even need to inherit from port classes.
  * **No fighting ADK conventions inside `adk_apps/`:** Google ADK's `AgentLoader` requires `adk_apps/<app>/__init__.py` and `agent.py` exporting `root_agent` and `app`; keep small standalone ADK apps flat rather than splitting 30-line agents across artificial sub-layers.
  * **No redundant DTO mapper layers:** Pass immutable `SandboxRequest` and `ExecutionOutcome` value objects directly across use-case and adapter boundaries.

### Flat Hexagonal Dependency Rules

| Layer / Module | Allowed Imports | Responsibility |
| :--- | :--- | :--- |
| **`agent_bridge/domain.py`** | stdlib only | Frozen/slotted Value Objects (`AppName`, `ReadOnlyMount`, `SandboxQuota`, `HostCallPolicy`), request/outcome records, and disjoint mount invariant validation. |
| **`agent_bridge/ports.py`** | stdlib + `domain.py` | Structural `typing.Protocol` interfaces (`AgentGatewayPort`, `CodeSandboxPort`). |
| **`agent_bridge/application.py`** | stdlib + `domain.py`, `ports.py` | Pure use-case orchestration (`RunSandboxScriptUseCase`); no `stdio`, `.env`, or SDKs. |
| **`agent_bridge/adk_adapter.py`** | `google-adk`, `google-genai` + `domain.py` | Discovers `adk_apps/*` and implements `AgentGatewayPort` via lifecycle-managed `InMemoryRunner(app=...)`. |
| **`agent_bridge/monty_adapter.py`** | `pydantic-monty` + `domain.py`, `ports.py` | Builds typed nested `adk.<app>` virtual modules and implements `CodeSandboxPort` with `CollectStreams` and complete `MontyError` handling. |
| **`agent_bridge/run_adk_sandbox.py`** | all bridge modules + `python-dotenv` | Pure composition root & CLI entrypoint (UTF-8 stdio, script file or stdin, `.env` loading, env policy parsing, adapter wiring). |
| **`src/{domain,ports,service,adapters}.py`** | inward only (`domain` <- `ports` <- `service` / `adapters`) | Minimal flat Hexagonal + Tactical DDD billing slice mounted read-only at `/src`. |
| **`adk_apps/*`** | `google-adk`, `python-dotenv`, relative intra-app imports | Standalone ADK bounded contexts; **zero** imports from `agent_bridge`, `src`, or `pydantic_monty`. |

### Security & Threat-Boundary Matrix

| Boundary | What It Guarantees | Nuances & Operational Controls |
| :--- | :--- | :--- |
| **Inner Sandbox (`pydantic-monty`)** | Hard Rust worker subprocess crash isolation; `ty` static type-checking before execution; `cap_std` directory-descriptor confinement on `/src` (blocks `..` and symlink traversal); refusal of any mount that contains a `.env` or `.env.*` file at any depth; strict heap (`32 MB`), CPU (`5s`), recursion (`100`), suspension (`100`), and output (`64 KiB`) caps; **zero** access to `os.environ`, `.env`, or network sockets inside piped sandbox scripts. | `max_feed_duration_secs` pauses while suspended on host `await`, so `AdkRunnerGateway` enforces an independent `asyncio.timeout(120.0)` and `asyncio.Semaphore(8)` on host Gemini calls (the timeout starts after the call leaves the queue), and `MontySandboxAdapter` enforces a wall-clock limit per script (`SandboxQuota.max_wall_duration_secs`, default `600 s`, env `ADK_SCRIPT_TIMEOUT_SECS`). An awaited host call costs one suspension, or two inside `asyncio.gather` when the replies arrive one by one, and each file read costs one, so the suspension cap also caps model calls per script. When a script ends, `AdkRunnerGateway` cancels the calls that are still open. |
| **Outer Sandbox (VS Code / Gemini CLI)** | OS-level terminal containment (`sandbox-exec` on macOS; experimental native / WSL2 sandboxing on Windows) blocking `~/.ssh`, `~/.aws`, and `gcloud` credentials; outbound domain allowlisting in VS Code (`generativelanguage.googleapis.com`). | **`.env` Catch-22:** Because `run_adk_sandbox.py` runs as a child process of the agent's terminal, blocking `./.env` in OS `deniedPaths` also blocks `load_dotenv()` in the default `.env` setup. Use a **scoped Gemini API key with strict spend caps** + `.geminiignore`/IDE exclusions (Default Mode), or use VS Code `chat.agent.sandbox.credentials.envVars` with a host env var and no `.env` on disk (Hardened Mode in [Outer Sandboxing](#6-outer-sandboxing-copilot--gemini--macos--windows)). |
| **Host-Privileged ADK Tools** | Sandbox scripts can only call `ask()` on discovered apps; they cannot call host functions directly. | Tools attached to an ADK agent run in the host process, outside `pydantic-monty`, with host privileges, and Sandbox Mode can reach every discovered app. Keep tools narrow and deterministic; add an app allowlist before exposing a privileged app (audit item H7). |

### Mandatory Guardrails for the Implementing Agent

1. **Python Version Alignment:** `pyproject.toml` MUST set `requires-python = ">=3.12"`, `[tool.ruff] target-version = "py312"`, and `[tool.pyrefly] python-version = "3.12"` (verifying true 3.12 compatibility), while `.python-version` MUST pin `3.13`.
2. **Editable Install & Direct Module Invocation:** `pyproject.toml` MUST configure `hatchling` (`packages = ["adk_apps", "agent_bridge", "src"]`) so `.venv` contains an editable install. `AGENTS.md` and `GEMINI.md` MUST instruct the coding agent to invoke `.venv/bin/python -m agent_bridge.run_adk_sandbox` (or `.venv\Scripts\python.exe` on Windows)—**never** `uv run` (which can trigger blocked cache/network checks inside outer sandboxes).
3. **Pure Composition Root & UTF-8 Discipline:** `load_dotenv()`, `os.getenv()`, and `stdio` writes inside `agent_bridge/` MUST live exclusively in `run_adk_sandbox.py` (never import-time side effects in adapters or domain/application modules). `main()` silences the `google_adk` and `google_genai` loggers unless `ADKBOX_DEBUG=1`, and exits `2` with usage text when stdin is an interactive terminal. `run_adk_sandbox.py` MUST reconfigure `stdin`/`stdout`/`stderr` to UTF-8 on startup and anchor paths to `Path(__file__).resolve().parent.parent`—never `Path.cwd()` and never mutating disk with `mkdir()`.
4. **Inward Dependencies & Lifecycle-Managed `App` Runners:** `agent_bridge/adk_adapter.py` MUST discover `google.adk.apps.App` instances, enter each `InMemoryRunner(app=app)` via `AsyncExitStack` (ensuring `await runner.close()` cleans up `App`-level plugins and toolsets), wrap `runner.run_async(...)` in `contextlib.aclosing`, surface `event.error_code` failures as `RuntimeError`, raise when a reply stopped early (for example `MAX_TOKENS`) or has no text, and filter out `Part.thought` tokens. One broken app must not break discovery: `discover_adk_apps` returns the healthy apps plus per-app failures, `AdkRunnerGateway.failures` adds the apps whose runner cannot start, and the composition root reports each failure as `[App Skipped] <app>: <error>`. An app that fails to shut down after the script ended is reported as `[App Cleanup Failed]`; the script's output and exit code stay unchanged.
5. **Mount Restriction:** `ReadOnlyMount` + `validate_disjoint_mounts` MUST allow ONLY disjoint non-root read-only directories (default: `./src` -> `/src` with `mode="read-only"`), never `.`, and never a directory with a `.env` or `.env.*` file at any depth (templates such as `.env.example` are allowed).
6. **Type Checking, Complete Error Handling & Single-Output Cap:** `type_check=True` MUST remain enabled with matching `.pyi` stubs; `CollectStreams(max_bytes=65_536)` MUST prevent unbounded stdout floods and suppress duplicate trailing-expression prints when `stdout` was already written; all `MontyError` subclasses (`MontySyntaxError`, `MontyTypingError`, `MontyConversionError`, `MontyCrashedError`, `MontyRuntimeError`) MUST be caught and mapped to `ExecutionOutcome` with deterministic `ExitStatus` codes. Output-cap overflows are reported as `[Output Limit Exceeded]` with only the head and tail of the partial stdout; limit and type-check errors add a `Hint:` line; a script past the wall-clock limit ends as `[Script Timeout]`.
7. **Quality & Test Gates:** All host files must pass `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyrefly check`, and `uv run pytest -W error`.
8. **AST Architectural Boundary Enforcement & Anti-Ceremony Discipline:** `tests/test_sandbox_bridge.py` MUST mechanically enforce bounded-context isolation (`adk_apps/` free of `agent_bridge`/`src`/`pydantic_monty` imports) and inward-only Hexagonal imports across `agent_bridge/` and `src/`, while keeping all layers flat (no deep nested subpackages, DI frameworks, or redundant DTO mappers).

---

## 3. Prerequisites & Tech Stack

* **Python:** `>=3.12` (Primary target: **Python 3.13**)
* **Package Manager & Build Backend:** `uv` + `hatchling`
* **Runtime Dependencies:**
  * `google-adk>=2.0`
  * `pydantic-monty`
  * `python-dotenv`
* **Dev Dependencies:**
  * `ruff` (linter & formatter)
  * `pyrefly` (static type checker)
  * `pytest` & `pytest-asyncio` (automated verification suite)
* **Supported Operating Systems (Day 1):**
  * **macOS:** Built-in VS Code Agent Sandbox & Gemini CLI Seatbelt (`sandbox-exec`) sandbox.
  * **Windows 11:** PowerShell + VS Code Agent Sandbox (full feature parity in WSL2; experimental native Windows terminal sandboxing) & Gemini CLI Windows sandbox.
* **Supported Coding Agents (Day 1):**
  * **VS Code GitHub Copilot** (reads `AGENTS.md` and `.github/` Copilot instructions, skills, and custom agents)
  * **Gemini** (Gemini CLI / Gemini Code Assist, reads `GEMINI.md` -> `@./AGENTS.md`)

---

## 4. Target Directory Structure

Repository layout:

```text
.
├── .env.example                    # Template showing required & optional environment variables
├── .geminiignore                   # Excludes .env and .venv from Gemini file indexing
├── .gitignore                      # Ignores .env, .venv/, caches, and build artifacts
├── .python-version                 # Pinned to 3.13
├── .github/                        # VS Code GitHub Copilot customizations (usage & development)
│   ├── copilot-instructions.md     # Always-on repo-wide baseline linking AGENTS.md
│   ├── instructions/               # Path-scoped rules (adk_apps, agent_bridge/src, tests/docs)
│   ├── skills/                     # On-demand skills (sandbox orchestration & app/bridge dev)
│   ├── agents/                     # Custom agents (adkbox-runner, adkbox-developer)
│   └── workflows/                  # CI on macOS, Windows & Linux; setup for Copilot's cloud agent
├── AGENTS.md                       # Canonical Sandbox Mode & architecture rules (Copilot & Gemini)
├── CLAUDE.md                       # Claude Code guidance: commands, run flow, test & sync rules
├── GEMINI.md                       # Imports @./AGENTS.md for zero-drift Gemini support
├── README.md                       # First-time user quickstart & command reference
├── pyproject.toml                  # Managed by uv (hatchling, ruff, pyrefly, pytest)
├── _docs/
│   ├── adkbox_spec.md              # This design document
│   └── adkbox_audit_and_roadmap.md # Validated architecture, product & competitive audit
├── adk_apps/                       # Standalone Google ADK bounded contexts
│   ├── __init__.py                 # Package marker
│   ├── reviewer/                   # Standalone ADK App #1: Code Reviewer
│   │   ├── __init__.py             # Exports `agent` for ADK CLI discovery
│   │   └── agent.py                # Defines `root_agent` and `app = App(name="reviewer", ...)`
│   └── architect/                  # Standalone ADK App #2: Software Architect
│       ├── __init__.py             # Exports `agent` for ADK CLI discovery
│       └── agent.py                # Defines `root_agent` and `app = App(name="architect", ...)`
├── agent_bridge/                   # Flat Hexagonal sandbox adapter (Copilot + Gemini)
│   ├── __init__.py                 # Package marker
│   ├── domain.py                   # Value Objects, invariants, ExitStatus, request/outcome models
│   ├── ports.py                    # AgentGatewayPort & CodeSandboxPort Protocols
│   ├── application.py              # RunSandboxScriptUseCase (pure orchestration)
│   ├── adk_adapter.py              # Google ADK auto-discovery + InMemoryRunner adapter
│   ├── monty_adapter.py            # pydantic-monty adapter (dynamic nested `adk` module)
│   └── run_adk_sandbox.py          # Composition root & CLI entrypoint (UTF-8 stdio, .env)
├── src/                            # Minimal Hexagonal + Tactical DDD reference slice (/src mount)
│   ├── __init__.py                 # Package marker
│   ├── domain.py                   # Money, InvoiceLine, Invoice Value Objects & aggregate
│   ├── ports.py                    # InvoiceRepositoryPort Protocol
│   ├── service.py                  # SplitInvoiceUseCase (intentional edge-case target)
│   └── adapters.py                 # InMemoryInvoiceRepository adapter
└── tests/
    └── test_sandbox_bridge.py      # Offline AST boundary, DDD invariant, FakeAgentGateway & live tests
```

*(Note: `.env` is created locally by the user from `.env.example` and is never committed.)*

---

## 5. Implementation Map

Each row links to the file that implements it. Read the file; this document does not copy it.

| File | Implements |
| :--- | :--- |
| [`pyproject.toml`](../pyproject.toml) | `uv` + `hatchling` editable build, `ruff`, `pyrefly`, and `pytest` configuration (Python 3.12 target). |
| [`.env.example`](../.env.example) | `GOOGLE_API_KEY`, `ADK_MODEL`, and the optional `ADK_MAX_CONCURRENCY`, `ADK_CALL_TIMEOUT_SECS`, and `ADK_SCRIPT_TIMEOUT_SECS` settings. |
| [`adk_apps/reviewer/agent.py`](../adk_apps/reviewer/agent.py), [`adk_apps/architect/agent.py`](../adk_apps/architect/agent.py) | Standalone ADK apps: `build_root_agent`, `build_app`, `root_agent`, `app`, and `resolve_model`, which gives Gemini models bounded HTTP retries. `ADK_MODEL` in an app's own `.env` applies only to that app, except under `adk web` / `adk api_server` when the shared `.env` has no `ADK_MODEL`. |
| [`agent_bridge/domain.py`](../agent_bridge/domain.py) | Value Objects (`AppName`, `ReadOnlyMount`, `SandboxQuota`, `HostCallPolicy`, `SandboxRequest`, `ExecutionOutcome`), `ExitStatus`, and `validate_disjoint_mounts`. |
| [`agent_bridge/ports.py`](../agent_bridge/ports.py) | `AgentGatewayPort` and `CodeSandboxPort` Protocols. |
| [`agent_bridge/application.py`](../agent_bridge/application.py) | `validate_sandbox_request` and `RunSandboxScriptUseCase`. |
| [`agent_bridge/adk_adapter.py`](../agent_bridge/adk_adapter.py) | `discover_adk_apps` (returns `DiscoveredApps`) and `AdkRunnerGateway`. |
| [`agent_bridge/monty_adapter.py`](../agent_bridge/monty_adapter.py) | Generated `adk.<app>` stubs and `MontySandboxAdapter` (limits, error headers, hints). |
| [`agent_bridge/run_adk_sandbox.py`](../agent_bridge/run_adk_sandbox.py) | Composition root and CLI: UTF-8 stdio, `.env` and env settings, logging, adapter wiring, `[App Skipped]` and `[App Cleanup Failed]` notices, and the missing-key hint. |
| [`src/`](../src) | Reference billing slice mounted at `/src`. `src/service.py` keeps a deliberate edge-case bug as a review target. |
| [`tests/test_sandbox_bridge.py`](../tests/test_sandbox_bridge.py) | Offline AST boundary, invariant, sandbox, gateway, and CLI-helper tests, plus `@pytest.mark.live` Gemini tests. |
| [`AGENTS.md`](../AGENTS.md), [`GEMINI.md`](../GEMINI.md), [`CLAUDE.md`](../CLAUDE.md), [`.github/`](../.github) | Coding-agent instructions for Copilot, Gemini, and Claude Code. |
| [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) | CI: the four quality gates (offline tests only) on macOS, Windows, and Linux, plus Python 3.12 on Linux, one CLI smoke test, and a Windows PowerShell 5.1 pipe test. |

### Sandbox Run Flow

1. `run_adk_sandbox.main()` reads the piped script (or prints usage and exits `2` on an interactive terminal) and calls `run_script()`.
2. `run_script()` builds the mounts and a `SandboxRequest`, and validates it before `.env` loads or any ADK runner starts.
3. Without an injected gateway, it loads `.env`, reads `HostCallPolicy` and the script timeout from the environment, discovers the apps, and opens `AdkRunnerGateway`.
4. `MontySandboxAdapter` exposes each app as `adk.<app>` with a generated stub, type-checks the script with `ty`, and runs it within `SandboxQuota`. Each `ask()` call runs on the host, so the API key never enters the sandbox.
5. Errors map to `ExitStatus`: syntax, type, mount, and configuration errors exit `2`; runtime errors exit `1` with a `[Header]` and, where useful, a `Hint:` line.

### Bootstrap a Fresh Workspace

These commands created the workspace. Use them only to rebuild it from nothing; otherwise run `uv sync`.

Run these commands in an unsandboxed terminal at the project root (`--bare` avoids generating stray `main.py` or `README.md` files):

**macOS (zsh/bash):**
```bash
uv init --bare --name adkbox --python 3.13
uv python pin 3.13
uv add "google-adk>=2.0" pydantic-monty python-dotenv
uv add --dev ruff pyrefly pytest pytest-asyncio
mkdir -p adk_apps/reviewer adk_apps/architect agent_bridge src tests
```

**Windows (PowerShell):**
```powershell
uv init --bare --name adkbox --python 3.13
uv python pin 3.13
uv add "google-adk>=2.0" pydantic-monty python-dotenv
uv add --dev ruff pyrefly pytest pytest-asyncio
New-Item -ItemType Directory -Force -Path adk_apps\reviewer, adk_apps\architect, agent_bridge, src, tests
```

---

## 6. Outer Sandboxing (Copilot & Gemini — macOS & Windows)

### A. VS Code GitHub Copilot (User `settings.json` — do not commit absolute user paths)

**macOS User `settings.json`:**
```json
{
  "chat.agent.sandbox.enabled": "on",
  "chat.agent.sandbox.allowUnsandboxedCommands": false,
  "chat.agent.sandbox.network.allowNetwork": true,
  "chat.agent.sandbox.network.allowedDomains": [
    "generativelanguage.googleapis.com"
  ],
  "chat.agent.sandbox.fileSystem.userConfiguredPaths": {
    "readwritePaths": [],
    "readonlyPaths": [],
    "deniedPaths": [
      "/Users/<your-user>/.ssh",
      "/Users/<your-user>/.aws",
      "/Users/<your-user>/.config/gcloud"
    ]
  }
}
```

**Windows 11 User `settings.json`:** *(Note: full terminal sandbox parity is supported in WSL2; native Windows host terminal sandboxing is experimental)*
```json
{
  "chat.agent.sandbox.enabled": "on",
  "chat.agent.sandbox.allowUnsandboxedCommands": false,
  "chat.agent.sandbox.network.allowNetwork": true,
  "chat.agent.sandbox.network.allowedDomains": [
    "generativelanguage.googleapis.com"
  ],
  "chat.agent.sandbox.fileSystem.userConfiguredPaths": {
    "readwritePaths": [],
    "readonlyPaths": [],
    "deniedPaths": [
      "C:\\Users\\<your-user>\\.ssh",
      "C:\\Users\\<your-user>\\.aws",
      "C:\\Users\\<your-user>\\AppData\\Roaming\\gcloud"
    ]
  }
}
```

**Optional Hardened Secret-Masking Mode (VS Code Copilot):** If you store `GOOGLE_API_KEY` in your host shell environment instead of `./.env` on disk, add the following to VS Code `settings.json` so outer-sandboxed processes only receive a placeholder token and VS Code's proxy injects the real key exclusively on HTTPS requests to `generativelanguage.googleapis.com`:
```json
{
  "chat.agent.sandbox.credentials.envVars": {
    "GOOGLE_API_KEY": {
      "injectHosts": [
        "generativelanguage.googleapis.com"
      ]
    }
  }
}
```

### B. Gemini CLI Outer Sandbox (`~/.gemini/settings.json` or `.gemini/settings.json`)

Enable Gemini CLI's built-in execution sandbox (Seatbelt `sandbox-exec` on macOS; low-integrity sandbox on Windows) alongside `.geminiignore`:
```json
{
  "context": {
    "fileName": [
      "GEMINI.md",
      "AGENTS.md"
    ],
    "fileFiltering": {
      "respectGeminiIgnore": true
    }
  },
  "tools": {
    "sandbox": true,
    "sandboxNetworkAccess": true
  }
}
```

---

## 7. Verification & Acceptance Tests

Run the checks below. The implementation is complete only when all of them pass.

### Test 1: Code Quality (`ruff` & `pyrefly`)
```bash
uv run ruff check .
uv run ruff format --check .
uv run pyrefly check
```
* **Expected:** Exit code `0` with zero lint, format, or type errors.

### Test 2: Automated Offline & Live-Marked Test Suite (`pytest`)
```bash
uv run pytest -W error
```
* **Expected:** Exit code `0`. Every offline test passes, and the `@pytest.mark.live` tests are skipped when no real `GOOGLE_API_KEY` is configured. With a real key in `.env`, also run `uv run pytest -m live`.

### Test 3: Standalone Multi-App Google ADK Web UI & CLI
Run in a normal (unsandboxed) terminal from the repo root (requires a valid `GOOGLE_API_KEY` in `.env`):
```bash
uv run adk web adk_apps
```
* **Expected:** ADK Web UI starts and lists both `reviewer` and `architect` in the app selector dropdown; both respond interactively. *(Also verify `uv run adk run adk_apps/reviewer`.)*

### Test 4: Live Single-App Sandbox Mode + Read-Only `/src` Mount

**macOS:**
```bash
.venv/bin/python -m agent_bridge.run_adk_sandbox <<'PY'
from pathlib import Path
from adk import reviewer

code_text = Path("/src/service.py").read_text()
reply = await reviewer.ask(f"Identify the main edge case in this use case:\n{code_text}")
print(reply)
PY
```

**Windows (PowerShell):**
```powershell
$OutputEncoding = [Text.Encoding]::UTF8
@'
from pathlib import Path
from adk import reviewer

code_text = Path("/src/service.py").read_text()
reply = await reviewer.ask(f"Identify the main edge case in this use case:\n{code_text}")
print(reply)
'@ | .venv\Scripts\python.exe -m agent_bridge.run_adk_sandbox
```
* **Expected:** Exit code `0`, prints a single review noting `participants <= 0` (`ZeroDivisionError` / negative share) and cent-remainder rounding drift.

### Test 5: Live Multi-App Parallel + Chained Pipeline

**macOS:**
```bash
.venv/bin/python -m agent_bridge.run_adk_sandbox <<'PY'
import asyncio
from pathlib import Path
from adk import architect, reviewer

code_text = Path("/src/service.py").read_text()
r1, r2 = await asyncio.gather(
    reviewer.ask(f"List bugs in 1 line:\n{code_text}"),
    architect.ask("Reply with only the word READY."),
)
plan = await architect.ask(f"Propose a 1-sentence fix for: {r1}")
print(f"{r2.strip()} | {plan.strip()}")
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
r1, r2 = await asyncio.gather(
    reviewer.ask(f"List bugs in 1 line:\n{code_text}"),
    architect.ask("Reply with only the word READY."),
)
plan = await architect.ask(f"Propose a 1-sentence fix for: {r1}")
print(f"{r2.strip()} | {plan.strip()}")
'@ | .venv\Scripts\python.exe -m agent_bridge.run_adk_sandbox
```
* **Expected:** Exit code `0`, prints `READY | <1-sentence fix>` once.

### Test 6: Dual-Agent Verification (Copilot & Gemini)
1. **VS Code Copilot:** Open a new Copilot Agent chat session, run `/sandbox policy` to confirm the outer sandbox and domain rules are active, then run `/adkbox-review /src/service.py` (or ask *"Use adkbox to review `/src/service.py` with `reviewer`"*).
2. **Gemini CLI:** Open Gemini CLI in the repo root, run `/memory show` to confirm `@./AGENTS.md` instructions are loaded and sandbox mode is active, then ask Gemini to review `src/service.py` using the local ADK `reviewer` app via `agent_bridge.run_adk_sandbox`.

---

## 8. Guidelines for Future Extensions

Follow these patterns when expanding the project so standalone ADK compatibility, flat Hexagonal boundaries, cross-platform support, and sandbox security remain intact:

1. **Adding a New Local ADK App (3-Step Zero-Boilerplate Checklist):**
   * Create `adk_apps/<new_app>/__init__.py` (`from . import agent`) and `adk_apps/<new_app>/agent.py` exposing `build_root_agent`, `build_app`, `root_agent`, and `app = App(name="<new_app>", root_agent=root_agent)` (or run `/adkbox-new-app` in VS Code Copilot Chat). Copy the template in `.github/skills/adkbox-app-and-bridge-dev/SKILL.md`: its `resolve_model` gives Gemini models bounded HTTP retries.
     * **Naming rule:** `<new_app>` MUST be a valid non-keyword Python identifier matching `^[a-zA-Z][a-zA-Z0-9_]*$` (underscores only—no hyphens, not `user`) and `app.name` MUST equal `<new_app>`.
     * **Import rule:** Any helper submodules inside `adk_apps/<new_app>/` MUST use relative imports (`from . import tools`) so they work identically under `adk web adk_apps` (which puts `adk_apps/` on `sys.path`) and `agent_bridge` (which imports `adk_apps.<new_app>.agent`).
   * Add one signature line (`await <new_app>.ask(...)`) to `AGENTS.md` (`GEMINI.md` inherits it automatically via `@./AGENTS.md`). `agent_bridge` auto-discovers the new app and generates its `.pyi` stub automatically.
   * Run `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyrefly check`, and `uv run pytest -W error`.

2. **Mounting Additional Disjoint Read-Only Directories:**
   * Append disjoint `(rel_dir, virtual_path)` entries (e.g., `("tests", "/tests")`) to `DEFAULT_READ_ONLY_MOUNTS` in `agent_bridge/run_adk_sandbox.py`.
   * **Invariant:** `validate_disjoint_mounts` enforces distinct virtual paths, disjoint (non-overlapping, non-nested) host directories, `forbidden_roots=(repo_root,)`, and rejects directories containing a `.env` or `.env.*` file at any depth—never mount `.`.

3. **Binding an External-Repo ADK App or Swapping Adapters:**
   * **Compatible dependencies:** Install via `uv add --editable ../other-adk-repo` (unsandboxed) and pass `{**discover_adk_apps(ADK_APPS_DIR).apps, AppName("ext_app"): ext_app}` into `AdkRunnerGateway` inside `run_adk_sandbox.py`.
   * **Conflicting dependencies / persistent sessions:** Implement a new adapter satisfying `AgentGatewayPort` (e.g., forwarding over localhost `127.0.0.1` to `adk api_server`, or using `Runner` backed by SQLite `SqliteSessionService`—or SQLAlchemy `DatabaseSessionService`) and wire it in `run_adk_sandbox.py`. `domain.py`, `ports.py`, `application.py`, and `monty_adapter.py` remain untouched.

4. **Scaling Beyond ~8–10 ADK Apps (Context Hygiene):**
   * Keep `AGENTS.md` to a compact one-line-per-app index.
   * Keep detailed multi-app workflows, prompt templates, and examples in the progressive-disclosure skills under `.github/skills/adkbox-sandbox-orchestration/SKILL.md` and `.github/skills/adkbox-app-and-bridge-dev/SKILL.md` (optionally mirrored to `.agents/skills/` for non-Copilot harnesses).

5. **Adding External APIs to ADK Tools:**
   * Standalone `adk web` / `adk run` has unrestricted network access.
   * Whenever an ADK app's tool calls an external API (e.g., Vertex AI, GitHub, Jira, Slack), add that domain to `chat.agent.sandbox.network.allowedDomains` in VS Code User `settings.json` so Copilot-triggered runs are not blocked.

6. **Tuning Resource, Concurrency & Timeout Limits for Heavy Fan-Outs:**
   * An awaited host call costs one suspension, or two inside `asyncio.gather`; for fan-outs that must survive one failure, use the `safe()` pattern in `AGENTS.md`. Raise the wall-clock limit with `ADK_SCRIPT_TIMEOUT_SECS`. For large script fan-outs, construct a custom `SandboxQuota` in `agent_bridge/domain.py` (or pass it to `run_script(..., quota=...)`), and tune host concurrency/timeout via `ADK_MAX_CONCURRENCY` and `ADK_CALL_TIMEOUT_SECS` in `.env`.

7. **Cross-Platform Path, UTF-8 & Package Discipline:**
   * Inside host Python (`adk_apps/`, `agent_bridge/`), always use `pathlib.Path` anchored to `__file__` and explicit `encoding="utf-8"`.
   * Inside `pydantic-monty` scripts, always use POSIX paths (`Path("/src/...")`), which work identically on macOS and Windows.
   * Always run `uv add <package>` or `uv sync` from a normal (unsandboxed) terminal, since outer sandboxes block `pypi.org`.
