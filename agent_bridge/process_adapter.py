from __future__ import annotations

import asyncio
import json
import sys
from asyncio.subprocess import DEVNULL, PIPE, Process
from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent_bridge.domain import AppName, AppProgram, ModelUsage

_MAX_MESSAGE_BYTES = 64_000_000
# An app that closed its pipe is about to end. Do not interrupt its last work.
_LAST_MOMENT_SECS = 1.0


@dataclass(frozen=True, slots=True)
class ProcessLimits:
    """How long the runner waits for the process of an app before it stops the process."""

    # The first import of ADK can take long, for example when antivirus software checks each file.
    start_secs: float = 120.0
    # An app ends a slow call itself. This is the extra time for an app whose code blocks that.
    after_call_timeout_secs: float = 5.0
    close_secs: float = 10.0


def find_app_folders(*apps_dirs: Path) -> dict[str, Path]:
    """Map each app name to its parent folder, without running any code of an app.

    It names the folders that ADK itself would accept, also when the runner cannot use them. When
    two folders hold an app with the same name, only the one in the last folder counts, also when
    it is broken: code meant for one model provider could otherwise go to another.
    """
    return {
        folder.name: apps_dir
        for apps_dir in apps_dirs
        if apps_dir.is_dir()
        for folder in sorted(apps_dir.iterdir())
        if (folder / "agent.py").is_file() or (folder / "root_agent.yaml").is_file()
    }


class _AppProcess:
    """One running app. It gets only the environment variables in its `AppProgram`."""

    def __init__(
        self, program: AppProgram, call_timeout_secs: float, limits: ProcessLimits
    ) -> None:
        self._program = program
        self._call_timeout_secs = call_timeout_secs
        self._limits = limits
        self._waiting: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._last_id = 0
        self._has_ended = False
        self.description = ""
        self.cleanup_error = ""
        self.usage = ModelUsage()

    async def start(self) -> str:
        """Start the app and return an error line, or an empty text when it is ready."""
        try:
            self._process: Process = await asyncio.create_subprocess_exec(
                sys.executable,
                # `-I`: no module of the folder that is open now can replace one of the app.
                *("-I", "-X", "utf8", "-m", "agent_bridge.app_worker"),
                str(self._program.apps_dir),
                self._program.name.value,
                str(self._call_timeout_secs),
                stdin=PIPE,
                stdout=PIPE,
                env=dict(self._program.environment),
                start_new_session=True,  # `_stop` needs it. Windows ignores it.
                limit=_MAX_MESSAGE_BYTES,
            )
        except OSError as exc:
            return f"Its process did not start: {exc}"
        message: dict[str, Any] = {}
        try:
            async with asyncio.timeout(self._limits.start_secs):
                message = await self._read()
        except TimeoutError:
            message = {"failed": f"It did not start within {self._limits.start_secs:.0f} seconds."}
        finally:  # Also when the user stops the run with Ctrl+C.
            if "description" not in message:
                await self._stop()
        if "description" not in message:
            code = self._process.returncode
            return str(message.get("failed", f"Its process ended at the start, exit code {code}."))
        self.description = str(message["description"])
        self._listener = asyncio.create_task(self._listen())
        return ""

    async def _read(self) -> dict[str, Any]:
        """Return the next message, or an empty one when the process ended or sent no message."""
        assert self._process.stdout is not None
        try:
            message = json.loads(await self._process.stdout.readline() or b"{}")
        except ValueError:
            return {}
        return message if isinstance(message, dict) else {}

    async def _listen(self) -> None:
        try:
            while message := await self._read():
                if "usage" in message:
                    self.usage = ModelUsage(*(int(number) for number in message["usage"]))
                self.cleanup_error = str(message.get("cleanup_error", ""))
                waiting = self._waiting.pop(message.get("id", 0), None)
                if waiting is not None and not waiting.done():
                    waiting.set_result(message)
        except (TypeError, ValueError):
            pass  # Not one of our messages. An app that breaks the protocol is stopped below.
        finally:
            # Nothing more will come, so no call may wait for an answer, also not a later one.
            self._has_ended = True
            for waiting in self._waiting.values():
                waiting.cancel()
            await self._stop()

    async def _stop(self) -> None:
        """End the app, and each program that it started: that one could run forever."""
        with suppress(TimeoutError):
            async with asyncio.timeout(_LAST_MOMENT_SECS):
                await self._process.wait()
                return
        pid = str(self._process.pid)
        if sys.platform == "win32":
            # The full path: Windows looks for a program in the current folder first.
            system = Path(self._program.environment.get("SYSTEMROOT", r"C:\Windows")) / "System32"
            command = [str(system / "taskkill.exe"), "/F", "/T", "/PID", pid]
        else:
            command = ["/bin/kill", "-KILL", "--", f"-{pid}"]
        with suppress(OSError):
            stopper = await asyncio.create_subprocess_exec(
                *command, stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL
            )
            await stopper.wait()
        with suppress(ProcessLookupError):
            self._process.kill()
        await self._process.wait()

    async def ask(self, prompt: str, session_id: str | None) -> str:
        name = self._program.name
        ended = f"The process of ADK app '{name}' ended before it answered."
        if self._has_ended:
            raise RuntimeError(ended)
        self._last_id += 1
        call_id = self._last_id
        request = {"id": call_id, "prompt": prompt, "session_id": session_id}
        answer: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._waiting[call_id] = answer
        assert self._process.stdin is not None
        try:
            async with asyncio.timeout(
                self._call_timeout_secs + self._limits.after_call_timeout_secs
            ):
                self._process.stdin.write(json.dumps(request).encode("ascii") + b"\n")
                await self._process.stdin.drain()
                await asyncio.wait([answer])
        except ConnectionError:
            raise RuntimeError(ended) from None
        except TimeoutError:
            await self._stop()
            raise TimeoutError(
                f"ADK app '{name}' blocked its own time limit of {self._call_timeout_secs}s. "
                "The runner stopped the app."
            ) from None
        finally:
            self._waiting.pop(call_id, None)
        if answer.cancelled():
            raise RuntimeError(ended)
        reply = answer.result()
        if "error" in reply:
            error = TimeoutError if reply.get("timeout") else RuntimeError
            raise error(str(reply["error"]))
        return str(reply["text"])

    async def close(self) -> None:
        assert self._process.stdin is not None
        self._process.stdin.close()
        _, still_open = await asyncio.wait([self._listener], timeout=self._limits.close_secs)
        if still_open:
            await self._stop()
            await self._listener
            self.cleanup_error = f"It did not stop within {self._limits.close_secs:.0f} seconds."


