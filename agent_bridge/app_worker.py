"""The process of one app. The runner starts it, people do not:

    python -I -X utf8 -m agent_bridge.app_worker APPS_DIR APP_NAME CALL_TIMEOUT_SECS

It gets one JSON message per line on stdin and answers in the same form on stdout. It is a
composition root of its own, but it reads no `.env`: the runner decides what the app may know.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import sys
import threading
import time
from contextlib import suppress
from dataclasses import astuple
from pathlib import Path
from typing import Any, BinaryIO

from agent_bridge.adk_adapter import AdkRunnerGateway, describe_app, error_line, load_app
from agent_bridge.domain import AppName, redact, secret_values

_SDK_LOGGER_NAMES = ("google_adk", "google_genai")
# The runner stops this process earlier. This is for a runner that was killed itself.
_END_WITHOUT_RUNNER_SECS = 30.0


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


class _Pipes:
    """The connection to the runner.

    The app gets other files as its stdin and stdout. Otherwise a `print()` in the app, or a
    program that it starts, would break the messages.
    """

    def __init__(self) -> None:
        self._requests: BinaryIO = os.fdopen(os.dup(0), "rb")
        self._replies: BinaryIO = os.fdopen(os.dup(1), "wb")
        nothing = os.open(os.devnull, os.O_RDONLY)
        os.dup2(nothing, 0)
        os.close(nothing)
        os.dup2(2, 1)

    def send(self, **message: object) -> None:
        with suppress(OSError):  # The runner can be gone.
            self._replies.write(json.dumps(message).encode("ascii") + b"\n")
            self._replies.flush()

    def listen(self) -> asyncio.Queue[bytes]:
        """Return a queue with the requests. An empty item means that the runner is done."""
        queue: asyncio.Queue[bytes] = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def read() -> None:
            for line in self._requests:
                loop.call_soon_threadsafe(queue.put_nowait, line)
            loop.call_soon_threadsafe(queue.put_nowait, b"")
            time.sleep(_END_WITHOUT_RUNNER_SECS)
            os._exit(1)

        # A thread, because asyncio on Windows cannot read such a pipe.
        threading.Thread(target=read, daemon=True).start()
        return queue


def _without_keys(text: str) -> str:
    """Use it for each error text that leaves this process. An app can also set a key itself."""
    return redact(text, secret_values(os.environ))


async def _answer_requests(
    gateway: AdkRunnerGateway, app_name: AppName, pipes: _Pipes, queue: asyncio.Queue[bytes]
) -> None:
    async def answer(request: dict[str, Any]) -> None:
        reply: dict[str, object]
        try:
            text = await gateway.ask(app_name, request["prompt"], request["session_id"])
            reply = {"text": text}
        except Exception as exc:
            reply = {"error": _without_keys(str(exc)), "timeout": isinstance(exc, TimeoutError)}
        pipes.send(id=request["id"], **reply)

    tasks: set[asyncio.Task[None]] = set()
    while line := await queue.get():
        task = asyncio.create_task(answer(json.loads(line)))
        tasks.add(task)
        task.add_done_callback(tasks.discard)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def serve(apps_dir: Path, app_name: AppName, call_timeout_secs: float, pipes: _Pipes) -> None:
    """Load the app, tell the runner about it, and answer until the runner closes the pipe."""
    queue = pipes.listen()  # Before the app loads: it can block there after the runner is gone.
    try:
        app = load_app(apps_dir, app_name)
        description = describe_app(app)
        gateway = AdkRunnerGateway(
            app,
            call_timeout_secs=call_timeout_secs,
            report_usage=lambda usage: pipes.send(usage=astuple(usage)),
        )
    except (Exception, SystemExit) as exc:
        pipes.send(failed=_without_keys(error_line(exc)))
        return
    try:
        async with gateway:
            pipes.send(description=description)
            await _answer_requests(gateway, app_name, pipes, queue)
    except Exception as exc:
        pipes.send(cleanup_error=_without_keys(error_line(exc)))


def main() -> None:
    pipes = _Pipes()
    # On Windows, Ctrl+C reaches this process too. The runner ends it in the normal way.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    configure_sdk_logging(debug=os.getenv("ADKBOX_DEBUG") == "1")
    apps_dir, app_name, call_timeout_secs = sys.argv[1:]
    asyncio.run(serve(Path(apps_dir), AppName(app_name), float(call_timeout_secs), pipes))


if __name__ == "__main__":
    main()
