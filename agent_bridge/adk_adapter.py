from __future__ import annotations

import asyncio
import hashlib
import importlib
import importlib.machinery
import importlib.util
import sys
import uuid
from collections import defaultdict
from contextlib import AsyncExitStack, aclosing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from google.adk.agents import BaseAgent, LlmAgent
from google.adk.apps import App
from google.adk.events import Event
from google.adk.runners import InMemoryRunner
from google.adk.workflow import BaseNode
from google.genai import types
from pydantic_core import to_json

from agent_bridge.domain import AppName, HostCallPolicy, redact

_COMPLETE_FINISH_REASONS = frozenset(
    {types.FinishReason.STOP, types.FinishReason.FINISH_REASON_UNSPECIFIED}
)
_DAILY_QUOTA_HINT = (
    "Hint: The daily quota of this API key is used up, so a rerun fails too. Tell the user to wait "
    "for the reset at midnight Pacific time, or to use a key with active billing."
)
_SHORT_QUOTA_HINT = (
    "Hint: Too many requests in a short time. Wait one minute, then rerun with fewer parallel "
    "calls."
)
# Google gives the same error for a spending limit, and then waiting does not help.
_OTHER_QUOTA_HINT = (
    "Hint: The error above names the limit that this API key reached. Tell the user, and do not "
    "rerun before the limit is changed or reset."
)
# Enough to use the findings of a reply that was cut off, and short enough for an error message.
_KEPT_PARTIAL_CHARS = 4096
_DEFAULT_APPS_DIR = Path(__file__).resolve().parent.parent / "adk_apps"


def _resolve_apps_namespace(apps_dir: Path) -> str:
    """Return the import namespace for `apps_dir` without mutating `sys.path`."""
    resolved = apps_dir.resolve()
    if resolved == _DEFAULT_APPS_DIR:
        return "adk_apps"

    digest = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:12]
    namespace = f"_adkbox_apps_{digest}"
    if namespace not in sys.modules:
        spec = importlib.machinery.ModuleSpec(namespace, loader=None, is_package=True)
        spec.submodule_search_locations = [str(resolved)]
        sys.modules[namespace] = importlib.util.module_from_spec(spec)
    return namespace


@dataclass(frozen=True, slots=True)
class DiscoveredApps:
    """Healthy ADK Apps by name, plus app folders whose `agent.py` failed to load."""

    apps: dict[AppName, App]
    failures: dict[str, str]


def _load_app(namespace: str, apps_dir: Path, app_name: AppName) -> App:
    if not (apps_dir / app_name.value / "agent.py").is_file():
        raise ValueError("The runner needs agent.py. It cannot use root_agent.yaml.")
    agent_mod = importlib.import_module(f"{namespace}.{app_name}.agent")
    candidate_app = getattr(agent_mod, "app", None)
    if isinstance(candidate_app, App):
        if candidate_app.name != app_name.value:
            raise ValueError(
                f"ADK App name '{candidate_app.name}' must match folder "
                f"'{apps_dir.name}/{app_name}'."
            )
        return candidate_app

    candidate_agent = getattr(agent_mod, "root_agent", None)
    if isinstance(candidate_agent, BaseNode):
        return App(name=app_name.value, root_agent=candidate_agent)
    raise ValueError("agent.py defines no valid ADK `app` or `root_agent`.")


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _reason(exc: BaseException) -> str:
    # Some errors, such as those of Pydantic, name the cause only after the first line.
    return _one_line(f"{type(exc).__name__}: {exc}").rstrip(": ")


def list_app_folders(apps_dir: Path) -> list[str]:
    """Name the folders that ADK itself would accept as an app, also when the runner cannot."""
    return [
        folder.name
        for folder in apps_dir.iterdir()
        if (folder / "agent.py").is_file() or (folder / "root_agent.yaml").is_file()
    ]


def discover_adk_apps(*apps_dirs: Path) -> DiscoveredApps:
    """Discover standalone Google ADK Apps in all folders; one broken app never hides others.

    When folders share an app name, only the app in the last folder loads. If that one is broken,
    the other does not take over: code meant for one model provider could then go to another.
    """
    folders: dict[str, Path] = {}
    for apps_dir in apps_dirs:
        if apps_dir.is_dir():
            folders |= dict.fromkeys(list_app_folders(apps_dir), apps_dir)

    apps: dict[AppName, App] = {}
    failures: dict[str, str] = {}
    for name, apps_dir in sorted(folders.items()):
        try:
            app_name = AppName(name)
            apps[app_name] = _load_app(_resolve_apps_namespace(apps_dir), apps_dir, app_name)
        except (Exception, SystemExit) as exc:
            failures[name] = _reason(exc)
    return DiscoveredApps(apps=apps, failures=failures)


