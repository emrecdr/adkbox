from __future__ import annotations

import asyncio
import logging
import math
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TextIO

from dotenv import load_dotenv

from agent_bridge.adk_adapter import AdkRunnerGateway, discover_adk_apps
from agent_bridge.application import RunSandboxScriptUseCase, validate_sandbox_request
from agent_bridge.domain import (
    ExecutionOutcome,
    ExitStatus,
    HostCallPolicy,
    MountConfigurationError,
    ReadOnlyMount,
    SandboxQuota,
    SandboxRequest,
    redact,
)
from agent_bridge.monty_adapter import MontySandboxAdapter
from agent_bridge.ports import AgentGatewayPort

REPO_ROOT = Path(__file__).resolve().parent.parent
ADK_APPS_DIR = REPO_ROOT / "adk_apps"
DEFAULT_READ_ONLY_MOUNTS: tuple[tuple[str, str], ...] = (("src", "/src"),)

_SDK_LOGGER_NAMES = ("google_adk", "google_genai")
_API_KEY_NAMES = ("GOOGLE_API_KEY", "GEMINI_API_KEY")
_MISSING_KEY_MARKER = "No API key was provided"
_MISSING_KEY_HINT = "Hint: Copy .env.example to .env and set GOOGLE_API_KEY.\n"
_SAVE_AS_UTF8_HINT = (
    "Hint: Save it as UTF-8. Windows PowerShell 5.1 writes UTF-16 when you use `>` or `Out-File`.\n"
)
_USAGE = r"""Pipe a Python script into the runner, or pass the path of one UTF-8 `.py` file:

  macOS / Linux:
    .venv/bin/python -m agent_bridge.run_adk_sandbox <<'PY'
    from adk import reviewer
    print(await reviewer.ask("Reply with only the word READY."))
    PY

  Windows (PowerShell):
    $OutputEncoding = [Text.Encoding]::UTF8
    @'
    from adk import reviewer
    print(await reviewer.ask("Reply with only the word READY."))
    '@ | .venv\Scripts\python.exe -m agent_bridge.run_adk_sandbox
"""


class ScriptInputError(Exception):
    """The script could not be read. The message is ready to print on stderr."""


def _configure_utf8_stdio() -> None:
    """Ensure UTF-8 stdio across macOS and Windows PowerShell."""
    # Windows PowerShell can put a byte-order mark before piped text; `utf-8-sig` drops it.
    # `backslashreplace` keeps a message that quotes undecodable text, such as a file name.
    for stream, encoding, errors in (
        (sys.stdin, "utf-8-sig", "strict"),
        (sys.stdout, "utf-8", "backslashreplace"),
        (sys.stderr, "utf-8", "backslashreplace"),
    ):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding=encoding, errors=errors)


def configure_sdk_logging(*, debug: bool) -> None:
    """Keep Google ADK and GenAI log records off stderr unless `debug` is set."""
    if debug:
        return
    for name in _SDK_LOGGER_NAMES:
        logger = logging.getLogger(name)
        logger.setLevel(logging.CRITICAL + 1)
        logger.handlers[:] = [logging.NullHandler()]
        logger.propagate = False


def _read_script_file(path: Path) -> str:
    # Syntax errors quote the script, so only `.py` files are read, never a secret file.
    if path.resolve().suffix.lower() != ".py":
        raise ScriptInputError(f"The script file must end in .py: {path}\n\n{_USAGE}")
    try:
        return path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ScriptInputError(f"Cannot read the script file {path}: {exc.strerror}\n") from None


def read_script(args: Sequence[str], stdin: TextIO) -> str:
    """Return the script from the file named in `args`, or from piped `stdin`."""
    if len(args) > 1:
        raise ScriptInputError(f"Pass at most one script file.\n\n{_USAGE}")
    if not args and stdin.isatty():
        raise ScriptInputError(f"No script on stdin.\n\n{_USAGE}")
    try:
        return _read_script_file(Path(args[0])) if args else stdin.read()
    except UnicodeDecodeError:
        raise ScriptInputError(
            f"[Syntax Error]\nThe script is not UTF-8 text.\n{_SAVE_AS_UTF8_HINT}"
        ) from None


def _with_setup_hint(outcome: ExecutionOutcome) -> ExecutionOutcome:
    if _MISSING_KEY_MARKER not in outcome.stderr:
        return outcome
    return replace(outcome, stderr=f"{outcome.stderr}{_MISSING_KEY_HINT}")


def _positive_setting[T: (int, float)](name: str, parse: Callable[[str], T], default: T) -> T:
    """Read a number from the environment; the error names the setting to fix."""
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = parse(raw)
    except ValueError:
        value = None
    if value is None or not 0 < value < math.inf:
        kind = "whole number" if parse is int else "number"
        raise ValueError(f"{name} must be a positive {kind}.")
    return value


def _load_host_policy_from_env() -> HostCallPolicy:
    default = HostCallPolicy()
    return HostCallPolicy(
        max_concurrency=_positive_setting("ADK_MAX_CONCURRENCY", int, default.max_concurrency),
        call_timeout_secs=_positive_setting(
            "ADK_CALL_TIMEOUT_SECS", float, default.call_timeout_secs
        ),
    )


def _load_quota_from_env() -> SandboxQuota:
    default = SandboxQuota().max_wall_duration_secs
    return SandboxQuota(
        max_wall_duration_secs=_positive_setting("ADK_SCRIPT_TIMEOUT_SECS", float, default)
    )


