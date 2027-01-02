from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from dataclasses import replace
from functools import partial
from typing import Any

from pydantic_monty import (
    AsyncMonty,
    CollectStreams,
    ExternalModule,
    MontyConversionError,
    MontyCrashedError,
    MontyError,
    MontyRuntimeError,
    MontySyntaxError,
    MontyTypingError,
    MountDir,
)

from agent_bridge.domain import (
    AppName,
    ExecutionOutcome,
    ExitStatus,
    ReadOnlyMount,
    SandboxQuota,
    SandboxRequest,
)
from agent_bridge.ports import AgentGatewayPort

_KEPT_OUTPUT_CHARS = 2048
_KEPT_REPLIES_CHARS = 16_384
_MEMORY_LIMIT_MARKER = "MemoryError: memory limit exceeded"
_START_FAILED_HINT = (
    "The sandbox program did not start. Check that antivirus software or an outer sandbox does not "
    "block it, then run `uv sync` in a normal terminal."
)
# Monty's own messages start with these; an ask() error can mention a limit anywhere in its text.
_RUNTIME_HINTS: tuple[tuple[str, str], ...] = (
    (
        "RuntimeError: suspension limit",
        "Each file operation costs one suspension, also is_dir() or stat(), but one rglob() call "
        "lists a whole folder tree. Name a smaller folder or split the work across runs.",
    ),
    (
        "TimeoutError: feed time limit",
        "The script used too much CPU time. Reduce loops or computation in the script.",
    ),
    (
        _MEMORY_LIMIT_MARKER,
        "The script used too much memory. Avoid building large strings or lists. When it lists a "
        "folder with very many files, such as `node_modules`, name a smaller folder.",
    ),
    # Normal Python has these, so the type check accepts them.
    (
        "TypeError: read_text() takes no",
        "Call read_text() without arguments. It always reads UTF-8.",
    ),
    (
        "TypeError: '<' not supported between instances of 'PosixPath'",
        "Sort paths with sorted(paths, key=str).",
    ),
    (
        "AttributeError: 'PosixPath' object has no attribute 'relative_to'",
        "Use str(path).removeprefix('/folder/') instead.",
    ),
)

_ASK_STUB = """
async def ask(prompt: str, session_id: str | None = None) -> str: ...
"""
_INPUT_STUB = """
args: tuple[str, ...]
piped_text: str
"""


async def _ask_and_record(
    gateway: AgentGatewayPort,
    replies: list[tuple[str, str]],
    app_name: AppName,
    prompt: str,
    session_id: str | None = None,
) -> str:
    reply = await gateway.ask(app_name, prompt, session_id)
    replies.append((app_name.value, reply))
    return reply


def build_adk_external_module(
    gateway: AgentGatewayPort, replies: list[tuple[str, str]]
) -> ExternalModule:
    """Build typed nested `adk.<app>` virtual modules; each reply is also added to `replies`."""
    names = gateway.app_names
    submodules: dict[str, Any] = {
        app_name.value: ExternalModule(
            {"ask": partial(_ask_and_record, gateway, replies, app_name)},
            stubs=_ASK_STUB,
        )
        for app_name in names
    }
    init_stub = f"from . import {', '.join(n.value for n in names)}\n" if names else ""
    return ExternalModule(submodules, stubs=init_stub)


def _drain_streams(collector: CollectStreams) -> tuple[str, str]:
    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []
    for stream_name, text in collector.output:
        if stream_name == "stderr":
            stderr_chunks.append(text)
        else:
            stdout_chunks.append(text)
    return "".join(stdout_chunks), "".join(stderr_chunks)


def _keep_head_and_tail(text: str, kept_chars: int = _KEPT_OUTPUT_CHARS) -> str:
    """Shorten `text` to its first and last characters, naming how much was left out."""
    if len(text) <= kept_chars:
        return text
    half = kept_chars // 2
    omitted = len(text) - 2 * half
    return f"{text[:half]}\n[... {omitted} characters of output omitted ...]\n{text[-half:]}"


def _unprinted_replies(replies: list[tuple[str, str]], stdout: str) -> str:
    """Show the replies that `stdout` lacks: the calls are paid, so nobody should repeat them."""
    missing = [(name, reply) for name, reply in replies if reply.strip() not in stdout]
    if not missing:
        return ""
    kept_chars = _KEPT_REPLIES_CHARS // len(missing)
    blocks = "".join(
        f"--- {name}\n{_keep_head_and_tail(reply.strip(), kept_chars)}\n" for name, reply in missing
    )
    return f"[Unprinted Replies] Use these replies instead of a new call.\n{blocks}"


def _runtime_hint(message: str, mounts: tuple[ReadOnlyMount, ...]) -> str | None:
    if message.startswith("PermissionError: Permission denied"):
        folders = ", ".join(mount.virtual_path for mount in mounts) or "none"
        return f"A script can read only these folders: {folders}."
    for marker, hint in _RUNTIME_HINTS:
        if message.startswith(marker):
            return hint
    return None


def _available_apps_hint(gateway: AgentGatewayPort) -> str:
    names = ", ".join(name.value for name in gateway.app_names) or "none"
    return (
        f"Available adk apps: {names}. Name each app in the command, before the script: "
        "`--apps NAME,NAME`. "
        "Call them as `await <app>.ask(prompt: str, session_id: str | None = None) -> str`."
    )


