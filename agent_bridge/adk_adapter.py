from __future__ import annotations

import asyncio
import hashlib
import importlib
import importlib.machinery
import importlib.util
import sys
import uuid
from collections.abc import Callable
from contextlib import aclosing
from pathlib import Path

from google.adk.agents import BaseAgent, LlmAgent
from google.adk.apps import App
from google.adk.events import Event
from google.adk.runners import InMemoryRunner
from google.adk.workflow import BaseNode
from google.genai import types
from pydantic_core import to_json

from agent_bridge.domain import AppName, ModelUsage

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


def load_app(apps_dir: Path, app_name: AppName) -> App:
    """Import one app folder. This runs the code of the app."""
    if not (apps_dir / app_name.value / "agent.py").is_file():
        raise ValueError("The runner needs agent.py. It cannot use root_agent.yaml.")
    agent_mod = importlib.import_module(f"{_resolve_apps_namespace(apps_dir)}.{app_name}.agent")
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


def error_line(exc: BaseException) -> str:
    """Name an error and its cause in one line."""
    # Some errors, such as those of Pydantic, name the cause only after the first line.
    return _one_line(f"{type(exc).__name__}: {exc}").rstrip(": ")


def describe_app(app: App) -> str:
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
    """Driven Google ADK adapter implementing `AgentGatewayPort` via `InMemoryRunner`.

    It runs one app. The limits for all apps together are in `LimitedGateway`. An error text can
    quote a key: `app_worker.py` hides it.
    """

    def __init__(
        self, app: App, *, call_timeout_secs: float, report_usage: Callable[[ModelUsage], None]
    ) -> None:
        """Raises when ADK cannot run `app`."""
        self._runner = InMemoryRunner(app=app)
        # `InMemoryRunner` does not take this `Runner` option as an argument.
        self._runner.auto_create_session = True
        self.app_names = (AppName(app.name),)
        self._call_timeout_secs = call_timeout_secs
        self._is_out_of_daily_quota = False
        self.usage = ModelUsage()
        self._report_usage = report_usage

    async def __aenter__(self) -> AdkRunnerGateway:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self._runner.close()

    def _add_usage(self, usage: ModelUsage) -> None:
        # At once: an app that stops or blocks later has still cost money.
        self.usage += usage
        self._report_usage(self.usage)

    async def ask(
        self,
        app_name: AppName,
        prompt: str,
        session_id: str | None = None,
    ) -> str:
        """Invoke a registered standalone Google ADK App and return its final answer."""
        sid = session_id or f"s_{uuid.uuid4().hex[:12]}"

        try:
            async with asyncio.timeout(self._call_timeout_secs):
                if self._is_out_of_daily_quota:
                    # No retry can help before the next day, so do not start this queued call.
                    raise RuntimeError(f"ADK app '{app_name}' was not called.\n{_DAILY_QUOTA_HINT}")
                self._add_usage(ModelUsage(calls=1))
                message = types.Content(role="user", parts=[types.Part(text=prompt)])
                answers: dict[str, str] = {}
                parallel_agent = ""
                has_result = False

                async with aclosing(
                    self._runner.run_async(
                        user_id="coding_agent",
                        session_id=sid,
                        new_message=message,
                    )
                ) as agen:
                    async for event in agen:
                        if (tokens := event.usage_metadata) and not event.partial:
                            self._add_usage(
                                ModelUsage(
                                    input_tokens=tokens.prompt_token_count or 0,
                                    output_tokens=(tokens.candidates_token_count or 0)
                                    + (tokens.thoughts_token_count or 0),
                                )
                            )
                        if event.error_code:
                            detail = event.error_message or "Unknown ADK model error"
                            failure = f"ADK app '{app_name}' failed [{event.error_code}]: {detail}"
                            if event.error_code == "RESOURCE_EXHAUSTED":
                                # The error names the quota, such as `GenerateRequestsPerDay...`.
                                if "PerDay" in detail:
                                    self._is_out_of_daily_quota = True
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
                f"ADK app '{app_name}' timed out after {self._call_timeout_secs}s."
            ) from exc
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"ADK app '{app_name}' raised {type(exc).__name__}: {exc}") from None
