from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from collections.abc import Callable, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any

from agent_bridge.domain import (
    AppName,
    ExecutionOutcome,
    ExitStatus,
    HostCallPolicy,
    MountConfigurationError,
    SandboxRequest,
    validate_disjoint_mounts,
)
from agent_bridge.ports import AgentGatewayPort, CodeSandboxPort


def validate_sandbox_request(request: SandboxRequest) -> ExecutionOutcome | None:
    """Validate script presence and mount invariants before booting host runtimes."""
    if not request.code.strip():
        return ExecutionOutcome(
            exit_code=ExitStatus.VALIDATION_ERROR,
            stderr="Pass Python code via stdin.\n",
        )

    try:
        validate_disjoint_mounts(request.mounts, forbidden_roots=request.forbidden_roots)
    except MountConfigurationError as exc:
        return ExecutionOutcome(
            exit_code=ExitStatus.VALIDATION_ERROR,
            stderr=f"[Mount Error] {exc}\n",
        )

    return None


@dataclass(frozen=True, slots=True)
class RunSandboxScriptUseCase:
    """Application use case orchestrating validated sandbox script execution."""

    sandbox: CodeSandboxPort

    async def execute(
        self,
        request: SandboxRequest,
        gateway: AgentGatewayPort,
    ) -> ExecutionOutcome:
        if (error := validate_sandbox_request(request)) is not None:
            return error

        return await self.sandbox.execute(request, gateway)


async def ask_all(
    apps: Sequence[AppName], question: str, gateway: AgentGatewayPort
) -> ExecutionOutcome:
    """Ask each app the same question. An app that fails does not cost the other answers."""

    async def ask(app: AppName) -> tuple[str, str]:
        if app not in gateway.app_names:
            return "", "It did not start."
        try:
            return await gateway.ask(app, question), ""
        except Exception as exc:
            return "", str(exc)

    answers = dict(zip(apps, await asyncio.gather(*map(ask, apps)), strict=True))
    errors = "".join(
        f"[No Answer] {app}: {error}\n" for app, (_, error) in answers.items() if error
    )
    if errors and any(answer for answer, _ in answers.values()):
        errors += "Hint: The other answers are complete. Do not ask those apps again.\n"
    return ExecutionOutcome(
        exit_code=ExitStatus.RUNTIME_ERROR if errors else ExitStatus.OK,
        stdout="".join(
            f"=== {app} ===\n{answer or 'No answer.'}\n\n" for app, (answer, _) in answers.items()
        ),
        stderr=errors,
    )


class LimitedGateway:
    """Apply one `HostCallPolicy` to the calls of a script, whatever app they go to.

    The limits are here and not in the apps: the code of an app must not decide about them.
    """

    def __init__(
        self,
        apps: AgentGatewayPort,
        policy: HostCallPolicy,
        *,
        record: Callable[[AppName, float, str], None],
    ) -> None:
        self._apps = apps
        self._max_calls = policy.max_calls
        self._record = record
        self._semaphore = asyncio.Semaphore(policy.max_concurrency)
        self._session_locks: defaultdict[tuple[AppName, str], asyncio.Lock] = defaultdict(
            asyncio.Lock
        )
        self._open_calls: set[asyncio.Task[Any]] = set()
        self._accepted_calls = 0
        self._closing = False

    @property
    def app_names(self) -> tuple[AppName, ...]:
        return self._apps.app_names

    async def __aenter__(self) -> LimitedGateway:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        # Monty does not cancel the calls of a script that failed or timed out.
        # It can also deliver one more call after this point, so `ask` refuses new ones.
        self._closing = True
        for task in self._open_calls:
            task.cancel()
        await asyncio.gather(*self._open_calls, return_exceptions=True)

    async def ask(self, app_name: AppName, prompt: str, session_id: str | None = None) -> str:
        if self._closing:
            raise RuntimeError(f"ADK app '{app_name}' was called after the script ended.")
        # Refuse before the queue: a script that asks for too much must not first pay for the rest.
        if self._accepted_calls >= self._max_calls:
            raise RuntimeError(
                f"A script can make at most {self._max_calls} model calls. "
                "Split the work across runs."
            )
        self._accepted_calls += 1
        lock = self._session_locks[app_name, session_id] if session_id else nullcontext()
        task = asyncio.current_task()
        assert task is not None
        self._open_calls.add(task)
        try:
            # The time limit of a call starts in `_apps`, so time spent here does not count.
            async with lock, self._semaphore:
                return await self._ask_and_record(app_name, prompt, session_id)
        finally:
            self._open_calls.discard(task)

    async def _ask_and_record(self, app_name: AppName, prompt: str, session_id: str | None) -> str:
        started = time.monotonic()
        status = "cancelled"
        try:
            reply = await self._apps.ask(app_name, prompt, session_id)
            status = "ok"
            return reply
        except TimeoutError:
            status = "timeout"
            raise
        except Exception:
            status = "failed"
            raise
        finally:
            self._record(app_name, time.monotonic() - started, status)
