# ADK Box (`adkbox`): Validated Findings, Implementer Review & Recommendations

> **Date:** `2026-12-22`
> **Method:** Read-only audit of all 41 repository files, installed SDK source inspection under `.venv/lib/python3.13/site-packages`, live `AsyncMonty` / `ty` / `pyrefly` / CLI subprocess probes, and official Google Gemini & Cloudflare documentation verification. No existing repository files were modified during the original audit.

## Corrections After Re-Validation (2026-12-22)

Each point below was tested again against the installed packages and the current code. The text further down keeps the original claims; corrected ones carry a **Correction** note.

**Decision:** Option 1 is the chosen path. `adk_core/`, `adk.APPS`, and `adk.ask()` are not built. With two apps, they add a package and a second way to call apps for little gain. Reconsider them at about four apps, or when apps need shared tools.

| Topic | Result of the new check | Status |
| :--- | :--- | :--- |
| Shutdown error of an app escapes as a traceback | Confirmed. The script's output was lost too. | **Fixed:** `[App Cleanup Failed]` notice. The exit code stays unchanged, because exit `1` would make an agent rerun paid calls. |
| Reply with only whitespace counts as an answer | Confirmed. | **Fixed:** raises `returned no text`. |
| CI does not test the Windows PowerShell pipe | Confirmed. | **Added** in `ci.yml`. It has not run yet, because the project has no commits. |
| `AGENTS.md` can miss a new or renamed app | Confirmed: no test compared the two. | **Fixed:** a test compares `AGENTS.md` with the discovered apps. |
| `MODEL_NAME` is read once, at import | Confirmed, but each run starts a new process, so a changed `.env` always applies. | **Not changed:** no user-visible effect. |
| `adk.APPS` costs no suspension; a function call costs one | Confirmed. | Not needed for Option 1. |
| Main example of the Option 2 blueprint | **Fails its own type check.** `APPS: tuple[dict[str, str], ...]` gives `str` where `adk.AppId` is required. A `TypedDict` with `name: AppId` passes. | Corrected below. |
| `resolve_app_model` keeps `ADK_MODEL` per app | **Not under `adk web`.** It still reads `os.getenv("ADK_MODEL")`, which ADK fills from another app's `.env`. The current code has the same limit. | **Documented:** keep `ADK_MODEL` in the shared `.env`. |
| `resolve_app_model` replaces the per-app `.env` code | **It drops the load of the shared `.env`.** ADK stops at the first `.env` it finds, so an app with its own `.env` would miss the shared `GOOGLE_API_KEY`. | Corrected below. |
| `getattr` raises `AttributeError` with `type_check=False` | **Wrong.** `getattr(adk, "reviewer")` works there. With the type check, which adkbox always uses, it fails. | Corrected below. |
| `/adkbox` prompt file | **Outdated.** Copilot sessions in VS Code do not run prompt files. | Use a skill in `.github/skills/` instead. |

## Validation Environment

| Component | Installed Version / Setting |
| :--- | :--- |
| Python | CPython `3.13.15` (`requires-python >= 3.12`, static target `3.12`) |
| `google-adk` | `2.17.1` |
| `google-genai` | `3.12.0` |
| `pydantic-monty` | `1.7.0` |
| `pyrefly` | `1.5.3` |
| `ruff` | `0.17.8` |
| `pytest` | `9.2.0` |

## Executive Verdict