class AppProcessGateway:
    """Driven adapter implementing `AgentGatewayPort`: each app runs in a process of its own."""

    def __init__(
        self,
        programs: Iterable[AppProgram],
        *,
        call_timeout_secs: float,
        limits: ProcessLimits | None = None,
    ) -> None:
        self._programs = tuple(programs)
        self._call_timeout_secs = call_timeout_secs
        self._limits = limits or ProcessLimits()
        self._processes: dict[AppName, _AppProcess] = {}
        self.failures: dict[str, str] = {}

    @property
    def app_names(self) -> tuple[AppName, ...]:
        """Apps that started; the others are in `failures`."""
        return tuple(sorted(self._processes))

    @property
    def descriptions(self) -> dict[str, str]:
        return {name.value: process.description for name, process in self._processes.items()}

    @property
    def cleanup_errors(self) -> dict[str, str]:
        return {
            name.value: process.cleanup_error
            for name, process in self._processes.items()
            if process.cleanup_error
        }

    @property
    def usage(self) -> dict[AppName, ModelUsage]:
        return {name: process.usage for name, process in self._processes.items()}

    async def __aenter__(self) -> AppProcessGateway:
        processes = [
            _AppProcess(program, self._call_timeout_secs, self._limits)
            for program in self._programs
        ]
        errors = await asyncio.gather(*(process.start() for process in processes))
        for program, process, error in zip(self._programs, processes, errors, strict=True):
            if error:
                self.failures[program.name.value] = error
            else:
                self._processes[program.name] = process
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await asyncio.gather(*(process.close() for process in self._processes.values()))

    async def ask(self, app_name: AppName, prompt: str, session_id: str | None = None) -> str:
        return await self._processes[app_name].ask(prompt, session_id)
