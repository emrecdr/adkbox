# ADK Box (`adkbox`): Validated Architecture, Product & Competitive Audit

> **Last updated:** `2026-12-22`
> **Target architecture:** keep the current flat Hexagonal design and harden it with small fixes inside the existing modules. The earlier `adk_core/` shared kernel + "Option 2+++" sandbox API is cut (see [Rejected Design](#rejected-design-adk_core-shared-kernel--option-2-a8-f4)).
> **Method:** read-only. Runtime probes drove the real `pydantic-monty` sandbox through a fake gateway (no model calls, no API key). SDK claims were checked in installed source. External claims were checked on official pages. No source file was changed during the audit.
> **Implementation:** Phase 1 and Phase 2 were implemented on `2026-12-22` (see [Implementation Status](#implementation-status)).

## What Changed in This Revision

An independent validation on `2026-12-22` found invented or wrong claims in the previous version of this document:

* `gemini-2.5-flash` does **not** return `404` for new keys. Since Dec 1, 2026, Google routes **all** its requests to `gemini-3.5-flash-lite`.
* Google does not call `gemini-3.8-flash` a "recommended default", and does not list `gemini-4-hydrogen` as a Flash model.
* `pyrefly 1.5.3` **does** check a module against a `Protocol`.
* Partial-failure fan-out and choosing an app by name already work inside sandbox scripts. Neither needs a new host API.
* App-name typo protection already exists (`from adk import reviewr` fails the type check).
* Every host call counts toward Monty's suspension limit, also inside `asyncio.gather`. **Correction:** inside `asyncio.gather` a call can cost two, see row 15. The docs' advice to "batch with `asyncio.gather`" to avoid the suspension limit is wrong (new finding **U8**).
* Several status tags were not in the legend. Every item now uses the legend below.

**Result:** the `adk_core/` + Option 2+++ design lost four of its stated reasons and is cut. Phase 1 is now a set of small fixes in existing files.

## Implementation Status

The findings, probes, and evidence below describe the code **before** the implementation. The **Done** notes describe the code now.

Phase 1 (A1, H9, H1, H2, H3, H5, H10, U6, U8, H4, H6, U1, F4) and Phase 2 (A7) are done. Every code fix has an offline test that failed first, and all four quality gates pass on Python 3.13. The offline tests and the type check also pass on 3.12. Where the implementation differs from the plan, the item's row says so:

* **H2:** the setup hint lives in the composition root, not in the adapter.
* **H4:** the default is `600 s`, configurable with `ADK_SCRIPT_TIMEOUT_SECS`; the limit wraps the Monty run, not the use case.
* **H5:** head-and-tail truncation applies only to output overflow.
* **H6:** the optional key-file patterns are deferred.
* **A7:** CI also runs Python 3.12 on Linux.

A code review on `2026-12-22` then found nine more problems. All are fixed, each with an offline test: secret files in tool folders (such as `node_modules`) or with other letter case (`.ENV`) passed the mount guard; queue time used up the per-call timeout; cut-off or empty replies looked complete; the docs listed unsupported sandbox modules; an app that called `sys.exit()` stopped every run; an app without `app` / `root_agent` vanished silently; one app's `.env` changed the model of other apps; and an empty `ADK_MODEL=` turned off retries.

Still open: the Deferred and Cut items below are unchanged.

---

## Validation Method & Environment

| Component | Installed Version |
| :--- | :--- |
| Python | CPython `3.13.15` (`requires-python >= 3.12`) |
| `google-adk` | `2.17.1` |
| `google-genai` | `3.12.0` |
| `pydantic-monty` | `1.7.0` |
| `pyrefly` | `1.5.3` |
| `ruff` | `0.17.8` |
| `pytest` | `9.2.0` |
| `aiosqlite` | `0.22.1` |

* **Runtime probes:** `run_script(..., gateway=<fake>)` runs the real Monty sandbox with no model calls. CLI probes ran with `GOOGLE_API_KEY` and `GEMINI_API_KEY` unset.
* **SDK claims:** read in `.venv/lib/python3.13/site-packages`. Line numbers refer to the versions above.
* **External claims:** official pages, listed under [Sources](#sources). The `ai.google.dev` Gemini pages redirect to `aistudio.google.com/docs/...`.
* **Timings:** measured on one macOS machine with a warm cache. Read them as ratios, not targets.

## Status Legend

| Tag | Meaning |
| :--- | :--- |
| **Confirmed** | Reproduced at runtime or verified in repository or SDK source. |
| **Confirmed — Refined** | The problem is real, but validation changed the root cause, impact, or fix. |
| **Wrong** | The claim is false. Work that depends on it is dropped. |
| **Addressed** | Already handled in code or docs. |
| **Opportunity — Validated** | Not a bug. A verified improvement worth its cost. |
| **Deferred** | Real value. Build it when a concrete need appears. |
| **Cut (YAGNI)** | The cost outweighs the benefit. Do not build it. |

The **Priority** column is separate from the status: **Phase 1**, **Phase 2**, **Deferred**, **Cut**, or **Done**.

---

## Key Findings: Validation Results

The numbers match the "Key Technical Discoveries" table of the previous version. Finding 15 is new.

| # | Area | Previous Claim | Verdict | Validated Fact & Correction |
| :--- | :--- | :--- | :--- | :--- |
| **1** | Default model `gemini-2.5-flash` (**H9**) | Deprecated; new keys get `404`; `gemini-3.8-flash` is the recommended default; `gemini-4-hydrogen` is Flash-tier. | **Confirmed — Refined** | Deprecated: "Effective December 1, 2026, the endpoint automatically routes API requests to `gemini-3.5-flash-lite`." This covers all requests. No page mentions a `404`. So today's default silently runs a Lite model. Stable Flash-tier models on the models page: `gemini-3.8-flash` ("previous-generation Flash model for software engineering, autonomous agents, and complex enterprise workflows"), `gemini-3.6-flash`, `gemini-3.5-flash-lite`, and `gemini-3.1-flash-lite` (shutdown May 7, 2027). `gemini-4-hydrogen` appears only in the Gemini 4 table, with no tier. No page names a default. |
| **2** | Persistent sessions (**F2**) | Native `SqliteSessionService` needs no extra packages; register its `close` on `AsyncExitStack`. | **Confirmed — Refined** | `SqliteSessionService(db_path: str)` exists (`google/adk/sessions/sqlite_session_service.py:203,210`). Import it from that submodule: it is not in `google.adk.sessions.__all__`. `aiosqlite>=0.21` is a core dependency; the `db` extra adds `sqlalchemy[asyncio]` and `sqlalchemy-spanner`. `Runner.close()` only calls `session_service.flush()`, a no-op in the base class. `SqliteSessionService.close()` only closes a `:memory:` connection; a file database opens a connection per operation, so no close hook is needed. |
| **3** | Missing API key (**H2**) | GenAI already checks the full auth matrix, including ADC. | **Confirmed — Refined** | `google/genai/_api_client.py` reads `GOOGLE_API_KEY`, then `GEMINI_API_KEY`, plus `GOOGLE_GENAI_USE_VERTEXAI`, `GOOGLE_GENAI_USE_ENTERPRISE`, `GOOGLE_CLOUD_PROJECT`, and `GOOGLE_CLOUD_LOCATION`. ADC is tried only in Vertex or Enterprise mode. In Gemini API mode a missing key raises `ValueError("No API key was provided...")`. A pre-start check is still unnecessary. |
| **4** | ADK log noise (**H1**) | Root cause in ADK tracing plus `logging.lastResort`. | **Confirmed** | `google/adk/telemetry/tracing.py:260-263` yields inside `except ImportError:`, so `ModuleNotFoundError: No module named 'opentelemetry.util.genai'` becomes the `__context__` of later errors. `google/adk/workflow/_node_runner.py:205` calls `logger.exception(...)`. The `google_adk` logger and the root logger have no handlers, so records reach `logging.lastResort` (stderr). The "Skipping missing token usage metadata" warning comes from `google/adk/telemetry/_metrics.py:815-816`. Measured: a missing-key run prints 139 stderr lines; only the last 2 come from the bridge. |
| **5** | Broken app isolation (**H3**) | Solve with lazy per-app loading and an AST catalog. | **Confirmed — Refined** | One app whose `agent.py` fails to import crashes every run with an uncaught exception, even when the script does not use that app. A per-app `try`/`except` in discovery fixes it. The AST catalog and lazy runners are cut. |
| **6** | Output cap vs. heap limit (**H5**) | The two limits have distinct error texts. | **Confirmed** | Measured: printing 100 KB gives exit `1`, 57,344 bytes of partial stdout, and `MemoryError: memory limit exceeded: 66048 bytes > 65536 bytes`. A heap overflow ends with `... bytes > 32000000 bytes` and no output. The suffix `> {max_output_bytes} bytes` tells them apart. |
| **7** | Cold start (**H11**) | ADK import is `0.535 s` of `0.85 s`. | **Confirmed — Refined** | Measured: bare Python ≈`0.04 s`, `import pydantic_monty` ≈`0.08 s`, `import google.adk.runners` ≈`0.43 s`, trivial CLI run ≈`0.52 s`. The ADK import dominates, but every run that calls a model pays it anyway. Not worth a change. |
| **8** | Token usage & budgets (**F1**) | Cut the budget engine; count usage only when `not event.partial`. | **Cut (YAGNI)** | The budget engine stays cut: the suspension cap already bounds model calls per script (finding 15), and AI Studio spend limits bound cost. The `not event.partial` detail was not re-verified; check it if debug token logging is ever added. |
| **9** | Session scope, error docs, CLI shape (**U2**, **U6**) | Documented in `README.md` and `AGENTS.md`. | **Addressed** | `README.md` and `AGENTS.md` document session scope, exit codes, and troubleshooting. One troubleshooting row gives wrong advice (**U8**). |
| **10** | Zero retries for string model names | A plain `model="gemini-..."` string gets no retries. | **Confirmed** | `google/adk/models/google_llm.py:212`: `retry_options: types.HttpRetryOptions \| None = None`. A string model resolves through `google/adk/models/registry.py` to `Gemini(model=model)` with no retry options. `google/genai/_api_client.py:812-813`: `if options is None:` returns `tenacity.stop_after_attempt(1)`, so one attempt and no retries. With `HttpRetryOptions`, the default retried status codes are `408, 429, 500, 502, 503, 504, 529` (`_api_client.py:786-794`). `Gemini(model=..., retry_options=...)` constructs without an API key. |
| **11** | Dispatch by name & partial failure in Monty (**F4**) | `getattr` and `gather(return_exceptions=True)` fail, so a host `adk.ask(app_name)` / `adk.ask_many()` API with `Literal` types is needed. | **Confirmed — Refined** | Both fail in Monty `1.7.0`. `getattr` fails the type check with `unresolved-reference`, even on a `str`, although Monty's GitHub docs now list it as implemented. `gather(..., return_exceptions=True)` raises `NotImplementedError: gather() does not yet support keyword arguments`. The conclusion is wrong: a dict of imported apps (`apps[name].ask(...)`) dispatches by name, and a `try`/`except` helper keeps sibling replies when one call fails or times out. Both work today (see the recipe under **F4**). |
| **12** | Shared helpers in `adk_apps/_shared/` | Breaks `adk web` and `adk run`. | **Confirmed — Refined** | `AgentLoader` (`google/adk/cli/utils/agent_loader.py`) skips only `.`-prefixed folders and `__pycache__`, and accepts any folder with `__init__.py`. So `adk run` and `adk api_server` list `_shared` as an app. `adk web` uses `NestedAgentLoader`, which lists only folders with `agent.py` or `root_agent.yaml`, so it ignores `_shared`. Both loaders put the apps folder on `sys.path`, so `from .._shared import x` fails with "attempted relative import beyond top-level package". If apps ever share code, put it in a top-level sibling package. |
| **13** | `pyrefly` and module `Protocol` checks | `pyrefly 1.5.3` does not check modules against a `Protocol`, so apps need a class-based contract. | **Wrong** | Measured: `pyrefly 1.5.3` reports `` `Module[badapp]` is not assignable to `AppContract` [bad-assignment] ``. A module-level contract can be type-checked as it is. |
| **14** | Outer timeout & CLI hang | An outer timeout cancels cleanly; `-c` and TTY stdin can hang. | **Confirmed — Refined** | Measured: an outer `asyncio.timeout(0.08)` cancels a run during a host call after `81.1 ms`, with no worker hang. The runner ignores `-c`. With empty piped stdin it exits `2` ("Pass Python code via stdin."). It blocks only when stdin is an interactive terminal. |
| **15** | **New:** the suspension cap is a call cap | — | **Confirmed** | Each host `ask()` call counts as one Monty suspension, also inside `asyncio.gather`. Measured: 101 sequential calls, one gather of 150 calls, and 20 gathers of 50 calls each stopped after 97–98 calls with `suspension limit 100 exceeded`. So a script can make at most about 98 model calls, and `asyncio.gather` does not raise that limit (**U8**). A host API that runs many calls in one suspension would bypass this built-in cap. **Correction:** these measurements used replies that arrive together. When the replies arrive one by one, a gathered call costs two suspensions: 49 parallel calls pass and 50 fail. A file read costs one. |

---

## Runtime Probes (measured `2026-12-22`)

| Probe | Measured Result | Implication |
| :--- | :--- | :--- |
| Bare `.venv/bin/python -c pass` | ≈`0.04 s` | Baseline |
| `import pydantic_monty` | ≈`0.08 s` | Sandbox import is fast |
| `import google.adk.runners` | ≈`0.43 s` | Dominates cold start (**H11**) |
| Trivial CLI run, no model call | ≈`0.52 s` | Mostly the ADK import |
| `print("x" * 100000)` | Exit `1`; 57,344 bytes partial stdout; `66048 bytes > 65536 bytes` | **H5** |
| `"a" * 40_000_000` | Exit `1`; no output; `... bytes > 32000000 bytes` | Distinct from output overflow |
| CLI `reviewer.ask("hi")` without an API key | Exit `1`; 139 stderr lines; the last 2 come from the bridge | **H1**, **H2** |
| 101 sequential `ask()` calls | Exit `1` after 98 calls; `suspension limit 100 exceeded` | Finding 15 |
| One `asyncio.gather` of 150 `ask()` calls | Exit `1` after 98 calls; same error | `gather` does not raise the cap (**U8**) |
| `asyncio.gather` of 2 calls; one times out | Exit `1`; both calls made; no output | The other paid reply is lost (**F4**) |
| `safe()` `try`/`except` helper + `gather`; one times out | Exit `0`; error text and the other reply printed | Partial-failure fan-out works today |
| `apps = {"reviewer": reviewer, ...}` then `apps[name].ask(...)` | Exit `0` | Dispatch by name works today |
| `from adk import reviewr` (typo) | Exit `2`; type-check error | Typo protection exists |
| `getattr("abc", "upper")` | Exit `2`; `unresolved-reference` | Not available in Monty `1.7.0` |
| `asyncio.gather(..., return_exceptions=True)` | Exit `1`; `NotImplementedError` | Not available in Monty `1.7.0` |
| Generated stub with `AppId = Literal[...]` (or `Never`) | Valid names pass; typos and an empty catalog are rejected | Works, but not needed (finding 11) |
| `json.loads(await reviewer.ask(...))` | Exit `0` | JSON replies parse inside scripts (**F5**) |
| `while True: pass` | Exit `1` after `5.0 s`; `feed time limit exceeded` | CPU limit works |
| Outer `asyncio.timeout(0.08)` during a host call | Cancelled after `81.1 ms` | A script timeout is safe (**H4**) |
| Symlink in a mount that points outside it | Exit `1`; `PermissionError` | Symlink escape is blocked |
| `.env` at the top of a mount | Exit `2`; `[Mount Error]` | Top-level guard works |
| `.env` in a subfolder of a mount | Exit `0`; contents printed | **H6** |
| Apps folder with one app whose `agent.py` raises `ModuleNotFoundError` | Uncaught `ModuleNotFoundError` from `run_script` | **H3** |
| CLI with `-c 'print(1)'` and empty piped stdin | Exit `2`; "Pass Python code via stdin." | **U1** |
| `pyrefly`: a module assigned to a `Protocol` it breaks | `[bad-assignment]` | Finding 13 |
| Editable-install `.pth` file in `.venv` | Puts the repository root on `sys.path` | **A5** |
| Repository state | No `.github/workflows/`; no `[project.scripts]`; no commits yet | **A7**, **U3** |

Probes from the previous version that were not repeated, because their designs are cut: eager vs. lazy discovery timings, the filesystem and AST catalog scan timings, and the `SqliteSessionService` two-run test.

### Comparable Products & Industry Standards

* **Cloudflare Code Mode** ([blog.cloudflare.com/code-mode](https://blog.cloudflare.com/code-mode/), Sep 26, 2025): converts MCP tools into a TypeScript API that the model writes code against. Code runs in V8 isolates through the Worker Loader API. Outbound network can be blocked by passing `null`. The supervisor holds the access tokens. The APIs are "backed by RPC invocation which calls back to the agent loop", so they wrap MCP rather than replace it. The token figure is in a later post ([blog.cloudflare.com/code-mode-mcp](https://blog.cloudflare.com/code-mode-mcp/), Feb 20, 2026): an API that "would consume 1.17 million tokens" is served in "around 1,000 tokens", 99.9% fewer input tokens.
* **Anthropic — "Code execution with MCP"** ([anthropic.com/engineering/code-execution-with-mcp](https://www.anthropic.com/engineering/code-execution-with-mcp), Nov 4, 2025): "This reduces the token usage from 150,000 tokens to 2,000 tokens—a time and cost saving of 98.7%."
* **Pydantic Monty / Pydantic AI Code Mode** ([github.com/pydantic/monty](https://github.com/pydantic/monty)): "A secure Python sandbox, written in Rust, for code written by AI." Monty runs Code Mode in Pydantic AI, where `CodeMode` wraps eligible tools into a single `run_code` tool. Monty's asyncio limitations page says `gather` "always behaves as `return_exceptions=False`".
* **smolagents `CodeAgent`, E2B, Daytona** (not re-verified): agent frameworks paired with microVM or container sandboxes for cloud-hosted execution.
* **Google ADK built-in code executors** (not re-verified): they run code *inside* an ADK agent. ADK Box instead lets a local coding agent orchestrate several standalone ADK apps.
* **Gemini model lifecycle:** see finding 1.

### Architectural Strengths Worth Preserving

* Flat inward dependency rings (`domain.py` → `ports.py` → `application.py` → driven adapters → `run_adk_sandbox.py` composition root), enforced by AST tests in `tests/test_sandbox_bridge.py`.
* Structural `typing.Protocol` ports (`AgentGatewayPort`, `CodeSandboxPort`) with `FakeAgentGateway` tests that need no `monkeypatch`.
* AST tests that keep `adk_apps/` free of `agent_bridge`, `src`, and `pydantic_monty` imports.
* Read-only mounts that block `..` traversal (covered by a test) and symlink escapes (probe above).
* Validation before any ADK runner starts, per-(app, session) locks in a `WeakValueDictionary`, `lock → semaphore → timeout` ordering (queue time does not count), and secret redaction in error text.
* A locked `uv.lock` environment and the `ruff`, `pyrefly` (Python 3.12 target), and `pytest -W error` gates.

---

## Rejected Design: `adk_core/` Shared Kernel + Option 2+++ (A8, F4)

The previous version proposed:

* a top-level `adk_core/` package with `AdkAppCard`, a `@runtime_checkable AdkAppContract(Protocol)`, a `BaseAdkApp(ABC)`, and an `export(__file__)` call that returns five values;
* a sandbox API with `AppId = Literal[...]`, `adk.list_apps()`, `adk.ask(app_name, ...)`, and a host-side `adk.ask_many(...)`;
* an AST catalog scanner, lazy per-app runners, a 12-call limit per script, and a recursion guard.

Its stated reasons do not hold:

| Stated Reason | Validated Fact |
| :--- | :--- |
| `pyrefly` cannot check modules against a `Protocol`, so apps need a class | Wrong: `pyrefly 1.5.3` flags a module that breaks a `Protocol` (finding 13). |
| Partial-failure fan-out needs a host `ask_many` | Wrong: a `try`/`except` helper inside the script works today (finding 11). |
| Dispatch by name needs `adk.ask(app_name)` with `Literal` types | Wrong: a dict of imported apps works today (finding 11). |
| `Literal` types add typo protection | Already exists: `from adk import <typo>` fails the type check. |
| Shared code cannot live in `adk_apps/_shared/` | Partly true (finding 12). It only matters once apps share code. |

Its cost: two contracts for one thing (an ABC and a Protocol), generated `Literal` and `TypedDict` stubs, an AST scanner that resolves variables across several agent classes, lazy runner lifecycles, and a host batch API that bypasses the suspension cap and therefore needs its own call limit. It would serve two apps that share about 15 lines of setup each. The project spec also lists "speculative abstractions" as a non-goal.

What survives, in existing files: the new model default and retries (**H9**, finding 10), broken-app isolation (**H3**), and the `safe()` fan-out recipe (**F4**).

**When to revisit:** when several apps share real code (tools, prompts, model setup), add a top-level sibling package next to `adk_apps/`, not inside it (finding 12). Type-check app modules against one `Protocol`; no ABC is needed.

### Why a Mandatory "Orchestrator ADK Agent" Is Rejected

Inserting a central ADK router agent (`coding agent → orchestrator ADK LLM → worker ADK LLMs → orchestrator → coding agent`) adds a second orchestrator:

1. **`AgentTool` re-generates inputs:** `AgentTool.run_async` takes the sub-agent input from the router model's `args["request"]` string (`google/adk/tools/agent_tool.py:285-286`), and runs the sub-agent in a fresh `InMemorySessionService`. File contents would be paid output tokens written by the router and could be truncated. Monty passes `Path("/src/...").read_text()` verbatim.
2. **Single-parent rule:** attaching an app's `root_agent` to another agent's `sub_agents` when it already has a parent raises a `pydantic` `ValidationError` ("already has a parent agent", `google/adk/agents/base_agent.py:771-779`).
3. **Extra serial model round-trips and a single point of failure** (reasoning, not measured).

The coding agent stays the only orchestrator, and deterministic Python in `pydantic-monty` does the fan-out.

---

## 1. Hardening, Performance & Stability

| # | Status | Issue | Evidence / Location | Validated Solution | Impact / Effort | Priority |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **H9** | **Confirmed — Refined** | The default model `gemini-2.5-flash` is deprecated and silently runs as `gemini-3.5-flash-lite`. String model names also get no retries (finding 10). | `adk_apps/reviewer/agent.py`, `adk_apps/architect/agent.py`, `.env.example`, `README.md`, `tests/test_sandbox_bridge.py`, `.github/skills/adkbox-app-and-bridge-dev/SKILL.md`, `_docs/adkbox_spec.md` | Change the default name in every listed file. In each app, pass `Gemini(model=MODEL_NAME, retry_options=types.HttpRetryOptions(attempts=3, initial_delay=1.0, max_delay=8.0))`. No shared package. **Done:** default `gemini-3.8-flash` (see [Decision](#decision-default-model)). `resolve_model()` wraps only names that ADK's model registry maps to `Gemini`; other names (for example LiteLLM ones) pass through unchanged. | High / Low | **Done** |
| **H1** | **Confirmed** | A missing API key prints 139 stderr lines; only the last 2 help. | Finding 4; `main()` in `agent_bridge/run_adk_sandbox.py` | In `main()`, set the `google_adk` and `google_genai` loggers above `CRITICAL` with a `NullHandler` and `propagate = False`, unless `ADKBOX_DEBUG=1`. Write no log files by default. **Done:** `configure_sdk_logging()`; a no-key run now prints 3 stderr lines (measured). | High / Low | **Done** |
| **H2** | **Confirmed — Refined** | The missing-key error gives no setup hint. | Finding 3; `agent_bridge/adk_adapter.py` | **Done, in a different place:** the composition root appends `Hint: Copy .env.example to .env and set GOOGLE_API_KEY.` when the error text contains "No API key was provided". `.env` knowledge belongs to the composition root, not the adapter, and the hint then also covers injected gateways. | High / Low | **Done** |
| **H3** | **Confirmed — Refined** | One broken app crashes every run. | Finding 5; `discover_adk_apps` in `agent_bridge/adk_adapter.py` | Wrap each app import and check in `try`/`except (Exception, SystemExit)`. Return the broken apps and their errors next to the healthy apps. The composition root prints one stderr line per broken app. A script that imports a skipped app then fails the type check, and that line explains why. **Done:** `discover_adk_apps()` returns `DiscoveredApps(apps, failures)`; stderr shows `[App Skipped] <app>: <error>`, with API keys redacted. | High / Low | **Done** |
| **H5** | **Confirmed** | Output overflow reports `MemoryError` and returns up to 57,344 bytes of partial stdout. | Finding 6; `agent_bridge/monty_adapter.py` | Match `> {quota.max_output_bytes} bytes` in the error text and report `[Output Limit Exceeded]`. Keep only the head and tail (1 KiB each) of the partial stdout. **Done, narrower:** truncation applies only to output overflow. After other failures the partial output is already under the cap and may hold paid replies, so it is kept whole. | High / Low | **Done** |
| **H10** | **Confirmed** | Limit and type errors give no self-correction hint. | Probes above; `agent_bridge/monty_adapter.py` | **Done**; the final texts are in `_RUNTIME_HINTS` in `agent_bridge/monty_adapter.py`. Plan: append one `Hint:` line. Suspension limit: "Each ask() call counts, also inside asyncio.gather. Make fewer calls or split the work across runs." CPU limit: "Move heavy work out of the script." Output limit: "Print a short summary." Unknown `adk` import: "Available adk apps: ...". | Medium / Low | **Done** |
| **H4** | **Confirmed — Refined** | No wall-clock limit per script. Worst case: about 98 sequential calls × the 120 s per-call timeout. | `HostCallPolicy` in `agent_bridge/domain.py`; `run_script` in `agent_bridge/run_adk_sandbox.py` | **Done:** `SandboxQuota.max_wall_duration_secs` (default `600 s`, env `ADK_SCRIPT_TIMEOUT_SECS`) with `asyncio.timeout` around `feed_run` in the Monty adapter, so output printed before the timeout is kept and the error reads `[Script Timeout]`; cancellation is clean (finding 14). Cut the 12-call limit (finding 15 already caps calls), the empty-prompt guard, the `ADKBOX_ACTIVE` recursion guard (scripts cannot start processes; the apps have no tools), and the teardown timeout (no hang observed). | Medium / Low | **Done** |
| **H6** | **Confirmed** | The `.env` guard checks only the top folder of a mount. A nested `.env` is readable. | `validate_disjoint_mounts` in `agent_bridge/domain.py`; probe printed `NESTED_KEY=abc123` | Walk each mount and refuse `.env` and `.env.*` files at any depth, except `.env.example`. **Done:** scans every subfolder, ignores letter case, and allows `.env.sample`, `.env.template`, and `.env.dist`. The optional extra patterns (`*.pem`, `*.key`, `id_rsa*`, `*credentials*.json`) are **Deferred** until a mount needs them. | Medium / Low | **Done** |
| **H8** | **Addressed** | Prompt injection through `/src` text that comes back in `ask()` replies. | `AGENTS.md`, `.github/` | Keep the rule that `ask()` replies are untrusted advice. | Medium / Low | **Done** |
| **H7** | **Deferred** | Sandbox Mode can call every discovered app. An app with host tools runs them with host privileges. | Threat model in `_docs/adkbox_spec.md` | Add a short note to the threat model with **A1**. Add an `ADKBOX_APPS` allowlist only when a privileged app exists. | Medium / Low | **Deferred** |
| **H11** | **Confirmed — Refined** | The ADK import dominates CLI start time. | Finding 7 | No change: every run that calls a model pays the import anyway. | Low / Medium | **Cut** |
| **H12** | **Confirmed** | `validate_sandbox_request` runs twice per run. | `run_script` in `agent_bridge/run_adk_sandbox.py`; `RunSandboxScriptUseCase` in `agent_bridge/application.py` | After **H6** each validation walks the mounts; one walk of `src/` takes about 0.01 ms (measured), so running it twice stays cheap. No change: the second check costs microseconds and keeps the use case safe when it is called without `run_script`. | Low / Low | **Cut** |

## 2. Architecture & Codebase Modernization

| # | Status | Issue | Evidence / Location | Validated Solution | Impact / Effort | Priority |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **A1** | **Confirmed** | The spec embeds a verbatim copy of each source file (2,176 lines on `2026-12-22`). Every code change must also be copied into it. | `_docs/adkbox_spec.md` | **Done:** the spec is a design doc (about 500 lines) with an implementation map that links to the source files, plus the outer-sandbox settings and the host-tool threat (**H7**). Do it **before** the other Phase 1 work: every Phase 1 fix touches an embedded file. Then update the sync rules in `.github/instructions/testing-and-docs.instructions.md`, `.github/skills/adkbox-app-and-bridge-dev/SKILL.md`, and `CLAUDE.md`. | Medium / Low | **Done** |
| **A7** | **Confirmed** | Windows support is documented but untested in CI. | No `.github/workflows/` | GitHub Actions on `macos-latest`, `windows-latest`, and `ubuntu-latest`: `uv sync`, `ruff check`, `ruff format --check`, `pyrefly check`, `pytest -W error -m "not live"`, and one CLI smoke test. **Done:** `.github/workflows/ci.yml`, plus a Python 3.12 job on Linux. The local 3.12 run found one test that relied on 3.13 frame cleanup (ADK's `Runner` keeps its last cancellation traceback on 3.12); the test now checks lock cleanup before the failing call. | High / Low | **Done** |
| **A8** | **Confirmed — Refined** | Model, `.env`, and factory setup repeat in each app. The retry and per-app `.env` fixes made this block longer. | `adk_apps/reviewer/agent.py`, `adk_apps/architect/agent.py` | Keep the per-app setup. The `adk_core/` shared kernel is cut (see [Rejected Design](#rejected-design-adk_core-shared-kernel--option-2-a8-f4)). | Low / High | **Cut** |
| **A5** | **Confirmed — Refined** | A built wheel would install a top-level package named `src`. | `packages = ["adk_apps", "agent_bridge", "src"]` in `pyproject.toml` | No change: the editable install puts the repository root on `sys.path`, and the project is not published. Revisit before publishing a wheel. | Low / Low | **Cut** |
| **A2** | **Cut (YAGNI)** | `ErrorKind(StrEnum)` on `ExecutionOutcome`. | Only needed for `--json` (**F3**). | Coding agents read plain stdout, stderr, and exit codes `0` / `1` / `2`. | Low / Medium | **Cut** |
| **A3** | **Cut (YAGNI)** | `HostConfig` dataclass. | Only needed for many new environment variables. | The few remaining settings fit in `run_adk_sandbox.py`. | Low / Low | **Cut** |
| **A4** | **Cut (YAGNI)** | Split `AdkRunnerGateway.ask()` into helper methods. | One cohesive method in `agent_bridge/adk_adapter.py`. | Keep it whole. | Low / Low | **Cut** |
| **A6** | **Cut (YAGNI)** | Split `tests/test_sandbox_bridge.py` into several files. | One clean test file. | Revisit when the file gets hard to navigate. | Low / Low | **Cut** |

## 3. Developer & Coding-Agent UX

| # | Status | Issue | Evidence / Location | Validated Solution | Impact / Effort | Priority |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **U8** | **Confirmed** (new) | The docs tell agents to "batch calls with `asyncio.gather`" to avoid `suspension limit 100 exceeded`. That does not help: each call counts, also inside `gather` (finding 15). | `README.md` troubleshooting table; exit-code table in `.github/skills/adkbox-sandbox-orchestration/SKILL.md` | Replace the advice with: "Each ask() call counts toward the limit, also inside asyncio.gather. Make fewer calls or split the work across runs." | Medium / Low | **Done** |
| **U1** | **Confirmed — Refined** | The runner blocks when stdin is an interactive terminal, and ignores `-c`. | Finding 14; `main()` in `agent_bridge/run_adk_sandbox.py` | If `sys.stdin.isatty()`, print short usage (macOS and PowerShell forms) and exit `2`. `-c "<code>"` support is deferred: it would simplify VS Code auto-approval, but it changes the documented command. | High / Low | **Done** (`-c`: **Deferred**) |
| **U6** | **Confirmed** | Two `README.md` gaps remain. | `README.md` troubleshooting table | After **H5**, change the output-limit row to the new message. Note that `adk web` sessions and Sandbox Mode sessions are separate. | Low / Low | **Done** |
| **U2** | **Addressed** | `session_id` lasts for one script run. | `README.md`, `AGENTS.md`, `.github/` | Done. Cross-run sessions are **F2**. | High / Low | **Done** |
| **U7** | **Addressed** | Claude Code reads `CLAUDE.md`. | `CLAUDE.md` | Done on `2026-12-22`: `CLAUDE.md` is a full guide (commands, run flow, test and sync rules). It refers to `AGENTS.md` instead of importing it, because Claude Code already loads `AGENTS.md`. `README.md` lists it. | Medium / Low | **Done** |
| **U3** | **Deferred** | No short console command. | No `[project.scripts]` in `pyproject.toml` | `adkbox = "agent_bridge.run_adk_sandbox:main"` would work, but changing the documented command touches `AGENTS.md`, the README auto-approve patterns, and the `.github/` prompts and skills. | Low / Low | **Deferred** |
| **U4** | **Cut (YAGNI)** | `--doctor` CLI flag. | Turns a single-purpose filter into a multi-mode CLI. | `uv run pytest` checks the stack; **H1** and **H2** report a missing key clearly. | Low / Medium | **Cut** |
| **U5** | **Cut (YAGNI)** | `--apps` CLI flag and an `AGENTS.md` sync script. | Discovery and type stubs are already automatic. | The only manual step for a new app is one line in `AGENTS.md`. | Low / Low | **Cut** |

## 4. Competitive Gaps & Feature Expansion

| # | Status | Opportunity | Why It Matters | Validated Solution | Impact / Effort | Priority |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **F4** | **Confirmed — Refined** | Fan-out that survives one failure, and dispatch by name. | With a plain `asyncio.gather`, one failed or timed-out call ends the script, and the other paid replies are lost (measured). | Document the `safe()` recipe below in `AGENTS.md` and `.github/skills/adkbox-sandbox-orchestration/SKILL.md`. Cut the host `ask_many` (it bypasses the call cap, finding 15), `Literal`-typed `adk.ask(app_name)`, `adk.list_apps()`, and the AST catalog (finding 11). Defer the universal `/adkbox` Copilot prompt. | Medium / Low | **Done** (docs only) |
| **F2** | **Deferred** | Opt-in persistent sessions (`ADKBOX_SESSION_DB`). | Memory across separate runs ("now verify my fix"). | Use `google.adk.sessions.sqlite_session_service.SqliteSessionService(db_path)`; no extra packages and no close hook for a file database (finding 2). Build it when cross-run memory is needed. | High / Medium | **Deferred** |
| **F7** | **Deferred** | Configurable extra read-only mounts (`ADKBOX_EXTRA_MOUNTS`). | Review `/tests` or `/docs` without editing `DEFAULT_READ_ONLY_MOUNTS`. | Reuse `validate_disjoint_mounts` and the **H6** scan. Build it when mounts change often. | Medium / Low | **Deferred** |
| **F8** | **Addressed** | Agent skill packaging. | Copilot skills exist in `.github/skills/`. | Mirror to `.agents/skills/` only if another harness needs skills beyond `AGENTS.md`. | Low / Low | **Done** (mirror: **Deferred**) |
| **F1** | **Cut (YAGNI)** | Usage summary, `--stats`, and a call/token budget engine. | The suspension cap bounds calls per script; AI Studio spend limits bound cost. | Optionally log token usage under `ADKBOX_DEBUG=1` (finding 8). | Low / Medium | **Cut** |
| **F3** | **Cut (YAGNI)** | `--json` output flag. | Agents read plain stdout and exit codes; JSON escaping wastes tokens. | Cut with **A2**. | Low / Low | **Cut** |
| **F5** | **Cut (YAGNI)** | `ask_json(prompt)`. | `json.loads(await app.ask(...))` works inside scripts (measured). | Scripts parse JSON themselves. | Low / Medium | **Cut** |
| **F6** | **Cut (YAGNI)** | `.adkbox/runs/*.jsonl` run logger. | Adds disk writes, rotation, and a risk of persisting secrets. | Use `ADKBOX_DEBUG=1` or `uv run adk web adk_apps` for traces. | Low / Low | **Cut** |

**F4 recipe** (measured: one call timed out, the other reply survived, exit `0`):

```python
import asyncio
from adk import architect, reviewer

apps = {"reviewer": reviewer, "architect": architect}


async def safe(name: str, prompt: str) -> str:
    try:
        return await apps[name].ask(prompt)
    except Exception as exc:
        return f"ERROR {name}: {exc}"


print(await asyncio.gather(safe("reviewer", "..."), safe("architect", "...")))
```

### Deliberately Excluded (Preserves Product Identity)

* The `adk_core/` shared kernel and the Option 2+++ sandbox API (see [Rejected Design](#rejected-design-adk_core-shared-kernel--option-2-a8-f4)).
* A mandatory orchestrator ADK app.
* MCP servers, A2A servers, or `uvicorn` HTTP bridges.
* Cloud microVM or container backends (E2B, Daytona, Docker, Kubernetes).
* Arbitrary host functions or network access inside Monty.
* A custom web dashboard (`adk web adk_apps` covers the standalone UI).

---

## Prioritized Implementation Roadmap

### Phase 1 — Small Fixes in Existing Files (Done)

0. **Trim the spec first (A1):** otherwise every fix below must also be copied into `_docs/adkbox_spec.md`.
1. **Model default and retries (H9, finding 10):** see the [Decision](#decision-default-model).
2. **Quiet ADK logs and a missing-key hint (H1, H2).**
3. **Broken-app isolation in discovery (H3).**
4. **Output-limit message, truncated partial output, hints, and doc fixes (H5, H10, U6, U8).**
5. **One wall-clock timeout per script (H4).**
6. **Recursive `.env` scan for mounts (H6).**
7. **Usage message and exit `2` when stdin is a terminal (U1).**
8. **Document the `safe()` fan-out recipe (F4).**

Each code fix gets an offline test (`FakeAgentGateway` or `DeterministicFakeLlm`) and passes `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyrefly check`, and `uv run pytest -W error`.

### Phase 2 — Cross-Platform CI (Done)

1. **A7:** GitHub Actions on macOS, Windows, and Linux running the quality gates and one CLI smoke test.

### Decision: Default Model

**Decided `2026-12-22`:** `gemini-3.8-flash`. `ADK_MODEL` in `.env` overrides it.

| Option | Trade-off |
| :--- | :--- |
| `gemini-3.8-flash` (**recommended**) | Newest stable Flash model on the models page, with no shutdown date. Google describes it for software engineering and agent work, which fits `reviewer` and `architect`. Costs more than Lite. Google calls it "previous-generation", so re-check the models page before the change. |
| `gemini-3.6-flash` | Stable, with no shutdown date, but older. |
| `gemini-3.5-flash-lite` | Cheapest, and what users get today through the rerouting. Weakest reviews. |

### Deferred (Build Only When Needed)

* **F2** — persistent `SqliteSessionService` sessions via `ADKBOX_SESSION_DB`.
* **F7** — `ADKBOX_EXTRA_MOUNTS`.
* **H7** — `ADKBOX_APPS` allowlist, when a privileged host-tool app exists.
* **U1** — `-c "<code>"` support.
* **U3** — `adkbox` console command.
* **F4** — universal `/adkbox` Copilot prompt.
* **F8** — `.agents/skills/` mirror.

### Cut / Rejected (Anti-Over-Engineering)

* **A8** and the **F4** host API: the `adk_core/` shared kernel, `adk.ask_many`, `Literal`-typed `adk.ask`, `adk.list_apps`, and the AST catalog.
* The **H4** extras: the 12-call limit, the empty-prompt guard, the recursion guard, and the teardown timeout.
* **H11** (lazy ADK import), **H12** (single validation), and **A5** (package rename).
* **A2**, **A3**, **A4**, **A6**, **U4**, **U5**, **F1**, **F3**, **F5**, and **F6**.
* A mandatory orchestrator ADK app.

---

## Sources

* Gemini deprecations: [ai.google.dev/gemini-api/docs/deprecations](https://ai.google.dev/gemini-api/docs/deprecations) (redirects to `aistudio.google.com/docs/deprecations`)
* Gemini models: [ai.google.dev/gemini-api/docs/models](https://ai.google.dev/gemini-api/docs/models) (redirects to `aistudio.google.com/docs/models`)
* Cloudflare Code Mode: [blog.cloudflare.com/code-mode](https://blog.cloudflare.com/code-mode/) and [blog.cloudflare.com/code-mode-mcp](https://blog.cloudflare.com/code-mode-mcp/)
* Anthropic, "Code execution with MCP": [anthropic.com/engineering/code-execution-with-mcp](https://www.anthropic.com/engineering/code-execution-with-mcp)
* Pydantic Monty: [github.com/pydantic/monty](https://github.com/pydantic/monty), including `docs/limitations/asyncio.md` and `docs/limitations/builtins.md`
* Pydantic AI Code Mode: [github.com/pydantic/pydantic-ai-harness](https://github.com/pydantic/pydantic-ai-harness/tree/main/pydantic_ai_harness/code_mode)
* SDK source: installed `google-adk 2.17.1` and `google-genai 3.12.0` under `.venv/lib/python3.13/site-packages`