1. **Current Phase 1 & Phase 2 Hardening (`8.5 / 10` — Keep 100%):** All four quality gates pass cleanly (`ruff check`, `ruff format --check`, `pyrefly check` targeting Python 3.12, and `pytest -W error` with `50 passed, 2 skipped`). Standalone `AgentLoader("adk_apps")` returns `['architect', 'reviewer']`, all 4 JSON settings blocks in [`adkbox_spec.md`](./adkbox_spec.md) parse cleanly, and there are `0` broken relative Markdown links across the repository.
2. **Implementer Agent's Comments in [`adkbox_audit_and_roadmap.md`](./adkbox_audit_and_roadmap.md):** Its low-level SDK and runtime probes (Findings `#1`–`#10`, `#12`–`#15`) are **accurate and verified**. Cutting `BaseAdkApp(ABC)`, `export()`, the AST pre-import catalog scanner, lazy runner lifecycles, `adk.ask_many()`, and the 12-call host counter was the right anti-over-engineering decision. **However**, cutting 100% of `adk_core/` (`A8`) and all dynamic sandbox discovery/dispatch (`F4`) over-corrected—leaving 35 lines of duplicated boilerplate per app, zero static `Protocol` enforcement, no shared folder for cross-app ADK tools, and no zero-touch discovery inside Monty.
3. *(**Correction:** Option 1 was chosen instead.)* **Current Status of `adk_core/` + Dynamic Discovery (`0%` Implemented):** Neither `adk_core/` nor dynamic sandbox discovery/dispatch exists on disk today. **Recommended path: Option 2 — Lean `adk_core/` + Zero-Suspension `adk.APPS` & `adk.ask(AppId, ...)` + Targeted Bug/CI Fixes** (~70 lines total, zero `ABC` or AST-scanner ceremony).

---

## 1. Audit of Applied Codebase Changes (What Works Well)

Every Phase 1 and Phase 2 item marked **Done** in [`adkbox_audit_and_roadmap.md`](./adkbox_audit_and_roadmap.md) was verified directly against the current source and runtime probes:

| Item | Location | Verified Behavior | Verdict |
| :--- | :--- | :--- | :--- |
| **A1** | [`_docs/adkbox_spec.md`](./adkbox_spec.md) | Trimmed from ~2,176 lines of duplicated code to 497 lines with an Implementation Map linking directly to source files and the host-tool privilege note (**H7**). | **Keep** |
| **H9** | [`adk_apps/reviewer/agent.py`](../adk_apps/reviewer/agent.py), [`adk_apps/architect/agent.py`](../adk_apps/architect/agent.py), [`.env.example`](../.env.example) | Default updated to `gemini-3.8-flash`. `resolve_model()` checks `LLMRegistry.resolve(name)` and wraps `Gemini` models in `HttpRetryOptions(attempts=3, initial_delay=1.0, max_delay=8.0)`, passing non-Gemini identifiers through unchanged. Empty `ADK_MODEL=""` falls back cleanly. | **Keep** (refactor into `adk_core/`) |
| **H1 & H2** | [`agent_bridge/run_adk_sandbox.py`](../agent_bridge/run_adk_sandbox.py) | `configure_sdk_logging()` silences `google_adk` and `google_genai` (`CRITICAL + 1`, `NullHandler`, `propagate = False`) unless `ADKBOX_DEBUG=1`. `_with_setup_hint()` appends `Hint: Copy .env.example to .env and set GOOGLE_API_KEY.`. Missing-key stderr dropped from **139 lines** to **3 lines**. | **Keep** |
| **H3** | [`agent_bridge/adk_adapter.py`](../agent_bridge/adk_adapter.py), [`agent_bridge/run_adk_sandbox.py`](../agent_bridge/run_adk_sandbox.py) | `discover_adk_apps()` returns `DiscoveredApps(apps, failures)`, catches `(Exception, SystemExit)` per app, redacts secrets, and reports `[App Skipped] <app>: <error>` without breaking healthy apps. | **Keep** |
| **H4** | [`agent_bridge/domain.py`](../agent_bridge/domain.py), [`agent_bridge/monty_adapter.py`](../agent_bridge/monty_adapter.py), [`agent_bridge/adk_adapter.py`](../agent_bridge/adk_adapter.py) | Added `SandboxQuota.max_wall_duration_secs = 600.0` (`ADK_SCRIPT_TIMEOUT_SECS`) preserving pre-timeout `stdout` and returning `[Script Timeout]` (exit `1`). Reordered `AdkRunnerGateway.ask()` to `lock -> semaphore -> asyncio.timeout(call_timeout_secs)` so queue wait time does not consume the `120 s` call budget. | **Keep** |
| **H5, H10, U6, U8** | [`agent_bridge/monty_adapter.py`](../agent_bridge/monty_adapter.py), [`AGENTS.md`](../AGENTS.md), [`README.md`](../README.md), [`SKILL.md`](../.github/skills/adkbox-sandbox-orchestration/SKILL.md) | Distinguishes `64 KiB` output overflow (`> {quota.max_output_bytes} bytes`) from `32 MB` heap overflow; applies 1 KiB head/tail truncation only on output overflow; adds `Hint:` lines and `Available adk apps: ...`; fixes `asyncio.gather` suspension documentation; adds automated Monty stdlib doc+runtime parity tests. | **Keep** |
| **H6** | [`agent_bridge/domain.py`](../agent_bridge/domain.py) | `_find_secret_env_file()` recursively walks all subfolders (including `.git`, `.venv`, `node_modules`) case-insensitively (`.ENV`, `.Env.Local`), rejecting `.env` and `.env.*` while allowing `.example`, `.sample`, `.template`, and `.dist`. | **Keep** |
| **Reply Guard** | [`agent_bridge/adk_adapter.py`](../agent_bridge/adk_adapter.py) | `_COMPLETE_FINISH_REASONS` raises a clear `RuntimeError` on early stops (`MAX_TOKENS`, `SAFETY`, etc.) and thought-only replies. | **Keep** (+ `.strip()` fix) |
| **U1, U7, A7** | [`agent_bridge/run_adk_sandbox.py`](../agent_bridge/run_adk_sandbox.py), [`CLAUDE.md`](../CLAUDE.md), [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) | `read_piped_script()` detects `sys.stdin.isatty()`, prints macOS + PowerShell usage, and exits `2`. `CLAUDE.md` is complete and aligned. CI matrix tests `ubuntu-latest`, `macos-latest`, `windows-latest` (Python 3.13) plus `ubuntu-latest` (Python 3.12). | **Keep** (+ PowerShell CI step) |

