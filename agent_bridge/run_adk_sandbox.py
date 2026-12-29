from __future__ import annotations

import asyncio
import logging
import math
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TextIO

from dotenv import load_dotenv

from agent_bridge.adk_adapter import (
    AdkRunnerGateway,
    ModelUsage,
    check_discovered_apps,
    discover_adk_apps,
    list_app_folders,
)
from agent_bridge.application import RunSandboxScriptUseCase, validate_sandbox_request
from agent_bridge.domain import (
    AppName,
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
# All providers: an app can use another model than Gemini, for example with AZURE_OPENAI_API_KEY.
_API_KEY_SUFFIX = "_API_KEY"
# One app in a report. A long error says the important part first.
_MAX_APP_LINE_CHARS = 300
_MISSING_KEY_MARKER = "No API key was provided"
_MISSING_KEY_HINT = "Hint: Copy .env.example to .env and set GOOGLE_API_KEY.\n"
_SAVE_AS_UTF8_HINT = (
    "Hint: Save it as UTF-8. Windows PowerShell 5.1 writes UTF-16 when you use `>` or `Out-File`.\n"
)
_USAGE = r"""Pipe a Python script into the runner, or pass the path of one UTF-8 `.py` file.
Text after the path goes to the script. A `-` also gives it the piped text:
  .venv/bin/python -m agent_bridge.run_adk_sandbox recipes/review.py /src
  git diff HEAD | .venv/bin/python -m agent_bridge.run_adk_sandbox recipes/review.py -

List all apps, and check them without a model call:
  .venv/bin/python -m agent_bridge.run_adk_sandbox --check

Pipe a script:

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


@dataclass(frozen=True, slots=True)
class ScriptInput:
    """One script, plus the arguments and the piped text that it can import from `adkbox`."""

    code: str
    args: tuple[str, ...] = ()
    piped_text: str = ""


def configure_utf8_stdio() -> None:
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
        logging.basicConfig(format="%(name)s: %(message)s")
    for name in _SDK_LOGGER_NAMES:
        logger = logging.getLogger(name)
        if debug:
            # The GenAI client logs each error that it retries as INFO, which Python hides.
            logger.setLevel(logging.INFO)
            continue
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


def _read_piped_text(stdin: TextIO) -> str:
    if stdin.isatty():
        raise ScriptInputError(f"No text on stdin for `-`.\n\n{_USAGE}")
    # A diff can hold lines in any encoding. One unknown character must not stop the script.
    reconfigure = getattr(stdin, "reconfigure", None)
    if callable(reconfigure):
        reconfigure(errors="replace")
    return stdin.read()


def read_script(argv: Sequence[str], stdin: TextIO) -> ScriptInput:
    """Read the script from the file named first in `argv`, or from piped `stdin`.

    With a script file, `stdin` is read only for a `-` argument: a terminal can keep its pipe open
    forever.
    """
    if not argv and stdin.isatty():
        raise ScriptInputError(f"No script on stdin.\n\n{_USAGE}")
    try:
        if not argv:
            return ScriptInput(stdin.read())
        code, args = _read_script_file(Path(argv[0])), tuple(argv[1:])
        return ScriptInput(code, args, _read_piped_text(stdin) if "-" in args else "")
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


def _load_apps_dirs_from_env(repo_root: Path) -> list[Path]:
    """Return `adk_apps/`, and the folder of the user's own apps when the user names one.

    A folder without an app is an error. Otherwise a demo app could get the code that the user
    meant for an own app with the same name.
    """
    apps_dirs = [repo_root / "adk_apps"]
    value = os.getenv("ADKBOX_APPS_DIR", "").strip()
    if not value:
        return apps_dirs
    folder = Path(value)
    try:
        if not folder.is_absolute() or not folder.is_dir():
            raise ValueError(f"ADKBOX_APPS_DIR must be the full path of a folder, not '{value}'.")
        app_folders = list_app_folders(folder)
    except OSError as exc:
        raise ValueError(f"ADKBOX_APPS_DIR: cannot read {folder}: {exc.strerror}.") from None
    if not app_folders:
        is_app = (folder / "agent.py").is_file()
        raise ValueError(
            f"ADKBOX_APPS_DIR holds no app: {folder}. "
            + ("It is an app itself: name its parent folder. " if is_app else "")
            + "It must hold one folder per app, each with an agent.py. See docs/build-an-app.md."
        )
    return [*apps_dirs, folder]


def _load_env_file(repo_root: Path) -> None:
    # `load_dotenv` keeps existing variables, so an empty key would hide the one in `.env`.
    for name, value in list(os.environ.items()):
        if name.endswith(_API_KEY_SUFFIX) and not value:
            del os.environ[name]
    env_file = repo_root / ".env"
    try:
        load_dotenv(env_file)
    except UnicodeDecodeError:
        raise ValueError(f"{env_file} is not UTF-8 text.\n{_SAVE_AS_UTF8_HINT.rstrip()}") from None


def _configuration_error(exc: ValueError) -> ExecutionOutcome:
    return ExecutionOutcome(
        exit_code=ExitStatus.VALIDATION_ERROR, stderr=f"[Configuration Error] {exc}\n"
    )


def _collect_redact_secrets() -> tuple[str, ...]:
    return tuple(
        value.strip() for name, value in os.environ.items() if name.endswith(_API_KEY_SUFFIX)
    )


def _app_lines(header: str, texts: Mapping[str, str], secrets: tuple[str, ...]) -> str:
    """One line per app. Keys are hidden before the cut, or a part of a key could stay visible."""
    return "".join(
        f"[{header}] {name}: {redact(text, secrets)[:_MAX_APP_LINE_CHARS]}\n"
        for name, text in sorted(texts.items())
    )


def _usage_notice(usage: Mapping[AppName, ModelUsage]) -> str:
    """One stderr line per app that the script called, so the user sees what a run costs."""
    return "".join(
        f"[Usage] {name}: calls={used.calls} input_tokens={used.input_tokens} "
        f"output_tokens={used.output_tokens}\n"
        for name, used in sorted(usage.items())
    )


def _build_default_mounts(repo_root: Path) -> tuple[ReadOnlyMount, ...]:
    return tuple(
        ReadOnlyMount(host_dir=repo_root / rel_dir, virtual_path=virtual_path)
        for rel_dir, virtual_path in DEFAULT_READ_ONLY_MOUNTS
    )


async def run_script(
    code: str,
    *,
    args: tuple[str, ...] = (),
    piped_text: str = "",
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
        args=args,
        piped_text=piped_text,
        mounts=resolved_mounts,
        quota=quota or SandboxQuota(),
        forbidden_roots=(repo_root,),
    )

    if gateway is not None:
        return await use_case.execute(request, gateway)

    try:
        _load_env_file(repo_root)
        policy = _load_host_policy_from_env()
        if quota is None:
            request = replace(request, quota=_load_quota_from_env())
        if mounts is None:
            request = replace(request, mounts=request.mounts + _load_extra_mounts_from_env())
        apps_dirs = _load_apps_dirs_from_env(repo_root)
    except ValueError as exc:
        return _configuration_error(exc)
    if (error := validate_sandbox_request(request)) is not None:
        return error

    discovery = discover_adk_apps(*apps_dirs)
    redact_secrets = _collect_redact_secrets()
    notices = _app_lines("App Skipped", discovery.failures, redact_secrets)
    outcome: ExecutionOutcome | None = None
    adk_gateway = AdkRunnerGateway(discovery.apps, policy=policy, redact_secrets=redact_secrets)
    try:
        async with adk_gateway:
            notices += _app_lines("App Skipped", adk_gateway.failures, redact_secrets)
            outcome = await use_case.execute(request, adk_gateway)
    except Exception as exc:
        if outcome is None:
            raise
        # The script already finished: a non-zero exit would make an agent rerun paid calls.
        notices += f"[App Cleanup Failed] {exc}\n"

    if notices:
        outcome = replace(outcome, stderr=f"{redact(notices, redact_secrets)}{outcome.stderr}")
    outcome = _with_setup_hint(outcome)
    return replace(outcome, stderr=f"{outcome.stderr}{_usage_notice(adk_gateway.usage)}")


async def check_apps(*, repo_root: Path = REPO_ROOT) -> ExecutionOutcome:
    """Report every app without a model call, so the check costs nothing."""
    try:
        _load_env_file(repo_root)
        apps_dirs = _load_apps_dirs_from_env(repo_root)
    except ValueError as exc:
        return _configuration_error(exc)
    report = await check_discovered_apps(discover_adk_apps(*apps_dirs))
    secrets = _collect_redact_secrets()
    return ExecutionOutcome(
        exit_code=ExitStatus.RUNTIME_ERROR if report.problems else ExitStatus.OK,
        stdout="".join(f"[Apps Folder] {folder}\n" for folder in apps_dirs)
        + _app_lines("App OK", report.healthy, secrets)
        + _app_lines("App Problem", report.problems, secrets),
    )


async def run_sandboxed(script: ScriptInput) -> int:
    """CLI entrypoint helper running a sandbox script and writing streams to host stdio."""
    return _write(await run_script(script.code, args=script.args, piped_text=script.piped_text))


def _write(outcome: ExecutionOutcome) -> int:
    if outcome.stderr:
        sys.stderr.write(outcome.stderr)
    if outcome.stdout:
        sys.stdout.write(outcome.stdout)
    return int(outcome.exit_code)


def main() -> None:
    configure_utf8_stdio()
    configure_sdk_logging(debug=os.getenv("ADKBOX_DEBUG") == "1")
    if sys.argv[1:] == ["--check"]:
        raise SystemExit(_write(asyncio.run(check_apps())))
    try:
        script = read_script(sys.argv[1:], sys.stdin)
    except ScriptInputError as exc:
        sys.stderr.write(str(exc))
        raise SystemExit(int(ExitStatus.VALIDATION_ERROR)) from None
    raise SystemExit(asyncio.run(run_sandboxed(script)))


if __name__ == "__main__":
    main()