@dataclass(frozen=True, slots=True)
class AppsReport:
    """One line per app: what it is, or what is wrong with it."""

    healthy: dict[str, str]
    problems: dict[str, str]


async def check_discovered_apps(discovery: DiscoveredApps) -> AppsReport:
    """Start and stop each app without a model call."""
    healthy: dict[str, str] = {}
    problems = dict(discovery.failures)
    for app_name, app in discovery.apps.items():
        try:
            async with InMemoryRunner(app=app):
                description = _describe(app)
            healthy[app_name.value] = description
        except Exception as exc:
            problems[app_name.value] = _reason(exc)
    return AppsReport(healthy=healthy, problems=problems)


def _describe(app: App) -> str:
    """Name the models and the purpose of `app`. Raises when ADK does not know a model."""
    root = app.root_agent
    models: list[str] = []
    agents = [root] if isinstance(root, BaseAgent) else []
    while agents:
        agent = agents.pop(0)
        agents += agent.sub_agents
        if isinstance(agent, LlmAgent):
            model = agent.canonical_model
            models.append(f"{type(model).__name__} {model.model}")
    names = ", ".join(dict.fromkeys(models)) or type(root).__name__
    description = _one_line(root.description if root else "")
    return f"{names}. {description or 'No description.'}"


@dataclass(slots=True)
class ModelUsage:
    """Model calls and tokens of one app in one run. Output includes thinking tokens."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


def _visible_text(event: Event) -> str:
    """Join the text parts of `event` without the model's thoughts.

    A plain function in a `Workflow` gives its result in `output`, without a text part.
    """
    parts = event.content.parts if event.content and event.content.parts else ()
    text = "\n".join(part.text for part in parts if part.text and not part.thought)
    if text or event.output is None:
        return text
    return event.output if isinstance(event.output, str) else to_json(event.output).decode()


class AdkRunnerGateway:
    """Driven Google ADK adapter implementing `AgentGatewayPort` via `InMemoryRunner`."""

    def __init__(
        self,
        apps: dict[AppName, App],
        *,
        policy: HostCallPolicy | None = None,
        redact_secrets: tuple[str, ...] = (),
    ) -> None:
        resolved_policy = policy or HostCallPolicy()
        self._apps = dict(apps)
        self._policy = resolved_policy
        self._redact_secrets = redact_secrets
        self._semaphore = asyncio.Semaphore(resolved_policy.max_concurrency)
        self._stack = AsyncExitStack()
        self._runners: dict[AppName, InMemoryRunner] = {}
        self._open_calls: set[asyncio.Task[Any]] = set()
        self._closing = False
        self._accepted_calls = 0
        self._out_of_daily_quota: set[AppName] = set()
        self.failures: dict[str, str] = {}
        self.usage: defaultdict[AppName, ModelUsage] = defaultdict(ModelUsage)
        self._session_locks: defaultdict[tuple[AppName, str], asyncio.Lock] = defaultdict(
            asyncio.Lock
        )

    @property
    def app_names(self) -> tuple[AppName, ...]:
        """Apps whose runner started; the others are in `failures`."""
        return tuple(sorted(self._runners))

    async def __aenter__(self) -> AdkRunnerGateway:
        await self._stack.__aenter__()
        try:
            for app_name, app in self._apps.items():
                try:
                    runner = await self._stack.enter_async_context(InMemoryRunner(app=app))
                except Exception as exc:
                    self.failures[app_name.value] = _reason(exc)
                    continue
                # `InMemoryRunner` does not take this `Runner` option as an argument.
                runner.auto_create_session = True
                self._runners[app_name] = runner
        except BaseException:
            await self._stack.aclose()
            raise
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any,
    ) -> None:
        # Monty does not cancel the calls of a script that failed or timed out.
        # It can also deliver one more call after this point, so `ask` refuses new ones.
        self._closing = True
        for task in self._open_calls:
            task.cancel()
        await asyncio.gather(*self._open_calls, return_exceptions=True)
        await self._stack.__aexit__(exc_type, exc_val, exc_tb)

    async def ask(
        self,
        app_name: AppName,
        prompt: str,
        session_id: str | None = None,
    ) -> str:
        """Invoke a registered standalone Google ADK App and return its final answer."""
        if self._closing:
            raise RuntimeError(f"ADK app '{app_name}' was called after the script ended.")
        runner = self._runners.get(app_name)
        if runner is None:
            available = ", ".join(str(name) for name in sorted(self._runners)) or "<none>"
            raise ValueError(f"Unknown ADK app '{app_name}'. Available: {available}")
        # Refuse before the queue: a script that asks for too much must not first pay for the rest.
        if self._accepted_calls >= self._policy.max_calls:
            raise RuntimeError(
                f"A script can make at most {self._policy.max_calls} model calls. "
                "Split the work across runs."
            )
        self._accepted_calls += 1

        sid = session_id or f"s_{uuid.uuid4().hex[:12]}"
        lock = self._session_locks[app_name, sid]
        task = asyncio.current_task()
        assert task is not None
        self._open_calls.add(task)

        try:
            # The timeout comes last, so time spent queued does not use up the call's budget.
            async with lock, self._semaphore, asyncio.timeout(self._policy.call_timeout_secs):
                if app_name in self._out_of_daily_quota:
                    # No retry can help before the next day, so do not start this queued call.
                    raise RuntimeError(f"ADK app '{app_name}' was not called.\n{_DAILY_QUOTA_HINT}")
                usage = self.usage[app_name]
                usage.calls += 1
                message = types.Content(role="user", parts=[types.Part(text=prompt)])
                answers: dict[str, str] = {}
                parallel_agent = ""
                has_result = False

                async with aclosing(
                    runner.run_async(
                        user_id="coding_agent",
                        session_id=sid,
                        new_message=message,
                    )
                ) as agen:
                    async for event in agen:
                        if (tokens := event.usage_metadata) and not event.partial:
                            usage.input_tokens += tokens.prompt_token_count or 0
                            usage.output_tokens += (tokens.candidates_token_count or 0) + (
                                tokens.thoughts_token_count or 0
                            )
                        if event.error_code:
                            detail = event.error_message or "Unknown ADK model error"
                            failure = f"ADK app '{app_name}' failed [{event.error_code}]: {detail}"
                            if event.error_code == "RESOURCE_EXHAUSTED":
                                # The error names the quota, such as `GenerateRequestsPerDay...`.
                                if "PerDay" in detail:
                                    self._out_of_daily_quota.add(app_name)
                                    failure += f"\n{_DAILY_QUOTA_HINT}"
                                elif "PerMinute" in detail:
                                    failure += f"\n{_SHORT_QUOTA_HINT}"
                                else:
                                    failure += f"\n{_OTHER_QUOTA_HINT}"
                            raise RuntimeError(failure)
                        if not event.is_final_response():
                            continue
                        text = _visible_text(event)
                        reason = event.finish_reason
                        if reason is not None and reason not in _COMPLETE_FINISH_REASONS:
                            partial = text.strip()[:_KEPT_PARTIAL_CHARS]
                            raise RuntimeError(
                                f"ADK app '{app_name}' stopped before it finished its reply "
                                f"[{reason.value}]."
                                + (f" The reply starts with:\n{partial}" if partial else "")
                            )
                        # A `Workflow` marks its own result with its path, which has no `/`. A slow
                        # side step can report later, and its text is not the answer.
                        is_result = any("/" not in p for p in event.node_info.output_for or ())
                        if text.strip() and (is_result or not has_result):
                            has_result = is_result
                            # The last answer counts. Only the agents of one `ParallelAgent` all
                            # keep theirs: they have branches such as `team.safety`, `team.style`.
                            parent, _, branch = (event.branch or "").partition(".")
                            if not branch or parent != parallel_agent:
                                answers.clear()
                            parallel_agent = parent
                            answers[branch] = text

                if not answers:
                    raise RuntimeError(f"ADK app '{app_name}' returned no text.")
                if len(answers) == 1:
                    return next(iter(answers.values()))
                return "\n\n".join(f"{name}:\n{text}" for name, text in sorted(answers.items()))
        except TimeoutError as exc:
            raise TimeoutError(
                f"ADK app '{app_name}' timed out after {self._policy.call_timeout_secs}s."
            ) from exc
        except RuntimeError as exc:
            scrubbed = redact(str(exc), self._redact_secrets)
            if scrubbed != str(exc):
                raise RuntimeError(scrubbed) from None
            raise
        except Exception as exc:
            detail = redact(str(exc), self._redact_secrets)
            raise RuntimeError(
                f"ADK app '{app_name}' raised {type(exc).__name__}: {detail}"
            ) from None
        finally:
            self._open_calls.discard(task)