---

## 2. Claim-by-Claim Verification of the Implementer Agent's Comments

Each key claim in [`adkbox_audit_and_roadmap.md`](./adkbox_audit_and_roadmap.md) was independently checked against installed SDK code, live runtime probes, and official documentation.

| Ref | Implementer Claim | Verdict | Verified Evidence & Analysis |
| :--- | :--- | :--- | :--- |
| **#1 (`H9`)** | `gemini-2.5-flash` does not `404`; since Dec 1, 2026 it auto-reroutes to `gemini-3.5-flash-lite`. `gemini-3.8-flash` is active stable Flash. | **Right** | Confirmed on official Gemini deprecation/models docs: `gemini-2.5-flash` routes to `gemini-3.5-flash-lite` (billed at Lite rates); `gemini-2.5-pro` routes to `gemini-3.8-flash`. Defaulting to `gemini-3.8-flash` avoids a silent downgrade to a Lite model. |
| **#2 (`F2`)** | `SqliteSessionService` needs no `google-adk[db]` extra; file DB needs no close hook. | **Right** | Confirmed in `google/adk/sessions/sqlite_session_service.py`: `aiosqlite` is a core dependency, and `close()` only closes `self._memory_conn` (`:memory:` databases). |
| **#3 (`H2`)** | GenAI checks the full auth matrix (`GOOGLE_API_KEY`, `GEMINI_API_KEY`, Vertex/Enterprise vars, ADC). | **Right** | Confirmed in `google/genai/_api_client.py`. Checking only `GOOGLE_API_KEY` before startup would falsely reject valid Vertex or `GEMINI_API_KEY` setups. |
| **#4 (`H1`)** | `tracing.py:260-263`, `_node_runner.py:205`, and `_metrics.py:815-816` cause 139 lines of stderr noise. | **Right** | Exact line numbers verified in `google-adk 2.17.1` source (`except ImportError:` yields inside tracing, `logger.exception(...)` hits `logging.lastResort`, missing token metadata logs warning). |
| **#5 & `H11`** | Per-app `try`/`except` handles broken apps; `import google.adk.runners` dominates startup (~`0.43 s` of ~`0.52 s`); AST catalog & lazy runners are unnecessary. | **Right** | Verified in `google/adk/runners.py`: `Runner.__aenter__` is simply `return self` (zero I/O or network calls). Cutting the AST pre-import scanner and lazy runner lifecycle state machine avoids fragile complexity. |
| **#6 (`H5`)** | `> 65536 bytes` distinguishes output overflow from `32 MB` heap overflow. | **Right** | Confirmed in `monty_adapter.py` and offline tests (`test_output_overflow_is_labeled_and_partial_output_cut_to_head_and_tail` and `test_heap_overflow_is_not_labeled_as_output_overflow`). |
| **#10 (`H9`)** | Plain `model="gemini-..."` strings get zero HTTP retries. | **Right** | Confirmed in `google/genai/_api_client.py:786-813`: `if options is None:` returns `tenacity.stop_after_attempt(1)`. With `HttpRetryOptions`, retried codes are `408, 429, 500, 502, 503, 504, 529`. |
| **#12** | `adk_apps/_shared/` breaks `adk run` and `adk api_server`; shared app code must be a top-level sibling package. | **Right** | Confirmed in `google/adk/cli/fast_api.py:269-272` and `agent_loader.py`: `adk web` uses `NestedAgentLoader` (`web=True`), whereas `adk api_server` (`web=False`) and `adk run` use `AgentLoader`, whose `_looks_like_agent_dir()` accepts any non-dot folder containing `__init__.py` as an agent. |
| **#15 (`U8`)** | Each awaited `ask()` counts as 1 Monty suspension even inside `asyncio.gather`; `adk.ask_many()` would bypass that cap. | **Right** | Confirmed. Cutting `adk.ask_many()` and the separate 12-call host counter preserves Monty's native ~98-call suspension bound cleanly. |
| **#13** | `pyrefly 1.5.3` *does* check a module against a `typing.Protocol`. | **Right, but unused** | Independently reproduced with `pyrefly check`: assigning a bad module to `AdkAppModule(Protocol)` fails with `[bad-assignment]`. That proves `BaseAdkApp(ABC)` + `export()` was redundant—**yet the implementer never added the `Protocol` check to the codebase.** |
| **#11 (`F4`)** *(**Correction:** `getattr` works with `type_check=False`; only the type check blocks it)* | Because `apps = {"reviewer": reviewer}` works in Monty, `adk.list_apps()` and `adk.ask(app_name)` are unnecessary. | **Over-corrected** | Only works when the coding agent *already knows every app name* from manual `AGENTS.md` edits. Because `getattr` fails in Monty `1.7.0` (both `MontyTypingError` with `type_check=True` and `AttributeError` with `type_check=False`), a script cannot dynamically discover and invoke a newly added app without `adk.APPS` + `adk.ask(app_name, ...)`. |
| **`A8` (`adk_core/`)** | Apps only repeat "~15 lines", so no shared package is needed. | **Inaccurate / Over-corrected** | `reviewer/agent.py` (68 lines) and `architect/agent.py` (66 lines) actually repeat **35 lines** (>50% of each file, plus a 3rd copy in `SKILL.md`), have no `Protocol` verification on `build_root_agent` / `build_app`, leave no ADK-loader-safe home for shared tools, and duplicate two subtle `.env` / caching bugs (Section 3, Discovery 2). |

