from __future__ import annotations

import asyncio
import math
import os
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from dotenv import dotenv_values, load_dotenv

from agent_bridge.application import (
    LimitedGateway,
    RunSandboxScriptUseCase,
    ask_all,
    validate_sandbox_request,
)
from agent_bridge.domain import (
    AppName,
    AppProgram,
    ExecutionOutcome,
    ExitStatus,
    HostCallPolicy,
    ModelUsage,
    MountConfigurationError,
    ReadOnlyMount,
    SandboxQuota,
    SandboxRequest,
    redact,
    secret_values,
)
from agent_bridge.monty_adapter import MontySandboxAdapter
from agent_bridge.ports import AgentGatewayPort
from agent_bridge.process_adapter import AppProcessGateway, find_app_folders

REPO_ROOT = Path(__file__).resolve().parent.parent
ADK_APPS_DIR = REPO_ROOT / "adk_apps"
DEFAULT_READ_ONLY_MOUNTS: tuple[tuple[str, str], ...] = (("src", "/src"),)

_LOG_FILE_NAME = "adkbox.log"
_ALLOWED_APPS_SETTING = "ADKBOX_ALLOWED_APPS"
# These decide which code runs and what it can read. A coding agent can set a variable in the
# terminal, where the user does not see it in the command that they approve.
_USER_SETTINGS = (_ALLOWED_APPS_SETTING, "ADKBOX_APPS_DIR", "ADKBOX_EXTRA_MOUNTS")
# The apps of this repository need no entry in the setting. They have no tools.
_DEFAULT_APP_VARIABLES = ("GOOGLE_API_KEY", "GEMINI_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS")
# What a program needs from the system and the network, and settings without a secret. An app
# gets every other variable only when the user names it.
_SYSTEM_VARIABLES = frozenset(
    {
        *("PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "LC_CTYPE", "TZ"),
        *("TMPDIR", "TEMP", "TMP", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT"),
        *("USERNAME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA"),
        *("PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432"),
        *("NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "NODEFAULTCURRENTDIRECTORYINEXEPATH"),
        *("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"),
        *("SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE"),
        *("ADK_MODEL", "ADKBOX_DEBUG"),
        # Where a model client sends the code. Without them, it would use the public address.
        *("GOOGLE_GEMINI_BASE_URL", "GOOGLE_VERTEX_BASE_URL", "OPENAI_BASE_URL"),
        *("GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_ENTERPRISE"),
        *("GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION"),
    }
)
# One app in a report. A long error says the important part first.
_MAX_APP_LINE_CHARS = 300
_MISSING_KEY_MARKER = "No API key was provided"
_MISSING_KEY_HINT = (
    "Hint: Copy .env.example to .env and set GOOGLE_API_KEY. When .env has "
    f"{_ALLOWED_APPS_SETTING}, the entry of the app must name the key too: NAME=GOOGLE_API_KEY.\n"
)
_SAVE_AS_UTF8_HINT = (
    "Hint: Save it as UTF-8. Windows PowerShell 5.1 writes UTF-16 when you use `>` or `Out-File`.\n"
)
_USAGE = r"""Name the apps that may run, then send them a question, or a script that calls them.

Send the piped text to each named app, and print all answers:
  .venv/bin/python -m agent_bridge.run_adk_sandbox --apps architect,reviewer - < question.txt

Run a UTF-8 `.py` file. Text after the path goes to the script. A `-` also gives it the piped text:
  .venv/bin/python -m agent_bridge.run_adk_sandbox --apps reviewer recipes/review.py /src
  git diff HEAD | .venv/bin/python -m agent_bridge.run_adk_sandbox --apps reviewer \
    recipes/review.py -

List all apps, and check them without a model call:
  .venv/bin/python -m agent_bridge.run_adk_sandbox --check

Pipe a script:

  macOS / Linux:
    .venv/bin/python -m agent_bridge.run_adk_sandbox --apps reviewer <<'PY'
    from adk import reviewer
    print(await reviewer.ask("Reply with only the word READY."))
    PY

  Windows (PowerShell):
    $OutputEncoding = [Text.Encoding]::UTF8
    @'
    from adk import reviewer
    print(await reviewer.ask("Reply with only the word READY."))
    '@ | .venv\Scripts\python.exe -m agent_bridge.run_adk_sandbox --apps reviewer
"""


class ScriptInputError(Exception):
    """The script could not be read. The message is ready to print on stderr."""


@dataclass(frozen=True, slots=True)
class ScriptInput:
    """One question, or one script with the input that it can import from `adkbox`.

    Both can use only `apps`.
    """

    code: str = ""
    question: str = ""
    args: tuple[str, ...] = ()
    piped_text: str = ""
    apps: tuple[AppName, ...] = ()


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


def _read_script_file(path: Path) -> str:
    # Syntax errors quote the script, so only `.py` files are read, never a secret file.
    if path.resolve().suffix.lower() != ".py":
        raise ScriptInputError(f"The script file must end in .py: {path}\n\n{_USAGE}")
    try:
        return path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ScriptInputError(f"Cannot read the script file {path}: {exc.strerror}\n") from None


def _read_piped_text(stdin: TextIO) -> str:
    _require_pipe(stdin)
    # A diff can hold lines in any encoding. One unknown character must not stop the script.
    reconfigure = getattr(stdin, "reconfigure", None)
    if callable(reconfigure):
        reconfigure(errors="replace")
    return stdin.read()


def _require_pipe(stdin: TextIO) -> None:
    if stdin.isatty():
        raise ScriptInputError(f"No text on stdin for `-`.\n\n{_USAGE}")


def _take_app_names(argv: Sequence[str]) -> tuple[tuple[AppName, ...], Sequence[str]]:
    """Split the `--apps` option from the rest. It must come first: later text is for the script."""
    if not argv or argv[0] != "--apps":
        return (), argv
    try:
        # A dict drops a name that is there twice, and keeps the order.
        apps = tuple(dict.fromkeys(AppName(name.strip()) for name in argv[1].split(",")))
    except IndexError:
        raise ScriptInputError(f"Name the apps after --apps.\n\n{_USAGE}") from None
    except ValueError as exc:
        raise ScriptInputError(f"[App Not Allowed] {exc}\n") from None
    return apps, argv[2:]


def read_script(argv: Sequence[str], stdin: TextIO) -> ScriptInput:
    """Read the script from the file named first in `argv`, or from piped `stdin`.

    With a script file, `stdin` is read only for a `-` argument: a terminal can keep its pipe open
    forever. A `-` in place of the file is a question for each app.
    """
    apps, argv = _take_app_names(argv)
    if not argv and stdin.isatty():
        raise ScriptInputError(f"No script on stdin.\n\n{_USAGE}")
    try:
        if not argv:
            return ScriptInput(code=stdin.read(), apps=apps)
        if list(argv) == ["-"]:
            return _read_question(apps, stdin)
        code, args = _read_script_file(Path(argv[0])), tuple(argv[1:])
        piped_text = _read_piped_text(stdin) if "-" in args else ""
        return ScriptInput(code=code, args=args, piped_text=piped_text, apps=apps)
    except UnicodeDecodeError:
        problem = (
            "The question is not UTF-8 text. No app was called."
            if list(argv) == ["-"]
            else "[Syntax Error]\nThe script is not UTF-8 text."
        )
        raise ScriptInputError(f"{problem}\n{_SAVE_AS_UTF8_HINT}") from None


def _read_question(apps: tuple[AppName, ...], stdin: TextIO) -> ScriptInput:
    if not apps:
        raise ScriptInputError(f"Name the apps that get the question.\n\n{_USAGE}")
    _require_pipe(stdin)
    # Not `_read_piped_text`: a damaged question would cost money and get a wrong answer.
    question = stdin.read()
    if not question.strip():
        raise ScriptInputError("The question is empty. No app was called.\n")
    return ScriptInput(question=question, apps=apps)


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


def _load_apps_dirs_from_env(repo_root: Path) -> tuple[Path, ...]:
    """Return `adk_apps/`, and the folder of the user's own apps when the user names one.

    A folder without an app is an error. Otherwise a demo app could get the code that the user
    meant for an own app with the same name.
    """
    demo_apps = repo_root / "adk_apps"
    value = os.getenv("ADKBOX_APPS_DIR", "").strip()
    if not value:
        return (demo_apps,)
    folder = Path(value)
    try:
        if not folder.is_absolute() or not folder.is_dir():
            raise ValueError(f"ADKBOX_APPS_DIR must be the full path of a folder, not '{value}'.")
        app_folders = find_app_folders(folder)
    except OSError as exc:
        raise ValueError(f"ADKBOX_APPS_DIR: cannot read {folder}: {exc.strerror}.") from None
    if not app_folders:
        is_app = (folder / "agent.py").is_file()
        raise ValueError(
            f"ADKBOX_APPS_DIR holds no app: {folder}. "
            + ("It is an app itself: name its parent folder. " if is_app else "")
            + "It must hold one folder per app, each with an agent.py. See docs/build-an-app.md."
        )
    return demo_apps, folder


def _load_allowed_apps_from_env(
    app_folders: Mapping[str, Path], repo_root: Path
) -> dict[str, tuple[str, ...]]:
    """Map each app that the user allows to the variables that it may read.

    Without the setting, only the apps of this repository are allowed. An empty setting allows none.
    """
    value = os.getenv(_ALLOWED_APPS_SETTING)
    if value is None:
        return {
            name: _DEFAULT_APP_VARIABLES
            for name, apps_dir in app_folders.items()
            if apps_dir == repo_root / "adk_apps"
        }
    allowed: dict[str, tuple[str, ...]] = {}
    for number, entry in enumerate(value.split(";"), 1):
        if not entry.strip():
            continue
        name, _, variables = (part.strip() for part in entry.partition("="))
        names = tuple(part.strip() for part in variables.split(",")) if variables else ()
        # Do not repeat the entry in an error: someone can write a key in place of its name.
        try:
            AppName(name)
            is_correct = name not in allowed
        except ValueError:
            is_correct = False
        if not is_correct:
            raise ValueError(
                f"{_ALLOWED_APPS_SETTING} must hold each app once, as NAME or "
                f"NAME=VARIABLE,VARIABLE with `;` between the apps. Entry {number} is wrong."
            )
        if name not in app_folders:
            raise ValueError(
                f"{_ALLOWED_APPS_SETTING}: no app folder has the name in entry {number}. "
                "Correct the name, or remove the entry."
            )
        if not all(map(os.getenv, names)):
            raise ValueError(
                f"{_ALLOWED_APPS_SETTING}: entry {number} names a variable that has no value. "
                "Correct the name, give the variable a value in .env, or remove it from the entry."
            )
        allowed[name] = names
    return allowed


@dataclass(frozen=True, slots=True)
class _Settings:
    """What the user decides about the apps."""

    policy: HostCallPolicy
    apps_dirs: tuple[Path, ...]
    app_folders: Mapping[str, Path]
    allowed: Mapping[str, tuple[str, ...]]

    def program(self, app: AppName) -> AppProgram:
        named = {name: os.getenv(name) for name in self.allowed[app.value]}
        environment = {
            # Windows does not see a difference between `Path` and `PATH`.
            **{key: value for key, value in os.environ.items() if key.upper() in _SYSTEM_VARIABLES},
            **{name: value for name, value in named.items() if value},
            # Otherwise an app, or a package that it uses, can load the `.env` with all keys.
            "PYTHON_DOTENV_DISABLED": "1",
        }
        return AppProgram(app, self.app_folders[app.value], environment)


def _load_settings(repo_root: Path) -> _Settings:
    """Raise a `ValueError` that names the wrong setting."""
    _load_env_file(repo_root)
    policy = _load_host_policy_from_env()
    apps_dirs = _load_apps_dirs_from_env(repo_root)
    app_folders = find_app_folders(*apps_dirs)
    allowed = _load_allowed_apps_from_env(app_folders, repo_root)
    return _Settings(policy, apps_dirs, app_folders, allowed)


def _refusal(refused: Sequence[AppName], usable: Sequence[str]) -> ExecutionOutcome:
    return ExecutionOutcome(
        exit_code=ExitStatus.VALIDATION_ERROR,
        stderr=f"[App Not Allowed] {', '.join(app.value for app in refused)}\n"
        f"Hint: No app was started. Allowed apps: {', '.join(usable) or 'none'}. Another app needs "
        f"a folder with its name, and an entry in {_ALLOWED_APPS_SETTING} in .env. Only the user "
        "can change this.\n",
    )


class _CallLog:
    """One line per call: time, app, duration and result. Never the text of a call or a key."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self.error = ""

    def write(self, app_name: AppName, seconds: float, status: str) -> None:
        now = datetime.now(UTC).isoformat(timespec="seconds")
        try:
            with self._path.open("a", encoding="utf-8") as file:
                file.write(f"{now} app={app_name} seconds={seconds:.1f} status={status}\n")
        except OSError as exc:
            self.error = f"Cannot write {self._path}: {exc.strerror}"


def _load_env_file(repo_root: Path) -> None:
    # `load_dotenv` keeps existing variables, so an empty key would hide the one in `.env`.
    for name, value in list(os.environ.items()):
        if name.endswith("_API_KEY") and not value:
            del os.environ[name]
    env_file = repo_root / ".env"
    try:
        in_file = dotenv_values(env_file)
        load_dotenv(env_file)
    except UnicodeDecodeError:
        raise ValueError(f"{env_file} is not UTF-8 text.\n{_SAVE_AS_UTF8_HINT.rstrip()}") from None
    for name in _USER_SETTINGS:
        # An empty value gives no rights, so it may replace the one in the file.
        if (value := os.getenv(name)) and value != in_file.get(name):
            raise ValueError(
                f"{name} has a value in the terminal that is not in {env_file}. "
                "Only the file counts: remove the variable from the terminal."
            )


def _configuration_error(exc: ValueError) -> ExecutionOutcome:
    return ExecutionOutcome(
        exit_code=ExitStatus.VALIDATION_ERROR, stderr=f"[Configuration Error] {exc}\n"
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
        if used.calls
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
    apps: tuple[AppName, ...] = (),
    repo_root: Path = REPO_ROOT,
    mounts: tuple[ReadOnlyMount, ...] | None = None,
    gateway: AgentGatewayPort | None = None,
    quota: SandboxQuota | None = None,
) -> ExecutionOutcome:
    """Run a sandbox script with an injected `AgentGatewayPort`, or with the named `apps`.

    Without a name, no app starts, and the script finds none.
    """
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
        settings = _load_settings(repo_root)
        if quota is None:
            request = replace(request, quota=_load_quota_from_env())
        if mounts is None:
            request = replace(request, mounts=request.mounts + _load_extra_mounts_from_env())
    except ValueError as exc:
        return _configuration_error(exc)
    if (error := validate_sandbox_request(request)) is not None:
        return error
    return await _run_with_apps(
        apps, settings, repo_root, lambda running: use_case.execute(request, running)
    )


async def ask_question(
    question: str, apps: tuple[AppName, ...], *, repo_root: Path = REPO_ROOT
) -> ExecutionOutcome:
    """Send one question to each named app. This needs no script, so it needs no sandbox."""
    try:
        settings = _load_settings(repo_root)
    except ValueError as exc:
        return _configuration_error(exc)
    return await _run_with_apps(
        apps, settings, repo_root, lambda running: ask_all(apps, question, running)
    )


async def _run_with_apps(
    apps: tuple[AppName, ...],
    settings: _Settings,
    repo_root: Path,
    work: Callable[[AgentGatewayPort], Awaitable[ExecutionOutcome]],
) -> ExecutionOutcome:
    """Start the named apps for `work`, and add what the user must know about them."""
    log = _CallLog(repo_root / _LOG_FILE_NAME)
    # One app that is not allowed stops the whole run, before any app starts.
    if refused := [app for app in apps if app.value not in settings.allowed]:
        for app in refused:
            log.write(app, 0, "refused")
        return _refusal(refused, sorted(settings.allowed))

    processes = AppProcessGateway(
        [settings.program(app) for app in apps],
        call_timeout_secs=settings.policy.call_timeout_secs,
    )
    async with (
        processes,
        LimitedGateway(processes, settings.policy, record=log.write) as running,
    ):
        outcome = await work(running)

    # The work is done: a non-zero exit would make an agent rerun paid calls.
    secrets = secret_values(os.environ)
    notices = _app_lines("App Skipped", processes.failures, secrets)
    notices += _app_lines("App Cleanup Failed", processes.cleanup_errors, secrets)
    if log.error:
        notices += f"[Log Failed] {log.error}\n"
    outcome = _with_setup_hint(replace(outcome, stderr=f"{notices}{outcome.stderr}"))
    return replace(outcome, stderr=f"{outcome.stderr}{_usage_notice(processes.usage)}")


async def check_apps(*, repo_root: Path = REPO_ROOT) -> ExecutionOutcome:
    """Start each allowed app without a model call, so the check costs nothing."""
    try:
        settings = _load_settings(repo_root)
    except ValueError as exc:
        return _configuration_error(exc)
    problems: dict[str, str] = {}
    not_allowed: dict[str, str] = {}
    programs: list[AppProgram] = []
    for name in settings.app_folders:
        try:
            app = AppName(name)
        except ValueError as exc:
            problems[name] = f"ValueError: {exc}"
            continue
        if name in settings.allowed:
            programs.append(settings.program(app))
        else:
            not_allowed[name] = (
                f"Its code did not run. To allow it, add it to {_ALLOWED_APPS_SETTING}."
            )
    async with AppProcessGateway(
        programs, call_timeout_secs=settings.policy.call_timeout_secs
    ) as processes:
        pass
    problems |= processes.failures | processes.cleanup_errors
    healthy = {name: text for name, text in processes.descriptions.items() if name not in problems}
    secrets = secret_values(os.environ)
    return ExecutionOutcome(
        exit_code=ExitStatus.RUNTIME_ERROR if problems else ExitStatus.OK,
        stdout="".join(f"[Apps Folder] {folder}\n" for folder in settings.apps_dirs)
        + _app_lines("App OK", healthy, secrets)
        + _app_lines("App Not Allowed", not_allowed, secrets)
        + _app_lines("App Problem", problems, secrets),
    )


async def run_sandboxed(script: ScriptInput) -> int:
    """Run the question or the script, and write the result to the terminal."""
    if script.question:
        return _write(await ask_question(script.question, script.apps))
    return _write(
        await run_script(
            script.code, args=script.args, piped_text=script.piped_text, apps=script.apps
        )
    )


def _write(outcome: ExecutionOutcome) -> int:
    if outcome.stderr:
        sys.stderr.write(outcome.stderr)
    if outcome.stdout:
        sys.stdout.write(outcome.stdout)
    return int(outcome.exit_code)


def main() -> None:
    configure_utf8_stdio()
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