def _output_limit_hint(quota: SandboxQuota) -> str:
    return (
        f"Printed output is limited to {quota.max_output_bytes} bytes. "
        "Print a short summary instead of full replies."
    )


def _failure_outcome(
    collector: CollectStreams,
    header: str,
    message: object,
    *,
    status: ExitStatus = ExitStatus.RUNTIME_ERROR,
    hint: str | None = None,
    shorten_stdout: bool = False,
) -> ExecutionOutcome:
    captured_out, captured_err = _drain_streams(collector)
    hint_text = f"Hint: {hint}\n" if hint else ""
    return ExecutionOutcome(
        exit_code=status,
        stdout=_keep_head_and_tail(captured_out) if shorten_stdout else captured_out,
        stderr=f"{captured_err}[{header}]\n{message}\n{hint_text}",
    )


class MontySandboxAdapter:
    """Driven `pydantic-monty` adapter implementing `CodeSandboxPort`."""

    async def execute(
        self,
        request: SandboxRequest,
        gateway: AgentGatewayPort,
    ) -> ExecutionOutcome:
        replies: list[tuple[str, str]] = []
        outcome = await self._run(request, gateway, replies)
        if outcome.exit_code == ExitStatus.OK:
            return outcome
        return replace(outcome, stderr=outcome.stderr + _unprinted_replies(replies, outcome.stdout))

    async def _run(
        self,
        request: SandboxRequest,
        gateway: AgentGatewayPort,
        replies: list[tuple[str, str]],
    ) -> ExecutionOutcome:
        quota = request.quota
        collector = CollectStreams(max_bytes=quota.max_output_bytes)
        adk_module = build_adk_external_module(gateway, replies)
        input_module = ExternalModule(
            {"args": request.args, "piped_text": request.piped_text}, stubs=_INPUT_STUB
        )

        async with AsyncExitStack() as stack:
            mounts = [
                stack.enter_context(
                    MountDir(
                        host_path=m.host_dir,
                        virtual_path=m.virtual_path,
                        mode="read-only",
                    )
                )
                for m in request.mounts
            ]
            try:
                pool = await stack.enter_async_context(AsyncMonty())
            except RuntimeError as exc:
                return _failure_outcome(collector, "Sandbox Error", exc, hint=_START_FAILED_HINT)

            async with pool.checkout(
                limits={
                    "max_memory": quota.max_memory_bytes,
                    "max_feed_duration_secs": quota.max_feed_duration_secs,
                    "max_recursion_depth": quota.max_recursion_depth,
                    "max_suspensions": quota.max_suspensions,
                },
                external_modules={"adk": adk_module, "adkbox": input_module},
                type_check=True,
            ) as session:
                deadline = asyncio.timeout(quota.max_wall_duration_secs)
                try:
                    async with deadline:
                        result = await session.feed_run(
                            request.code,
                            mount=mounts,
                            print_callback=collector,
                        )
                except TimeoutError:
                    if not deadline.expired():
                        raise
                    return _failure_outcome(
                        collector,
                        "Script Timeout",
                        f"Script exceeded the wall-clock limit of {quota.max_wall_duration_secs}s.",
                    )
                except MontySyntaxError as exc:
                    return _failure_outcome(
                        collector, "Syntax Error", exc, status=ExitStatus.VALIDATION_ERROR
                    )
                except MontyTypingError as exc:
                    return _failure_outcome(
                        collector,
                        "TypeCheck Error",
                        exc,
                        status=ExitStatus.VALIDATION_ERROR,
                        hint=_available_apps_hint(gateway),
                    )
                except MontyConversionError as exc:
                    return _failure_outcome(collector, "Boundary Conversion Error", exc)
                except MontyCrashedError as exc:
                    return _failure_outcome(collector, "Sandbox Worker Crash", exc)
                except MontyRuntimeError as exc:
                    message = str(exc)
                    if message.startswith(_MEMORY_LIMIT_MARKER) and message.endswith(
                        f"> {quota.max_output_bytes} bytes"
                    ):
                        return _failure_outcome(
                            collector,
                            "Output Limit Exceeded",
                            exc,
                            hint=_output_limit_hint(quota),
                            shorten_stdout=True,
                        )
                    return _failure_outcome(
                        collector,
                        "Sandbox Runtime Error",
                        exc,
                        hint=_runtime_hint(message, request.mounts),
                    )
                except MontyError as exc:
                    return _failure_outcome(collector, "Sandbox Error", exc)

        captured_out, captured_err = _drain_streams(collector)
        if result is not None and not captured_out:
            rendered = f"{result}\n"
            if len(rendered.encode("utf-8")) > quota.max_output_bytes:
                failure = _failure_outcome(
                    collector,
                    "Output Limit Exceeded",
                    f"Return value exceeds {quota.max_output_bytes} bytes.",
                    hint=_output_limit_hint(quota),
                )
                return replace(failure, stdout=_keep_head_and_tail(rendered))
            captured_out = rendered

        return ExecutionOutcome(
            exit_code=ExitStatus.OK,
            stdout=captured_out,
            stderr=captured_err,
        )