def _load_extra_mounts_from_env() -> tuple[ReadOnlyMount, ...]:
    """Read the folders of other projects that the user makes readable, as `/NAME=FOLDER` pairs."""
    mounts: list[ReadOnlyMount] = []
    for entry in os.getenv("ADKBOX_EXTRA_MOUNTS", "").split(";"):
        if not entry.strip():
            continue
        virtual_path, _, folder = (part.strip() for part in entry.partition("="))
        if not virtual_path.startswith("/") or not Path(folder).is_absolute():
            raise ValueError(
                f"ADKBOX_EXTRA_MOUNTS must hold /NAME=ABSOLUTE_FOLDER pairs with `;` between them, "
                f"not '{entry.strip()}'."
            )
        mounts.append(ReadOnlyMount(host_dir=Path(folder), virtual_path=virtual_path))
    return tuple(mounts)


def _collect_redact_secrets() -> tuple[str, ...]:
    return tuple(os.getenv(name, "").strip() for name in _API_KEY_NAMES)


def _skipped_apps_notice(failures: dict[str, str]) -> str:
    """One stderr line per ADK app that failed to load and is missing from `adk`."""
    return "".join(f"[App Skipped] {name}: {reason}\n" for name, reason in sorted(failures.items()))


def _build_default_mounts(repo_root: Path) -> tuple[ReadOnlyMount, ...]:
    return tuple(
        ReadOnlyMount(host_dir=repo_root / rel_dir, virtual_path=virtual_path)
        for rel_dir, virtual_path in DEFAULT_READ_ONLY_MOUNTS
    )


async def run_script(
    code: str,
    *,
    repo_root: Path = REPO_ROOT,
    mounts: tuple[ReadOnlyMount, ...] | None = None,
    gateway: AgentGatewayPort | None = None,
    quota: SandboxQuota | None = None,
) -> ExecutionOutcome:
    """Run a sandbox script with an injected `AgentGatewayPort` or the default ADK gateway."""
    try:
        resolved_mounts = _build_default_mounts(repo_root) if mounts is None else mounts
    except MountConfigurationError as exc:
        return ExecutionOutcome(
            exit_code=ExitStatus.VALIDATION_ERROR,
            stderr=f"[Mount Error] {exc}\n",
        )

    use_case = RunSandboxScriptUseCase(sandbox=MontySandboxAdapter())
    request = SandboxRequest(
        code=code,
        mounts=resolved_mounts,
        quota=quota or SandboxQuota(),
        forbidden_roots=(repo_root,),
    )

    if (error := validate_sandbox_request(request)) is not None:
        return error

    if gateway is not None:
        return await use_case.execute(request, gateway)

    # `load_dotenv` keeps existing variables, so an empty key would hide the one in `.env`.
    for name in _API_KEY_NAMES:
        if not os.getenv(name):
            os.environ.pop(name, None)
    env_file = repo_root / ".env"
    try:
        load_dotenv(env_file)
    except UnicodeDecodeError:
        return ExecutionOutcome(
            exit_code=ExitStatus.VALIDATION_ERROR,
            stderr=f"[Configuration Error] {env_file} is not UTF-8 text.\n{_SAVE_AS_UTF8_HINT}",
        )
    try:
        policy = _load_host_policy_from_env()
        if quota is None:
            request = replace(request, quota=_load_quota_from_env())
        if mounts is None:
            request = replace(request, mounts=request.mounts + _load_extra_mounts_from_env())
    except ValueError as exc:
        return ExecutionOutcome(
            exit_code=ExitStatus.VALIDATION_ERROR,
            stderr=f"[Configuration Error] {exc}\n",
        )
    if (error := validate_sandbox_request(request)) is not None:
        return error

    discovery = discover_adk_apps(repo_root / "adk_apps")
    redact_secrets = _collect_redact_secrets()
    notices = _skipped_apps_notice(discovery.failures)
    outcome: ExecutionOutcome | None = None
    try:
        async with AdkRunnerGateway(
            discovery.apps,
            policy=policy,
            redact_secrets=redact_secrets,
        ) as adk_gateway:
            notices += _skipped_apps_notice(adk_gateway.failures)
            outcome = await use_case.execute(request, adk_gateway)
    except Exception as exc:
        if outcome is None:
            raise
        # The script already finished: a non-zero exit would make an agent rerun paid calls.
        notices += f"[App Cleanup Failed] {exc}\n"

    if notices:
        outcome = replace(outcome, stderr=f"{redact(notices, redact_secrets)}{outcome.stderr}")
    return _with_setup_hint(outcome)


async def run_sandboxed(code: str) -> int:
    """CLI entrypoint helper running a sandbox script and writing streams to host stdio."""
    outcome = await run_script(code)
    if outcome.stderr:
        sys.stderr.write(outcome.stderr)
    if outcome.stdout:
        sys.stdout.write(outcome.stdout)
    return int(outcome.exit_code)


def main() -> None:
    _configure_utf8_stdio()
    configure_sdk_logging(debug=os.getenv("ADKBOX_DEBUG") == "1")
    try:
        code = read_script(sys.argv[1:], sys.stdin)
    except ScriptInputError as exc:
        sys.stderr.write(str(exc))
        raise SystemExit(int(ExitStatus.VALIDATION_ERROR)) from None
    raise SystemExit(asyncio.run(run_sandboxed(code)))


if __name__ == "__main__":
    main()
