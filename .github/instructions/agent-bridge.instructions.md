---
name: Hexagonal Sandbox Bridge & Reference Slice
description: Flat inward Hexagonal, Clean Architecture, and Tactical DDD boundaries for agent_bridge/ and src/.
applyTo: "agent_bridge/**,src/**"
---

# Hexagonal Sandbox Bridge & Reference Slice Rules (`agent_bridge/`, `src/`)

## Flat Inward Dependency Rings

AST tests in [tests/test_sandbox_bridge.py](../../tests/test_sandbox_bridge.py) verify the import boundaries below. They do not check `stdio` use:

- **`domain.py`:** Pure stdlib `@dataclass(frozen=True, slots=True)` Value Objects and invariants ("parse, don't validate"). Zero `os`, `dotenv`, `google`, or `pydantic_monty` imports.
- **`ports.py`:** Structural `typing.Protocol` interfaces importing only stdlib and `domain.py`. Do not use `abc.ABC` inheritance hierarchies or import adapters.
- **`application.py` / `service.py`:** Pure use-case orchestration importing only stdlib, `domain.py`, and `ports.py`. No `stdio`, `.env`, `os`, or SDK imports.
- **Driven adapters (`adk_adapter.py`, `monty_adapter.py`, `process_adapter.py`, `adapters.py`):** Implement ports without importing sibling adapters, `run_adk_sandbox.py`, `os`, or `dotenv`, and without writing directly to `sys.stdout` / `sys.stderr`.
- **Composition root (`agent_bridge/run_adk_sandbox.py`):** Sole module in `agent_bridge/` allowed to call `load_dotenv()`, read settings, and interact with `sys.stdin`, `sys.stdout`, and `sys.stderr`. It holds all keys, so it never imports ADK or an app.
- **Process of one app (`agent_bridge/app_worker.py`):** Loads one app and answers the runner over its own pipes. It reads no `.env`, and gets only the variables that the user names for this app.

## Anti-Ceremony & Safety Rules

- **Keep modules flat:** Do not introduce nested `domain/entities/`, `application/commands/handlers/`, DI containers, or redundant DTO mapper layers.
- **Cross-platform paths:** Anchor host filesystem paths to `Path(__file__).resolve().parent.parent` (never `Path.cwd()`), specify `encoding="utf-8"` explicitly, and avoid default `mkdir()` disk mutations.
- **Allowed apps:** Only the user decides which apps run, and which variables each one may read (`ADKBOX_ALLOWED_APPS`). Refuse a run before any app starts. Never print the text of a wrong entry, and never write a prompt, a reply or a key to `adkbox.log`.
- **Mount confinement:** Only expose disjoint, normalized, non-root read-only directories (default: `src` -> `/src`; the user adds more with `ADKBOX_EXTRA_MOUNTS`). The user chooses the folders: never let a script or a command option choose one. Never mount the repository root (`.`) or any directory containing a secret file at any depth (`validate_disjoint_mounts` enforces this with the names in `_SECRET_FILE_PATTERNS`; the names in `_ALLOWED_FILE_NAMES`, such as `.env.example` and the public `cacert.pem`, are allowed).
- **Python compatibility:** Target Python `>=3.12` (`ruff` and `pyrefly` enforce `3.12` compatibility, max line length `100`).