*(Note: Cloudflare's Code Mode MCP post was also spot-checked and confirmed: replacing 2,500+ endpoints that would take `~1.17M` tokens with a small `search()`/`execute()` surface takes `~1,000` tokens.)*

---

## 3. New Empirical Discoveries & Subtle Gaps Found During Re-Validation

### Discovery 1 — Zero-Suspension `adk.APPS` vs. Suspension-Consuming `adk.list_apps()`

A new probe against `pydantic-monty 1.7.0` revealed an important runtime constraint that was missing from both prior audits:

* **Calling even a synchronous function (`def list_apps()`) on `ExternalModule` consumes 1 Monty suspension per call.** Probe result: running `for _ in range(15): adk.list_apps()` with `max_suspensions=10` failed with `MontyRuntimeError: RuntimeError: suspension limit 10 exceeded`.
* **Exposing an immutable data attribute (`adk.APPS: tuple[AppInfo, ...]`) on `ExternalModule` consumes `0` Monty suspensions.** Probe result: running `for _ in range(50): x = adk.APPS` with `max_suspensions=2` succeeded cleanly, because data attributes are serialized into the worker at `checkout()` time with zero host IPC round-trips.
* **Works with `0` apps (`Never`):** `APPS = ()`, `type AppId = Never` passes `ty` for reading `adk.APPS` and statically rejects any `await adk.ask("any", "hi")` call with `MontyTypingError`.
* **Single-script dynamic discovery + fan-out + typo safety:** Pairing `adk.APPS` (`AppInfo.name: AppId`, reading `description` straight from `app.root_agent.description`, verified present on `google.adk.workflow.BaseNode.model_fields`) with `await adk.ask(app_name: AppId, prompt: str, session_id: str | None = None) -> str` (`type AppId = Literal[...]`) lets scripts discover and dispatch dynamically without `getattr`, rejects literal typos statically via `ty`, and leaves `from adk import <app>; await <app>.ask(...)` 100% intact.

### Discovery 2 — Per-App `.env` Leaks & Import-Time `MODEL_NAME` Freeze (Mode A & Mode B)

* **Import-time `MODEL_NAME` freeze ([`reviewer/agent.py`](../adk_apps/reviewer/agent.py), [`architect/agent.py`](../adk_apps/architect/agent.py)):** `MODEL_NAME` is evaluated once at module import time. In-process callers that import `adk_apps.<app>.agent` before setting `ADK_MODEL` (or changing it in tests) get a stale cached model when calling `build_root_agent()`.
* **Cross-app env mutation in Mode B:** `for _key, _value in _APP_ENV.items(): if _key != "ADK_MODEL": os.environ.setdefault(_key, _value)` pushes every non-`ADK_MODEL` key from one app's `.env` into global `os.environ` in alphabetical discovery order, leaking settings to sibling apps.
* **Standalone Mode A behavior (`google/adk/cli/utils/envs.py:48-87`):** ADK's `load_dotenv_for_agent()` walks upward from `adk_apps/<app>` and stops at the first `.env` it finds (`adk_apps/<app>/.env`), running `load_dotenv(..., override=True)` into `os.environ`—skipping `<repo>/.env` and overwriting `ADK_MODEL` for subsequent apps when `<repo>/.env` omits `ADK_MODEL`. Centralizing `resolve_app_model(app_file)` in `adk_core/` keeps `ADK_MODEL` resolution dynamic and uniform in one place.

### Discovery 3 — Two Small Bridge Edge Cases

1. **Unredacted teardown errors ([`agent_bridge/run_adk_sandbox.py`](../agent_bridge/run_adk_sandbox.py)):** `async with AdkRunnerGateway(...) as adk_gateway:` sits outside `try / except Exception`. If an `App` plugin or toolset raises during `Runner.close()` (`__aexit__`), it produces an unredacted traceback instead of returning a clean `ExecutionOutcome(exit_code=ExitStatus.RUNTIME_ERROR)`.
2. **Whitespace-only replies ([`agent_bridge/adk_adapter.py`](../agent_bridge/adk_adapter.py)):** `if not last_final_text:` checks the raw joined string without `.strip()`, so a whitespace-only reply (`"  \n "`) passes silently instead of raising `"returned no text"`.

### Discovery 4 — Windows CI Smoke Step & Git Staging Drift

1. **Windows CI smoke step ([`.github/workflows/ci.yml`](../.github/workflows/ci.yml)):** The smoke step sets `shell: bash` and calls `uv run --frozen python -m agent_bridge.run_adk_sandbox` on all platforms. On `windows-latest`, this leaves the documented Windows PowerShell here-string pipe into `.venv\Scripts\python.exe -m agent_bridge.run_adk_sandbox` untested.
2. **Unstaged Markdown edits:** `git status --short` currently shows 10 `.md` files in `AM` state (staged index + unstaged working-tree edits) alongside the initial staged repository files. Run `git add` before committing so the latest documentation updates are included.

---

## 4. Options Matrix & Validated Recommendation

| Option | Summary | Pros | Cons / Trade-Offs |
| :--- | :--- | :--- | :--- |
| **Option 1 — Status Quo + Bug Fixes Only (chosen)** | Keep `adk_core/` and dynamic discovery cut; fix dynamic `MODEL_NAME`, `.strip()`, teardown `try/except`, PowerShell CI smoke step, and add an `AGENTS.md` drift test. | Minimal diff (~25 lines); no new package or sandbox attributes. | Every new ADK app still duplicates ~35 lines of `.env`/retry code; no `Protocol` contract check; no ADK-loader-safe shared tools folder; coding agents remain limited to static `AGENTS.md` app names. |
| **Option 2 — Lean `adk_core/` + Zero-Suspension `adk.APPS` & `adk.ask(AppId, ...)` (original recommendation, not chosen)** | Keep 100% of current Phase 1/2 hardening; **skip** all heavy Option 2+++ machinery (`ABC`, `export()`, AST scanner, lazy runners, `ask_many`, 12-call cap); add flat `adk_core/` + `adk.APPS` / `adk.ask(AppId, ...)` + `/adkbox` prompt + targeted bug/CI fixes. | Eliminates ~35 lines of per-app boilerplate, enforces `AdkAppModule(Protocol)` statically & at runtime, gives shared ADK tools a loader-safe home, enables zero-suspension single-script discovery + typo safety, and keeps total new code to **~70 lines**. | Adds one small top-level package (`adk_core` in `pyproject.toml`) and one `app_catalog` property on `AgentGatewayPort`. |
| **Option 3 — Full Original Option 2+++ (Rejected)** | Re-introduce `BaseAdkApp(ABC)` + `Protocol` + 5-tuple `export()`, AST catalog scanner, lazy runner lifecycle, `adk.ask_many()`, and 12-call host cap. | Maximum host-side helpers. | **Over-engineered:** duplicates `ABC` + `Protocol`, adds fragile AST variable resolution when startup is already `0.52 s`, and `ask_many` bypasses Monty's built-in 100-suspension cap. |

### Original Blueprint: Option 2 (~70 Lines Total, Not Chosen)

#### 1. `adk_core/__init__.py` — Single Shared Helper & `Protocol` Contract

* Top-level sibling package next to `adk_apps/` (safe under `adk web`, `adk run`, and `adk api_server`).
* Zero imports from `agent_bridge`, `src`, or `pydantic_monty` (mechanically enforced by AST tests). `agent_bridge` never imports `adk_core` either, preserving strict bounded-context isolation.
* Shared ADK tools can be placed in `adk_core/tools.py` later when multiple apps actually need them (no empty placeholder file needed now).

```python
from __future__ import annotations

import os
from pathlib import Path
from typing import Protocol, runtime_checkable

from dotenv import dotenv_values
from google.adk.agents import Agent
from google.adk.apps import App
from google.adk.models import BaseLlm, Gemini
from google.adk.models.registry import LLMRegistry
from google.genai import types

DEFAULT_MODEL = "gemini-3.8-flash"
DEFAULT_RETRY_OPTIONS = types.HttpRetryOptions(attempts=3, initial_delay=1.0, max_delay=8.0)


@runtime_checkable
class AdkAppModule(Protocol):
    @property
    def root_agent(self) -> Agent: ...

    @property
    def app(self) -> App: ...

    def build_root_agent(self, model: str | BaseLlm | None = None) -> Agent: ...

    def build_app(self, model: str | BaseLlm | None = None) -> App: ...


def resolve_app_model(app_file: str | Path, default: str = DEFAULT_MODEL) -> str | BaseLlm:
    """Resolve an app's model dynamically without leaking `ADK_MODEL` into `os.environ`."""
    app_env = dotenv_values(Path(app_file).resolve().parent / ".env")
    name = app_env.get("ADK_MODEL") or os.getenv("ADK_MODEL") or default
    try:
        llm_class = LLMRegistry.resolve(name)
    except ValueError:
        return name
    return Gemini(model=name, retry_options=DEFAULT_RETRY_OPTIONS) if llm_class is Gemini else name
```

> **Correction:** This helper does not load the shared `.env`, and it does not stop the `adk web` model leak. See the corrections table at the top.

*(Note: when an app also uses non-`ADK_MODEL` variables in its own `.env`, keep them scoped rather than mutating global `os.environ` via `setdefault` across unrelated apps.)*

#### 2. Slimmed `adk_apps/<app>/agent.py` (~25 Lines)

```python
from __future__ import annotations

from google.adk.agents import Agent
from google.adk.apps import App
from google.adk.models import BaseLlm

from adk_core import resolve_app_model


def build_root_agent(model: str | BaseLlm | None = None) -> Agent:
    return Agent(
        name="code_reviewer",
        model=resolve_app_model(__file__) if model is None else model,
        description="Reviews source code for bugs, invariant gaps, and boundary leaks.",
        instruction="...",
    )


def build_app(model: str | BaseLlm | None = None) -> App:
    return App(name="reviewer", root_agent=build_root_agent(model=model))


root_agent = build_root_agent()
app = App(name="reviewer", root_agent=root_agent)
```

In `tests/test_sandbox_bridge.py`, add a static `pyrefly`-checked assignment (and `isinstance` check) verifying every discovered app module satisfies `AdkAppModule`.

#### 3. Zero-Suspension `adk.APPS` + `adk.ask(app_name: AppId, ...)` in `agent_bridge/`

* **`agent_bridge/domain.py`:** Add frozen Value Object `AppCatalogEntry(name: AppName, description: str)`.
* **`agent_bridge/ports.py`:** Add `@property def app_catalog(self) -> tuple[AppCatalogEntry, ...]: ...` on `AgentGatewayPort` (reading `app.root_agent.description` in `AdkRunnerGateway`).
* **`agent_bridge/monty_adapter.py`:** Expose `APPS` (serialized `tuple[dict[str, str], ...]`, **0 suspensions**; **Correction:** the stub must type each entry as a `TypedDict` with `name: AppId`, or the example below fails the type check) and `ask(app_name, prompt, session_id=None)` alongside the existing `adk.<app>.ask(...)` submodules:

```python
import asyncio
import adk

selected = [app["name"] for app in adk.APPS if "security" in app["description"].lower()]


async def safe(name: adk.AppId, prompt: str) -> str:
    try:
        return await adk.ask(name, prompt)
    except Exception as exc:
        return f"ERROR {name}: {exc}"


replies = await asyncio.gather(*(safe(name, "Audit /src") for name in selected))
print("\n".join(replies))
```

* Generated `adk.pyi` stub handles `0` apps (`type AppId = Never`) and `N` apps (`type AppId = Literal["architect", "reviewer", ...]`) seamlessly, catching literal typos statically via `ty`.

#### 4. Targeted Polish (Small, Independent Fixes)

1. Wrap `async with AdkRunnerGateway(...)` in `agent_bridge/run_adk_sandbox.py` so `__aexit__` teardown errors return redacted `ExecutionOutcome(exit_code=ExitStatus.RUNTIME_ERROR)`.
2. Change `if not last_final_text:` to `if not last_final_text.strip():` in `agent_bridge/adk_adapter.py`.
3. Add a PowerShell smoke step on `windows-latest` in `.github/workflows/ci.yml` exercising `.venv\Scripts\python.exe -m agent_bridge.run_adk_sandbox` via a PowerShell here-string pipe.
4. *(**Correction:** outdated; Copilot sessions do not run prompt files.)* Add a lean `.github/prompts/adkbox.prompt.md` (`/adkbox`) that reads `adk.APPS` in one script to select and run matching apps automatically.
5. Update `pyproject.toml` (`packages = ["adk_core", "adk_apps", "agent_bridge", "src"]`, `known-first-party`, `project-includes`), `AGENTS.md`, `CLAUDE.md`, `README.md`, `_docs/adkbox_spec.md`, and `.github/` instructions/skills together.

### Implementation Verification Checklist

- [ ] `uv run ruff check .` passes with `0` issues.
- [ ] `uv run ruff format --check .` passes with `0` reformats (including fenced Python blocks in `.md`).
- [ ] `uv run pyrefly check` passes with `0` errors on Python `3.12` target.
- [ ] `uv run pytest -W error` passes offline (including new tests for `adk_core` isolation, `AdkAppModule`, dynamic `resolve_app_model`, `adk.APPS` zero-suspension access, `adk.ask` typo rejection, `0`-app `Never` stub, whitespace-only replies, and gateway teardown error redaction).
- [ ] Standalone `AgentLoader("adk_apps").list_agents()` returns `['architect', 'reviewer']` (no `adk_core` entry).
- [ ] Windows PowerShell smoke step verified on `windows-latest` in CI.
