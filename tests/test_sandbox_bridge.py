from __future__ import annotations

import ast
import asyncio
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from collections.abc import AsyncGenerator, Iterator
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest
import yaml
from google.adk.agents import Agent, BaseAgent, ParallelAgent, SequentialAgent  # pyrefly: ignore[deprecated]
from google.adk.apps import App
from google.adk.models import BaseLlm, Gemini, LlmCapabilities, LlmRequest, LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.workflow import START, BaseNode, JoinNode, Workflow
from google.genai import types

from adk_apps.architect import agent as architect_agent
from adk_apps.architect.agent import build_app as build_architect_app
from adk_apps.reviewer import agent as reviewer_agent
from adk_apps.reviewer.agent import build_app as build_reviewer_app
from agent_bridge.adk_adapter import AdkRunnerGateway, load_app
from agent_bridge.app_worker import configure_sdk_logging
from agent_bridge.application import LimitedGateway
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
    validate_disjoint_mounts,
)
from agent_bridge.process_adapter import AppProcessGateway, find_app_folders
from agent_bridge.run_adk_sandbox import (
    ADK_APPS_DIR,
    REPO_ROOT,
    ScriptInput,
    ScriptInputError,
    check_apps,
    read_script,
    run_script,
)
from src.adapters import InMemoryInvoiceRepository
from src.domain import Invoice, InvoiceLine, Money
from src.service import SplitInvoiceUseCase
from tests.conftest import write_user_setting

BRIDGE_DIR = REPO_ROOT / "agent_bridge"
SRC_DIR = REPO_ROOT / "src"


class FakeAgentGateway:
    """Deterministic in-memory `AgentGatewayPort` fake requiring zero monkeypatching."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str | None]] = []
        self._names = (AppName("architect"), AppName("reviewer"))

    @property
    def app_names(self) -> tuple[AppName, ...]:
        return self._names

    async def ask(
        self,
        app_name: AppName,
        prompt: str,
        session_id: str | None = None,
    ) -> str:
        self.calls.append((app_name.value, prompt, session_id))
        if app_name.value == "reviewer":
            return "ZeroDivisionError when participants <= 0"
        if "boundary" in prompt:
            return "The use case trusts its caller."
        return "Enforce positive participant count via a domain Value Object."


class SlowFakeAgentGateway(FakeAgentGateway):
    """`FakeAgentGateway` whose replies take `delay_secs`, for wall-clock limit tests."""

    def __init__(self, delay_secs: float) -> None:
        super().__init__()
        self._delay_secs = delay_secs

    async def ask(
        self,
        app_name: AppName,
        prompt: str,
        session_id: str | None = None,
    ) -> str:
        await asyncio.sleep(self._delay_secs)
        return await super().ask(app_name, prompt, session_id)


class FailingFakeAgentGateway(FakeAgentGateway):
    """`FakeAgentGateway` whose calls all fail with `message`."""

    def __init__(self, message: str) -> None:
        super().__init__()
        self._message = message

    async def ask(
        self,
        app_name: AppName,
        prompt: str,
        session_id: str | None = None,
    ) -> str:
        raise RuntimeError(self._message)


class SlowClosePlugin(BasePlugin):
    """Plugin that needs time to shut down, like an app with a remote toolset."""

    async def close(self) -> None:
        await asyncio.sleep(0.5)


class DeterministicFakeLlm(BaseLlm):
    """Offline `BaseLlm` stub for verifying `AdkRunnerGateway` behavior without network calls."""

    delay_secs: float = 0.0
    error_code: str | None = None
    error_message: str | None = None
    finish_reason: types.FinishReason | None = None
    thought_only: bool = False
    reply_text: str | None = None
    usage: types.GenerateContentResponseUsageMetadata | None = None
    history_lengths: tuple[int, ...] = ()

    @property
    def capabilities(self) -> LlmCapabilities:
        return LlmCapabilities(output_schema_and_tools=False)

    async def generate_content_async(
        self,
        llm_request: LlmRequest,
        stream: bool = False,
    ) -> AsyncGenerator[LlmResponse, None]:
        del stream
        self.history_lengths += (len(llm_request.contents),)
        if self.delay_secs > 0:
            await asyncio.sleep(self.delay_secs)
        if self.error_code:
            yield LlmResponse(
                error_code=self.error_code,
                error_message=self.error_message,
            )
            return

        user_turns = [
            " ".join(p.text for p in content.parts if p.text)
            for content in llm_request.contents
            if content.role == "user" and content.parts
        ]
        reply = f"turns={len(user_turns)} last={user_turns[-1] if user_turns else ''}"
        if self.reply_text is not None:
            reply = self.reply_text
        parts = [types.Part(text="hidden reasoning", thought=True)]
        if not self.thought_only:
            parts.append(types.Part(text=reply))
        yield LlmResponse(
            content=types.Content(role="model", parts=parts),
            finish_reason=self.finish_reason,
            usage_metadata=self.usage,
            turn_complete=True,
        )


@asynccontextmanager
async def _limited(
    apps: AdkRunnerGateway, policy: HostCallPolicy | None = None
) -> AsyncGenerator[LimitedGateway]:
    """Put the limits of a run around the apps, as the runner does."""
    async with (
        apps,
        LimitedGateway(apps, policy or HostCallPolicy(), record=lambda *_: None) as limited,
    ):
        yield limited


def _gateway(app: App, *, call_timeout_secs: float = 5.0) -> AdkRunnerGateway:
    return AdkRunnerGateway(
        app, call_timeout_secs=call_timeout_secs, report_usage=lambda usage: None
    )


def _reviewer_with(model: BaseLlm, *, call_timeout_secs: float = 5.0) -> AdkRunnerGateway:
    return _gateway(build_reviewer_app(model=model), call_timeout_secs=call_timeout_secs)


def _load_apps(*apps_dirs: Path) -> dict[str, App]:
    """Load the apps in this process, so that a test can look at them."""
    folders = find_app_folders(*apps_dirs)
    return {name: load_app(folder, AppName(name)) for name, folder in folders.items()}


async def _start_apps(*apps_dirs: Path) -> AppProcessGateway:
    """Start and stop each app in its own process, as `--check` does."""
    programs = [
        AppProgram(AppName(name), folder, dict(os.environ))
        for name, folder in find_app_folders(*apps_dirs).items()
    ]
    async with AppProcessGateway(programs, call_timeout_secs=5.0) as gateway:
        pass
    return gateway


def _imported_targets(py_file: Path, package_name: str) -> set[str]:
    """Return all top-level and intra-package module names imported by `py_file`."""
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    targets: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                targets.add(alias.name)
                targets.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                if node.module:
                    targets.add(f"{package_name}.{node.module}")
                else:
                    for alias in node.names:
                        targets.add(f"{package_name}.{alias.name}")
            elif node.module:
                targets.add(node.module)
                targets.add(node.module.split(".")[0])
                if node.module == package_name:
                    for alias in node.names:
                        targets.add(f"{package_name}.{alias.name}")
    return targets


# Guards RULE-001 in docs/project-records/HARD_RULES.md.
def test_adk_apps_bounded_context_has_zero_bridge_src_or_monty_imports() -> None:
    forbidden = {"agent_bridge", "pydantic_monty", "src"}
    py_files = list(ADK_APPS_DIR.rglob("*.py"))
    assert py_files, "Expected standalone ADK app files under adk_apps/"

    for py_file in py_files:
        imports = _imported_targets(py_file, "adk_apps")
        leaked = imports & forbidden
        assert not leaked, f"{py_file} violated bounded-context isolation: {sorted(leaked)}"


def test_agent_bridge_follows_inward_hexagonal_dependency_rule() -> None:
    outer_sdks = {"google", "pydantic_monty", "dotenv", "os"}

    for core_mod in ("domain.py", "ports.py", "application.py"):
        imports = _imported_targets(BRIDGE_DIR / core_mod, "agent_bridge")
        assert not (imports & outer_sdks), (
            f"{core_mod} must not import SDKs or os: {imports & outer_sdks}"
        )
        forbidden_adapters = {
            "agent_bridge.adk_adapter",
            "agent_bridge.app_worker",
            "agent_bridge.monty_adapter",
            "agent_bridge.process_adapter",
            "agent_bridge.run_adk_sandbox",
        }
        assert not (imports & forbidden_adapters), f"{core_mod} imported outer adapter: {imports}"

    adk_imports = _imported_targets(BRIDGE_DIR / "adk_adapter.py", "agent_bridge")
    assert "os" not in adk_imports
    assert "dotenv" not in adk_imports
    assert "pydantic_monty" not in adk_imports
    assert "agent_bridge.monty_adapter" not in adk_imports
    assert "agent_bridge.run_adk_sandbox" not in adk_imports

    monty_imports = _imported_targets(BRIDGE_DIR / "monty_adapter.py", "agent_bridge")
    assert "os" not in monty_imports
    assert "dotenv" not in monty_imports
    assert "google" not in monty_imports
    assert "agent_bridge.adk_adapter" not in monty_imports
    assert "agent_bridge.run_adk_sandbox" not in monty_imports

    process_imports = _imported_targets(BRIDGE_DIR / "process_adapter.py", "agent_bridge")
    assert not (process_imports & outer_sdks)
    assert {name for name in process_imports if name.startswith("agent_bridge.")} == {
        "agent_bridge.domain"
    }


def test_the_code_of_an_app_never_runs_in_the_process_that_holds_all_keys() -> None:
    """Only the process of one app may load ADK and the app. It must not read `.env`."""
    root_imports = _imported_targets(BRIDGE_DIR / "run_adk_sandbox.py", "agent_bridge")
    assert not (root_imports & {"google", "agent_bridge.adk_adapter", "agent_bridge.app_worker"})
    worker_imports = _imported_targets(BRIDGE_DIR / "app_worker.py", "agent_bridge")
    assert not (worker_imports & {"dotenv", "pydantic_monty", "agent_bridge.run_adk_sandbox"})


def test_src_reference_slice_follows_inward_hexagonal_dependency_rule() -> None:
    domain_imports = _imported_targets(SRC_DIR / "domain.py", "src")
    assert not (domain_imports & {"src.ports", "src.service", "src.adapters"})

    ports_imports = _imported_targets(SRC_DIR / "ports.py", "src")
    assert not (ports_imports & {"src.service", "src.adapters"})

    service_imports = _imported_targets(SRC_DIR / "service.py", "src")
    assert "src.adapters" not in service_imports

    adapter_imports = _imported_targets(SRC_DIR / "adapters.py", "src")
    assert "src.service" not in adapter_imports


def test_src_reference_billing_slice_behavior() -> None:
    invoice = Invoice(
        invoice_id="INV-100",
        lines=(
            InvoiceLine("Architecture Workshop", Money(Decimal("150.00"), "USD"), quantity=2),
            InvoiceLine("Code Audit", Money(Decimal("90.00"), "USD"), quantity=1),
        ),
    )
    repo = InMemoryInvoiceRepository((invoice,))
    use_case = SplitInvoiceUseCase(repository=repo)

    share = use_case.split_equally("INV-100", participants=3)
    assert share == Money(Decimal("130.00"), "USD")


def test_domain_value_objects_enforce_invariants(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Invalid ADK app name"):
        AppName("bad-hyphen")
    with pytest.raises(ValueError, match="Invalid ADK app name"):
        AppName("user")
    with pytest.raises(ValueError, match="Invalid ADK app name"):
        AppName("async")
    with pytest.raises(ValueError, match="non-root absolute POSIX path"):
        ReadOnlyMount(host_dir=tmp_path, virtual_path="relative/path")
    with pytest.raises(ValueError, match="non-root absolute POSIX path"):
        ReadOnlyMount(host_dir=tmp_path, virtual_path="//double")
    with pytest.raises(ValueError, match=r"without '\.' or '\.\.' segments"):
        ReadOnlyMount(host_dir=tmp_path, virtual_path="/src/..")
    with pytest.raises(ValueError, match="positive finite"):
        SandboxQuota(max_memory_bytes=0)
    with pytest.raises(ValueError, match="positive finite"):
        SandboxQuota(max_wall_duration_secs=float("inf"))
    with pytest.raises(ValueError, match="finite timeout"):
        HostCallPolicy(call_timeout_secs=float("nan"))
    with pytest.raises(ValueError, match="finite Decimal"):
        Money(Decimal("NaN"), "USD")
    with pytest.raises(ValueError, match="positive integer"):
        InvoiceLine("Item", Money(Decimal("10.00"), "USD"), quantity=True)


@pytest.mark.parametrize("agent_module", [reviewer_agent, architect_agent])
@pytest.mark.parametrize("name", ["gemini-3.8-flash", "gemini:gemini-3.8-flash"])
def test_gemini_model_names_get_bounded_retries(agent_module: ModuleType, name: str) -> None:
    model = agent_module.resolve_model(name)
    assert isinstance(model, Gemini)
    assert model.model == "gemini-3.8-flash"
    assert model.retry_options is not None
    # The waits double from `initial_delay`. They must outlast a short overload of Gemini, and leave
    # enough of the time limit for the answer.
    options = model.retry_options
    assert options.attempts is not None
    assert options.initial_delay is not None
    assert options.max_delay is not None
    waits = [
        min(options.initial_delay * 2**i, options.max_delay) for i in range(options.attempts - 1)
    ]
    assert 30 <= sum(waits) < HostCallPolicy().call_timeout_secs / 2


@pytest.mark.parametrize("agent_module", [reviewer_agent, architect_agent])
def test_unknown_model_names_pass_through_unchanged(agent_module: ModuleType) -> None:
    assert agent_module.resolve_model("unregistered-model") == "unregistered-model"


def test_the_apps_of_this_repository_load() -> None:
    apps = _load_apps(ADK_APPS_DIR)
    assert {"architect", "reviewer"}.issubset(apps)
    assert all(isinstance(app, App) for app in apps.values())


def test_agents_md_lists_exactly_the_discovered_apps() -> None:
    """Coding agents learn the app names from AGENTS.md, so they must match."""
    agents_md = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    documented = re.findall(r"^- `await (\w+)\.ask\(prompt: str", agents_md, re.M)
    imported = re.search(r"^- `from adk import ([\w, ]+)`", agents_md, re.M)
    assert imported is not None
    discovered = sorted(find_app_folders(ADK_APPS_DIR))
    assert sorted(documented) == discovered
    assert sorted(imported.group(1).split(", ")) == discovered


def _write_minimal_app(apps_dir: Path, name: str, agent_source: str) -> None:
    package = apps_dir / name
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("from . import agent\n", encoding="utf-8")
    (package / "agent.py").write_text(agent_source, encoding="utf-8")


_HEALTHY_AGENT_SOURCE = """from google.adk.agents import Agent
from google.adk.apps import App

root_agent = Agent(name="healthy_agent", model="gemini-3.8-flash")
app = App(name="healthy", root_agent=root_agent)
"""


@pytest.mark.parametrize(
    ("agent_source", "reason"),
    [
        ("import module_that_does_not_exist\n", "module_that_does_not_exist"),
        ("import sys\nsys.exit('setting missing')\n", "setting missing"),
        ("rootagent = 'misspelled'\n", "root_agent"),
    ],
)
async def test_a_broken_app_is_reported_and_the_healthy_one_still_starts(
    tmp_path: Path, agent_source: str, reason: str
) -> None:
    apps_dir = tmp_path / "apps"
    _write_minimal_app(apps_dir, "healthy", _HEALTHY_AGENT_SOURCE)
    _write_minimal_app(apps_dir, "broken", agent_source)

    gateway = await _start_apps(apps_dir)

    assert gateway.app_names == (AppName("healthy"),)
    assert list(gateway.failures) == ["broken"]
    assert reason in gateway.failures["broken"]


def _copy_real_apps(tmp_path: Path) -> Path:
    apps_dir = tmp_path / "adk_apps"
    for name in ("architect", "reviewer"):
        shutil.copytree(
            ADK_APPS_DIR / name,
            apps_dir / name,
            ignore=shutil.ignore_patterns(".env*", "__pycache__"),
        )
    return apps_dir


def _discovered_models(apps_dir: Path) -> dict[str, str]:
    models: dict[str, str] = {}
    for name, app in _load_apps(apps_dir).items():
        model = getattr(app.root_agent, "model", None)
        assert isinstance(model, Gemini), f"{name} has no Gemini retries: {model!r}"
        models[name] = model.model
    return models


def test_app_dotenv_model_applies_only_to_that_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    apps_dir = _copy_real_apps(tmp_path)
    (apps_dir / "architect" / ".env").write_text(
        "ADK_MODEL=gemini-app-only\nADKBOX_TEST_APP_VALUE=kept\n", encoding="utf-8"
    )
    monkeypatch.setenv("ADK_MODEL", "gemini-shared")
    monkeypatch.setenv("ADKBOX_TEST_APP_VALUE", "placeholder")
    monkeypatch.delenv("ADKBOX_TEST_APP_VALUE")

    assert _discovered_models(apps_dir) == {
        "architect": "gemini-app-only",
        "reviewer": "gemini-shared",
    }
    assert os.environ["ADK_MODEL"] == "gemini-shared"
    assert os.environ["ADKBOX_TEST_APP_VALUE"] == "kept"


def test_app_dotenv_model_does_not_leak_when_no_shared_model_is_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    apps_dir = _copy_real_apps(tmp_path)
    (apps_dir / "architect" / ".env").write_text("ADK_MODEL=gemini-app-only\n", encoding="utf-8")
    monkeypatch.setenv("ADK_MODEL", "placeholder")
    monkeypatch.delenv("ADK_MODEL")

    models = _discovered_models(apps_dir)

    assert models["architect"] == "gemini-app-only"
    assert models["reviewer"] != "gemini-app-only"


def test_empty_model_setting_uses_the_default_with_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ADK_MODEL", "")
    assert all(_discovered_models(_copy_real_apps(tmp_path)).values())


@pytest.mark.parametrize(
    ("apps", "key_name"),
    [
        ("real", "GOOGLE_API_KEY"),
        ("minimal", "GOOGLE_API_KEY"),
        ("minimal", "AZURE_OPENAI_API_KEY"),
    ],
)
async def test_empty_api_key_in_the_shell_does_not_hide_the_key_in_dotenv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, apps: str, key_name: str
) -> None:
    """`real` covers the apps on their own, as under `adk web`; `minimal` covers the runner."""
    (tmp_path / ".env").write_text(f"{key_name}=key-from-dotenv\n", encoding="utf-8")
    monkeypatch.setenv(key_name, "")
    if apps == "real":
        _load_apps(_copy_real_apps(tmp_path))
    else:
        (tmp_path / "src").mkdir()
        _write_minimal_app(tmp_path / "adk_apps", "healthy", _HEALTHY_AGENT_SOURCE)
        await run_script("print('ok')", repo_root=tmp_path)
    assert os.environ[key_name] == "key-from-dotenv"


async def test_run_succeeds_and_names_skipped_app_when_another_app_is_broken(
    tmp_path: Path,
) -> None:
    (tmp_path / "src").mkdir()
    _write_minimal_app(tmp_path / "adk_apps", "healthy", _HEALTHY_AGENT_SOURCE)
    _write_minimal_app(tmp_path / "adk_apps", "broken", "raise RuntimeError('half-built')\n")

    outcome = await run_script(
        "from adk import healthy\nprint('still works')",
        apps=(AppName("healthy"), AppName("broken")),
        repo_root=tmp_path,
    )

    assert outcome.exit_code == ExitStatus.OK
    assert outcome.stdout == "still works\n"
    assert "[App Skipped] broken" in outcome.stderr


async def test_a_script_can_import_apps_from_the_users_own_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_root = tmp_path / "repo"
    (repo_root / "src").mkdir(parents=True)
    _write_minimal_app(repo_root / "adk_apps", "healthy", _HEALTHY_AGENT_SOURCE)
    own_apps = tmp_path / "company apps"
    _write_minimal_app(own_apps, "mine", _HEALTHY_AGENT_SOURCE.replace('"healthy"', '"mine"'))
    write_user_setting(monkeypatch, repo_root, "ADKBOX_APPS_DIR", f" {own_apps} ")
    write_user_setting(monkeypatch, repo_root, "ADKBOX_ALLOWED_APPS", "healthy; mine")

    outcome = await run_script(
        "from adk import healthy, mine\nprint('both')",
        apps=(AppName("healthy"), AppName("mine")),
        repo_root=repo_root,
    )

    assert (outcome.exit_code, outcome.stdout) == (ExitStatus.OK, "both\n"), outcome.stderr


@pytest.mark.parametrize("own_app_works", [True, False])
async def test_an_own_app_replaces_the_app_with_the_same_name(
    tmp_path: Path, own_app_works: bool
) -> None:
    """A broken own app must not give its name back: the code could then go to another company."""
    own_source = _HEALTHY_AGENT_SOURCE.replace("model=", 'description="My own.", model=')
    _write_minimal_app(tmp_path / "adk_apps", "healthy", _HEALTHY_AGENT_SOURCE)
    _write_minimal_app(
        tmp_path / "own", "healthy", own_source if own_app_works else "raise RuntimeError('broken')"
    )

    gateway = await _start_apps(tmp_path / "adk_apps", tmp_path / "own")

    own = {"healthy": "Gemini gemini-3.8-flash. My own."}
    assert gateway.descriptions == (own if own_app_works else {})
    assert list(gateway.failures) == ([] if own_app_works else ["healthy"])


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ("relative/apps", "full path"),
        ("{root}/missing", "full path"),
        ("{root}/file.txt", "full path"),
        ("{root}/company", "holds no app"),
        ("{root}/company/apps/healthy", "name its parent folder"),
    ],
)
async def test_a_wrong_folder_for_own_apps_is_a_configuration_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str, reason: str
) -> None:
    """The run must stop: otherwise a demo app could get the code meant for an own app."""
    (tmp_path / "src").mkdir()
    (tmp_path / "file.txt").write_text("", encoding="utf-8")
    _write_minimal_app(tmp_path / "company" / "apps", "healthy", _HEALTHY_AGENT_SOURCE)
    write_user_setting(monkeypatch, tmp_path, "ADKBOX_APPS_DIR", value.format(root=tmp_path))
    for outcome in (
        await run_script("print('nope')", repo_root=tmp_path),
        await check_apps(repo_root=tmp_path),
    ):
        assert outcome.exit_code == ExitStatus.VALIDATION_ERROR
        assert "[Configuration Error] ADKBOX_APPS_DIR" in outcome.stderr
        assert reason in outcome.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="chmod cannot block a folder on Windows")
async def test_a_blocked_folder_for_own_apps_is_a_configuration_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An outer sandbox can refuse to say even whether the folder exists."""
    (tmp_path / "src").mkdir()
    blocked = tmp_path / "blocked"
    _write_minimal_app(blocked / "apps", "healthy", _HEALTHY_AGENT_SOURCE)
    write_user_setting(monkeypatch, tmp_path, "ADKBOX_APPS_DIR", str(blocked / "apps"))
    blocked.chmod(0o000)
    try:
        outcome = await check_apps(repo_root=tmp_path)
    finally:
        blocked.chmod(0o755)
    assert outcome.exit_code == ExitStatus.VALIDATION_ERROR
    assert "[Configuration Error] ADKBOX_APPS_DIR" in outcome.stderr


@pytest.mark.parametrize(
    ("folder", "file_name", "reason"),
    [("my-app", "agent.py", "my-app"), ("yaml_app", "root_agent.yaml", "agent.py")],
)
async def test_a_folder_that_adk_accepts_but_the_runner_cannot_use_is_reported(
    tmp_path: Path, folder: str, file_name: str, reason: str
) -> None:
    apps_dir = tmp_path / "adk_apps"
    (apps_dir / folder).mkdir(parents=True)
    (apps_dir / folder / file_name).write_text(_HEALTHY_AGENT_SOURCE, encoding="utf-8")
    (apps_dir / "docs").mkdir()
    outcome = await check_apps(repo_root=tmp_path)
    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    _, *report = outcome.stdout.splitlines()
    assert len(report) == 1
    assert report[0].startswith(f"[App Problem] {folder}: ValueError: ")
    assert reason in report[0]


async def test_an_app_without_an_init_file_loads_as_in_adk(tmp_path: Path) -> None:
    _write_minimal_app(tmp_path, "healthy", "from . import helper\n" + _HEALTHY_AGENT_SOURCE)
    (tmp_path / "healthy" / "helper.py").write_text("", encoding="utf-8")
    (tmp_path / "healthy" / "__init__.py").unlink()
    gateway = await _start_apps(tmp_path)
    assert (gateway.app_names, gateway.failures) == ((AppName("healthy"),), {})


async def test_check_names_the_model_of_each_app_and_every_problem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    apps_dir = tmp_path / "adk_apps"
    described = _HEALTHY_AGENT_SOURCE.replace("model=", 'description="Checks\\nstock.", model=')
    _write_minimal_app(apps_dir, "healthy", described)
    outcome = await check_apps(repo_root=tmp_path)
    assert outcome.exit_code == ExitStatus.OK
    assert "[App OK] healthy: Gemini gemini-3.8-flash. Checks stock.\n" in outcome.stdout
    assert str(apps_dir) in outcome.stdout

    _write_minimal_app(apps_dir, "broken", "raise RuntimeError('TOP_SECRET_VALUE')\n")
    _write_minimal_app(apps_dir, "duplicate", _DUPLICATE_PLUGIN_AGENT_SOURCE)
    unknown_model = _HEALTHY_AGENT_SOURCE.replace("gemini-3.8-flash", "openai/unknown")
    _write_minimal_app(apps_dir, "unknown", unknown_model.replace('"healthy"', '"unknown"'))
    monkeypatch.setenv("GOOGLE_API_KEY", "TOP_SECRET_VALUE")
    outcome = await check_apps(repo_root=tmp_path)
    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert "[App OK] healthy: " in outcome.stdout
    for problem in ("broken: RuntimeError", "duplicate: ValueError", "unknown: ValueError"):
        assert f"[App Problem] {problem}" in outcome.stdout
    assert "TOP_SECRET_VALUE" not in outcome.stdout


async def test_a_long_app_error_is_cut_only_after_the_key_is_hidden(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Otherwise a key at the place of the cut stays half visible."""
    (tmp_path / "src").mkdir()
    secret = "SECRET" * 100
    source = f"raise RuntimeError('{'x' * 200} {secret} {'y' * 5000}')\n"
    _write_minimal_app(tmp_path / "adk_apps", "broken", source)
    monkeypatch.setenv("GOOGLE_API_KEY", secret)
    run = await run_script("print('ok')", apps=(AppName("broken"),), repo_root=tmp_path)
    check = await check_apps(repo_root=tmp_path)
    for text in (run.stderr, check.stdout):
        assert "broken: RuntimeError: xxx" in text
        assert "SECRET" not in text
        assert len(text) < 1000


async def test_the_guide_shows_an_app_and_a_report_that_are_correct(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    guide = (REPO_ROOT / "docs" / "build-an-app.md").read_text(encoding="utf-8")
    template = guide.split("```python\n", 1)[1].split("```", 1)[0]
    _write_minimal_app(tmp_path / "own", "stock_checker", template)
    _write_minimal_app(tmp_path / "own", "price-list", template)
    _write_minimal_app(tmp_path / "own", "tax_checker", template)
    write_user_setting(monkeypatch, tmp_path, "ADKBOX_APPS_DIR", str(tmp_path / "own"))
    monkeypatch.setenv("GOOGLE_API_KEY", "a-key")
    write_user_setting(monkeypatch, tmp_path, "ADKBOX_ALLOWED_APPS", "stock_checker=GOOGLE_API_KEY")

    report = (await check_apps(repo_root=tmp_path)).stdout.splitlines()

    for header in ("[App OK]", "[App Not Allowed]"):
        assert next(line for line in report if line.startswith(header)) in guide
    problem = next(line for line in report if line.startswith("[App Problem]"))
    example = next(line for line in guide.splitlines() if line.startswith("[App Problem]"))
    assert problem.startswith(example.removesuffix(" ..."))


async def test_the_python_programs_in_the_guide_work_as_apps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The separate program must keep letters outside ASCII on Windows, and load its own `.env`."""
    guide = (REPO_ROOT / "docs" / "build-an-app.md").read_text(encoding="utf-8")
    examples = re.findall(r"```python\n(.*?)```", guide, re.S)
    own_function = next(example for example in examples if "def net_price(" in example)
    other_program = next(example for example in examples if "subprocess.run(" in example)
    program = tmp_path / "price-tool" / "main.py"
    program.parent.mkdir()
    program.write_text(
        "import os, sys\nfrom dotenv import load_dotenv\n"
        "load_dotenv()\nprint(sys.stdin.read().upper(), os.environ['CURRENCY'])\n",
        encoding="utf-8",
    )
    program.with_name(".env").write_text("CURRENCY=euro\n", encoding="utf-8")
    for shown, path in (
        (r'r"C:\work\price-tool\.venv\Scripts\python.exe"', sys.executable),
        (r'r"C:\work\price-tool\main.py"', str(program)),
    ):
        assert shown in other_program
        other_program = other_program.replace(shown, repr(path))
    (tmp_path / "src").mkdir()
    _write_minimal_app(tmp_path / "own", "net_price", own_function)
    _write_minimal_app(tmp_path / "own", "price_tool", other_program)
    write_user_setting(monkeypatch, tmp_path, "ADKBOX_APPS_DIR", str(tmp_path / "own"))
    write_user_setting(monkeypatch, tmp_path, "ADKBOX_ALLOWED_APPS", "net_price;price_tool")

    outcome = await run_script(
        "from adk import net_price, price_tool\n"
        "print(await net_price.ask('121'), await price_tool.ask('café €'))",
        apps=(AppName("net_price"), AppName("price_tool")),
        repo_root=tmp_path,
    )
    assert outcome.stdout == "100.00 CAFÉ € euro\n\n", outcome.stderr


async def test_the_check_accepts_the_apps_of_this_repository(tmp_path: Path) -> None:
    """A copy, so that the `.env` of the developer cannot change the result."""
    ignored = shutil.ignore_patterns(".env", "__pycache__")
    shutil.copytree(ADK_APPS_DIR, tmp_path / "adk_apps", ignore=ignored)
    outcome = await check_apps(repo_root=tmp_path)
    assert outcome.exit_code == ExitStatus.OK, outcome.stdout
    assert "[App OK] architect: " in outcome.stdout
    assert "[App OK] reviewer: " in outcome.stdout


def test_cli_lists_the_apps_and_an_empty_list_allows_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ADKBOX_ALLOWED_APPS", "")
    done = _run_cli("--check")
    assert done.returncode == ExitStatus.OK, done.stderr
    assert b"[App Not Allowed] architect: " in done.stdout
    assert b"[App Not Allowed] reviewer: " in done.stdout
    assert b"[App OK]" not in done.stdout


_DUPLICATE_PLUGIN_AGENT_SOURCE = """from google.adk.agents import Agent
from google.adk.apps import App
from google.adk.plugins.base_plugin import BasePlugin

root_agent = Agent(name="duplicate_agent", model="gemini-3.8-flash")
app = App(
    name="duplicate",
    root_agent=root_agent,
    plugins=[BasePlugin(name="TOP_SECRET_VALUE"), BasePlugin(name="TOP_SECRET_VALUE")],
)
"""


@pytest.mark.parametrize("key_name", ["GOOGLE_API_KEY", "AZURE_OPENAI_API_KEY"])
async def test_an_app_whose_runner_cannot_start_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key_name: str
) -> None:
    (tmp_path / "src").mkdir()
    _write_minimal_app(tmp_path / "adk_apps", "healthy", _HEALTHY_AGENT_SOURCE)
    _write_minimal_app(tmp_path / "adk_apps", "duplicate", _DUPLICATE_PLUGIN_AGENT_SOURCE)
    monkeypatch.setenv(key_name, "TOP_SECRET_VALUE")

    both = (AppName("healthy"), AppName("duplicate"))
    outcome = await run_script(
        "from adk import healthy\nprint('works')", apps=both, repo_root=tmp_path
    )
    assert (outcome.exit_code, outcome.stdout) == (ExitStatus.OK, "works\n"), outcome.stderr
    assert "[App Skipped] duplicate: ValueError" in outcome.stderr
    assert "TOP_SECRET_VALUE" not in outcome.stderr

    missing = await run_script("from adk import duplicate", apps=both, repo_root=tmp_path)
    assert missing.exit_code == ExitStatus.VALIDATION_ERROR
    assert "Available adk apps: healthy." in missing.stderr


_FAILING_CLEANUP_AGENT_SOURCE = """from google.adk.agents import Agent
from google.adk.apps import App
from google.adk.plugins.base_plugin import BasePlugin


class FailingPlugin(BasePlugin):
    async def close(self) -> None:
        raise RuntimeError("close failed")


root_agent = Agent(name="failing_agent", model="gemini-3.8-flash")
app = App(
    name="failing",
    root_agent=root_agent,
    plugins=[FailingPlugin(name="plugin_TOP_SECRET_VALUE")],
)
"""


@pytest.mark.parametrize(
    ("script", "exit_code", "stdout"),
    [
        ("print('paid reply')", ExitStatus.OK, "paid reply\n"),
        ("print('partial')\n1 / 0", ExitStatus.RUNTIME_ERROR, "partial\n"),
    ],
)
async def test_app_cleanup_error_keeps_the_script_result_and_prints_a_redacted_notice(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    script: str,
    exit_code: ExitStatus,
    stdout: str,
) -> None:
    (tmp_path / "src").mkdir()
    _write_minimal_app(tmp_path / "adk_apps", "failing", _FAILING_CLEANUP_AGENT_SOURCE)
    monkeypatch.setenv("GOOGLE_API_KEY", "TOP_SECRET_VALUE")

    outcome = await run_script(script, apps=(AppName("failing"),), repo_root=tmp_path)

    assert (outcome.exit_code, outcome.stdout) == (exit_code, stdout)
    assert "[App Cleanup Failed]" in outcome.stderr
    assert "plugin_[REDACTED]" in outcome.stderr
    assert "TOP_SECRET_VALUE" not in outcome.stderr


_AUDITOR_AGENT_SOURCE = """from google.adk.agents import Agent
from google.adk.apps import App
from .rules import RULE_TAG

def check_rule(name: str) -> str:
    return f"{RULE_TAG}:{name}"

root_agent = Agent(name="auditor_agent", model="gemini-3.8-flash", tools=[check_rule])
app = App(name="auditor", root_agent=root_agent)
"""


def test_an_app_can_import_its_own_files_and_a_folder_without_an_agent_is_no_app(
    tmp_path: Path,
) -> None:
    custom_apps = tmp_path / "custom_apps"
    helper_pkg = custom_apps / "shared_utils"
    helper_pkg.mkdir(parents=True)
    (helper_pkg / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")

    _write_minimal_app(custom_apps, "auditor", _AUDITOR_AGENT_SOURCE)
    (custom_apps / "auditor" / "rules.py").write_text('RULE_TAG = "HEXAGONAL"\n', encoding="utf-8")

    before_sys_path = list(sys.path)
    loaded = _load_apps(custom_apps)
    assert sys.path == before_sys_path
    assert list(loaded) == ["auditor"]
    assert isinstance(loaded["auditor"], App)


async def test_adk_runner_gateway_offline_lifecycle_sessions_and_model_error() -> None:
    async with _reviewer_with(DeterministicFakeLlm(model="fake-reviewer")) as gateway:
        reply_1 = await gateway.ask(AppName("reviewer"), "first prompt", session_id="s-multi")
        reply_2 = await gateway.ask(AppName("reviewer"), "second prompt", session_id="s-multi")
        assert "hidden reasoning" not in reply_1
        assert reply_1 == "turns=1 last=first prompt"
        assert reply_2 == "turns=2 last=second prompt"

    failing = build_architect_app(
        model=DeterministicFakeLlm(
            model="fake-architect", error_code="429", error_message="Quota failed"
        )
    )
    async with _gateway(failing) as gateway:
        with pytest.raises(RuntimeError, match=r"'architect' failed \[429\]: Quota failed"):
            await gateway.ask(AppName("architect"), "boom")

    slow_model = DeterministicFakeLlm(model="slow-reviewer", delay_secs=0.2)
    async with _reviewer_with(slow_model, call_timeout_secs=0.03) as slow_gateway:
        with pytest.raises(TimeoutError, match="timed out"):
            await slow_gateway.ask(AppName("reviewer"), "slow prompt")


def _fake_agent(name: str) -> Agent:
    return Agent(name=name, model=DeterministicFakeLlm(model="fake", reply_text=f"{name} says é"))


async def _ask_once(root: BaseNode) -> str:
    name = AppName("tried")
    async with _gateway(App(name="tried", root_agent=root)) as gateway:
        return await gateway.ask(name, "hello")


def _shout(node_input: str) -> str:
    return node_input.upper()


def _count(node_input: str) -> dict[str, object]:
    return {"text": node_input, "letters": len(node_input)}


async def test_the_answer_of_a_workflow_is_the_result_of_its_last_step() -> None:
    """The text of an earlier agent is not the answer."""
    workflows = {
        "HELLO": [(START, _shout)],
        '{"text":"hello","letters":5}': [(START, _count)],
        "SAFETY SAYS É": [(START, _fake_agent("safety"), _shout)],
        "style says é": [(START, _shout, _fake_agent("style"))],
    }
    for answer, edges in workflows.items():
        assert await _ask_once(Workflow(name="steps", edges=edges)) == answer

    both = (_fake_agent("safety"), _fake_agent("style"))
    answer = await _ask_once(Workflow(name="steps", edges=[(START, both, JoinNode(name="all"))]))
    assert json.loads(answer) == {"safety": "safety says é", "style": "style says é"}


async def test_a_slow_side_step_does_not_replace_the_result_of_a_workflow() -> None:
    async def report(node_input: str) -> str:
        await asyncio.sleep(0.05)
        return f"report about {node_input}"

    def save(node_input: str) -> None:
        del node_input

    for step, answer in ((_shout, "HELLO"), (_fake_agent("style"), "style says é")):
        edges = [(START, step), (START, report, save)]
        assert await _ask_once(Workflow(name="steps", edges=edges)) == answer


async def test_a_workflow_without_a_result_is_an_error() -> None:
    def nothing(node_input: str) -> None:
        del node_input

    with pytest.raises(RuntimeError, match="returned no text"):
        await _ask_once(Workflow(name="steps", edges=[(START, nothing)]))


# ADK still runs these two older classes, and existing apps use them.
def _team(name: str, *members: str) -> BaseAgent:
    agents: list[BaseAgent] = [_fake_agent(member) for member in members]
    with pytest.warns(DeprecationWarning, match="in favor of Workflow"):
        return ParallelAgent(name=name, sub_agents=agents)  # pyrefly: ignore[deprecated]


def _in_steps(*agents: BaseAgent) -> BaseAgent:
    with pytest.warns(DeprecationWarning, match="in favor of Workflow"):
        return SequentialAgent(name="steps", sub_agents=list(agents))  # pyrefly: ignore[deprecated]


async def test_parallel_agents_all_keep_their_answer() -> None:
    both = "safety:\nsafety says é\n\nstyle:\nstyle says é"
    assert await _ask_once(_team("team", "style", "safety")) == both
    for before in (_fake_agent("plan"), _team("first", "plan", "price")):
        assert await _ask_once(_in_steps(before, _team("team", "style", "safety"))) == both


async def test_an_agent_after_parallel_agents_gives_the_only_answer() -> None:
    root = _in_steps(_team("team", "style", "safety"), _fake_agent("judge"))
    assert await _ask_once(root) == "judge says é"


async def test_parallel_calls_in_one_session_run_one_after_another() -> None:
    model = DeterministicFakeLlm(model="one-session", delay_secs=0.05)
    async with _limited(_reviewer_with(model)) as gateway:
        await asyncio.gather(
            *(gateway.ask(AppName("reviewer"), prompt, "shared") for prompt in ("a", "b"))
        )
    # The second call sees the first prompt, the first reply and its own prompt.
    assert model.history_lengths == (1, 3)


async def test_open_calls_stop_when_the_script_ends() -> None:
    """Otherwise queued model calls still start, and cost money, while an app shuts down."""
    model = DeterministicFakeLlm(model="slow", delay_secs=0.2)
    app = App(
        name="reviewer",
        root_agent=build_reviewer_app(model=model).root_agent,
        plugins=[SlowClosePlugin(name="slow_close")],
    )
    apps = _gateway(app)
    async with _limited(apps, HostCallPolicy(max_concurrency=1)) as gateway:
        outcome = await run_script(
            "import asyncio\nfrom adk import reviewer\n"
            "await asyncio.gather(*[reviewer.ask('x') for _ in range(5)])",
            gateway=gateway,
            quota=SandboxQuota(max_wall_duration_secs=0.3),
        )
        calls_when_script_ended = len(model.history_lengths)
    assert "[Script Timeout]" in outcome.stderr
    assert len(model.history_lengths) == calls_when_script_ended
    assert apps.usage.calls == calls_when_script_ended


async def test_a_call_that_arrives_after_the_script_ended_starts_no_model_call() -> None:
    """Monty can deliver one more call after the gateway cancelled the open ones."""
    model = DeterministicFakeLlm(model="late")
    async with _limited(_reviewer_with(model)) as gateway:
        pass
    with pytest.raises(RuntimeError, match="after the script ended"):
        await gateway.ask(AppName("reviewer"), "late prompt")
    assert model.history_lengths == ()


async def test_time_spent_queued_does_not_use_up_the_call_timeout() -> None:
    model = DeterministicFakeLlm(model="queued-reviewer", delay_secs=0.4)
    apps = _reviewer_with(model, call_timeout_secs=1.0)
    async with _limited(apps, HostCallPolicy(max_concurrency=1)) as gateway:
        replies = await asyncio.gather(
            *(gateway.ask(AppName("reviewer"), f"prompt {i}") for i in range(3))
        )
    assert [reply.split("last=")[1] for reply in replies] == [f"prompt {i}" for i in range(3)]


@pytest.mark.parametrize(
    ("model", "message"),
    [
        (
            DeterministicFakeLlm(model="cut-off", finish_reason=types.FinishReason.MAX_TOKENS),
            "MAX_TOKENS",
        ),
        (
            DeterministicFakeLlm(model="thoughts", thought_only=True),
            "no text",
        ),
        (
            DeterministicFakeLlm(model="blank", reply_text="  \n "),
            "no text",
        ),
        (
            DeterministicFakeLlm(
                model="minute-quota",
                error_code="RESOURCE_EXHAUSTED",
                error_message="'quotaId': 'GenerateRequestsPerMinutePerProjectPerModel'",
            ),
            "Hint: Too many requests in a short time. Wait one minute",
        ),
        (
            DeterministicFakeLlm(
                model="spending-limit",
                error_code="RESOURCE_EXHAUSTED",
                error_message="Your project has exceeded its monthly spending cap.",
            ),
            "do not rerun before the limit",
        ),
    ],
)
async def test_an_unusable_reply_raises(model: DeterministicFakeLlm, message: str) -> None:
    async with _reviewer_with(model) as gateway:
        with pytest.raises(RuntimeError, match=message):
            await gateway.ask(AppName("reviewer"), "review")


async def test_a_reply_that_was_cut_off_is_part_of_the_error() -> None:
    """The call is paid, so the script must be able to use the text that arrived."""
    model = DeterministicFakeLlm(
        model="cut-off",
        finish_reason=types.FinishReason.MAX_TOKENS,
        reply_text="First finding. Second fin" + "x" * 100_000,
    )
    async with _reviewer_with(model) as gateway:
        with pytest.raises(RuntimeError, match="First finding") as raised:
            await gateway.ask(AppName("reviewer"), "review")
    assert "hidden reasoning" not in str(raised.value)
    assert len(str(raised.value)) < 10_000


async def test_the_gateway_refuses_more_model_calls_than_the_policy_allows() -> None:
    model = DeterministicFakeLlm(model="counted")
    async with _limited(_reviewer_with(model), HostCallPolicy(max_calls=2)) as gateway:
        for _ in range(2):
            await gateway.ask(AppName("reviewer"), "x")
        with pytest.raises(RuntimeError, match="at most 2 model calls"):
            await gateway.ask(AppName("reviewer"), "x")
    assert len(model.history_lengths) == 2


async def test_a_daily_quota_error_stops_the_calls_that_still_wait() -> None:
    """Each call retries for about half a minute, and no retry can help before the next day."""
    model = DeterministicFakeLlm(
        model="daily-quota",
        delay_secs=0.05,
        error_code="RESOURCE_EXHAUSTED",
        error_message="'quotaId': 'GenerateRequestsPerDayPerProjectPerModel'",
    )
    apps = _reviewer_with(model)
    async with _limited(apps, HostCallPolicy(max_concurrency=1)) as gateway:
        errors = await asyncio.gather(
            *(gateway.ask(AppName("reviewer"), "x") for _ in range(3)), return_exceptions=True
        )
    assert all("Hint: The daily quota" in str(error) for error in errors)
    assert len(model.history_lengths) == 1
    assert apps.usage.calls == 1


async def test_the_gateway_adds_up_the_tokens_of_each_app() -> None:
    usage = types.GenerateContentResponseUsageMetadata(
        prompt_token_count=100, candidates_token_count=20, thoughts_token_count=5
    )
    model = DeterministicFakeLlm(model="metered", usage=usage)
    async with _reviewer_with(model) as gateway:
        await gateway.ask(AppName("reviewer"), "a")
        model.finish_reason = types.FinishReason.MAX_TOKENS
        with pytest.raises(RuntimeError, match="MAX_TOKENS"):
            await gateway.ask(AppName("reviewer"), "a cut-off reply costs money too")
    # Google bills thinking tokens as output.
    assert gateway.usage == ModelUsage(calls=2, input_tokens=200, output_tokens=50)


async def test_reply_with_normal_stop_reason_is_returned() -> None:
    model = DeterministicFakeLlm(model="complete", finish_reason=types.FinishReason.STOP)
    async with _reviewer_with(model) as gateway:
        assert await gateway.ask(AppName("reviewer"), "review") == "turns=1 last=review"


@pytest.mark.parametrize(
    "secret_path",
    [
        "node_modules/pkg/.env",
        ".venv/.env",
        ".git/.env.local",
        ".ENV",
        ".Env.Local",
        ".envrc",
        "deploy/prod.env",
        "id_rsa",
        "ssh/id_ed25519",
        "certs/server.pem",
        "certs/server.KEY",
        "store.p12",
        "store.pfx",
        ".netrc",
        ".npmrc",
        ".pypirc",
        ".git-credentials",
        "credentials.json",
        "service-account.json",
        "service_account.json",
        "terraform.tfstate",
        "terraform.tfstate.backup",
        "prod.tfvars",
        "id_ed25519_sk",
        "application_default_credentials.json",
        "release.jks",
        "release.keystore",
        "_netrc",
    ],
)
def test_mount_guard_finds_secret_files_in_any_folder_and_letter_case(
    tmp_path: Path, secret_path: str
) -> None:
    secret_file = tmp_path / secret_path
    secret_file.parent.mkdir(parents=True, exist_ok=True)
    secret_file.write_text("KEY=abc123\n", encoding="utf-8")

    with pytest.raises(MountConfigurationError, match="secret file"):
        validate_disjoint_mounts((ReadOnlyMount(host_dir=tmp_path, virtual_path="/code"),))


@pytest.mark.parametrize(
    "name",
    [
        ".env.example",
        "environment.py",
        "credentials.py",
        "id_rsa.pub",
        "keys.py",
        "env.ts",
        "cacert.pem",
    ],
)
def test_mount_guard_accepts_templates_public_certificates_and_source_files(
    tmp_path: Path, name: str
) -> None:
    (tmp_path / name).write_text("x = 1\n", encoding="utf-8")
    validate_disjoint_mounts((ReadOnlyMount(host_dir=tmp_path, virtual_path="/code"),))


_DOCUMENTED_STDLIB = (
    "`asyncio` (`gather`, `sleep`), `pathlib`, `json`, `re`, `csv`, `collections`, "
    "`dataclasses`, `itertools`, `functools`, `math`"
)


@pytest.mark.parametrize(
    "doc", ["AGENTS.md", "README.md", ".github/skills/adkbox-sandbox-orchestration/SKILL.md"]
)
def test_docs_list_the_supported_sandbox_modules(doc: str) -> None:
    assert _DOCUMENTED_STDLIB in (REPO_ROOT / doc).read_text(encoding="utf-8")


async def test_documented_sandbox_modules_pass_the_type_check_and_run() -> None:
    names = _DOCUMENTED_STDLIB.replace("(`gather`, `sleep`)", "").replace("`", "")
    imports = "\n".join(f"import {name.strip()}" for name in names.split(","))
    outcome = await run_script(
        f"{imports}\nawait asyncio.gather(asyncio.sleep(0), asyncio.sleep(0))\nprint('ok')",
        gateway=FakeAgentGateway(),
    )
    assert (outcome.exit_code, outcome.stdout) == (ExitStatus.OK, "ok\n"), outcome.stderr


@pytest.mark.parametrize("mounted", ["repo", "."])
async def test_mounting_the_repo_root_or_its_parent_is_refused(
    tmp_path: Path, mounted: str
) -> None:
    """No `.env` file here: the secret-file check would refuse the mount first."""
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    outcome = await run_script(
        "print('nope')",
        repo_root=repo_root,
        mounts=(ReadOnlyMount(host_dir=tmp_path / mounted, virtual_path="/root"),),
        gateway=FakeAgentGateway(),
    )
    assert outcome.exit_code == ExitStatus.VALIDATION_ERROR
    assert "[Mount Error] Refusing to mount forbidden root" in outcome.stderr


# Guards RULE-003 in docs/project-records/HARD_RULES.md.
async def test_nested_secret_env_file_blocks_mount_but_env_templates_do_not(
    tmp_path: Path,
) -> None:
    code_dir = tmp_path / "code"
    config_dir = code_dir / "pkg" / "config"
    config_dir.mkdir(parents=True)
    (config_dir / ".env.example").write_text("API_KEY=placeholder\n", encoding="utf-8")
    mounts = (ReadOnlyMount(host_dir=code_dir, virtual_path="/code"),)

    template_only = await run_script(
        "print('ok')", repo_root=tmp_path, mounts=mounts, gateway=FakeAgentGateway()
    )
    assert template_only.exit_code == ExitStatus.OK

    (config_dir / ".env.local").write_text("API_KEY=REAL_SECRET\n", encoding="utf-8")
    with_secret = await run_script(
        "print('ok')", repo_root=tmp_path, mounts=mounts, gateway=FakeAgentGateway()
    )
    assert with_secret.exit_code == ExitStatus.VALIDATION_ERROR
    assert "[Mount Error]" in with_secret.stderr
    assert ".env.local" in with_secret.stderr


async def test_extra_mounts_setting_lets_a_script_read_other_projects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_root = tmp_path / "repo"
    (repo_root / "src").mkdir(parents=True)
    for name in ("shop", "api"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "app.py").write_text(f"{name} code", encoding="utf-8")
    write_user_setting(
        monkeypatch,
        repo_root,
        "ADKBOX_EXTRA_MOUNTS",
        f"/shop={tmp_path / 'shop'}; /api = {tmp_path / 'api'};",
    )

    outcome = await run_script(
        "from pathlib import Path\n"
        "for name in ('shop', 'api'):\n"
        "    print(Path(f'/{name}/app.py').read_text())\n",
        repo_root=repo_root,
    )
    assert outcome.exit_code == ExitStatus.OK, outcome.stderr
    assert outcome.stdout == "shop code\napi code\n"


# Guards RULE-003 in docs/project-records/HARD_RULES.md.
async def test_extra_mounts_setting_refuses_a_folder_with_a_secret_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_root = tmp_path / "repo"
    (repo_root / "src").mkdir(parents=True)
    (tmp_path / "shop").mkdir()
    (tmp_path / "shop" / ".env").write_text("API_KEY=REAL_SECRET\n", encoding="utf-8")
    write_user_setting(monkeypatch, repo_root, "ADKBOX_EXTRA_MOUNTS", f"/shop={tmp_path / 'shop'}")

    outcome = await run_script("print('nope')", repo_root=repo_root)
    assert outcome.exit_code == ExitStatus.VALIDATION_ERROR
    assert "[Mount Error] Refusing to mount" in outcome.stderr
    assert outcome.stdout == ""


async def test_quoted_extra_mounts_setting_keeps_a_path_with_a_comment_sign(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the quotes, `.env` ends the value before ` #`, and another folder is mounted."""
    repo_root = tmp_path / "repo"
    (repo_root / "src").mkdir(parents=True)
    for name in ("shop", "shop #2"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "app.py").write_text(f"code of {name}", encoding="utf-8")
    (repo_root / ".env").write_text(
        f"ADKBOX_EXTRA_MOUNTS='/shop={tmp_path / 'shop #2'}'\n", encoding="utf-8"
    )
    monkeypatch.delenv("ADKBOX_EXTRA_MOUNTS")

    outcome = await run_script(
        "from pathlib import Path\nprint(Path('/shop/app.py').read_text())", repo_root=repo_root
    )
    assert outcome.stdout == "code of shop #2\n", outcome.stderr


@pytest.mark.parametrize(
    "kind",
    [
        "missing",
        "file",
        pytest.param(
            "denied",
            marks=pytest.mark.skipif(sys.platform == "win32", reason="chmod denies no access here"),
        ),
    ],
)
async def test_a_folder_that_cannot_be_read_is_a_mount_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    repo_root = tmp_path / "repo"
    (repo_root / "src").mkdir(parents=True)
    folder = tmp_path / "shop"
    if kind == "file":
        folder.write_text("", encoding="utf-8")
    elif kind == "denied":
        folder.mkdir(mode=0)
    write_user_setting(monkeypatch, repo_root, "ADKBOX_EXTRA_MOUNTS", f"/shop={folder}")
    try:
        outcome = await run_script("print('nope')", repo_root=repo_root)
    finally:
        if kind == "denied":
            folder.chmod(0o700)
    assert outcome.exit_code == ExitStatus.VALIDATION_ERROR
    assert f"[Mount Error] Cannot read the directory {folder.resolve()}" in outcome.stderr


@pytest.mark.parametrize("value", ["/shop", "/shop=", "/shop=relative/folder", "shop={absolute}"])
async def test_malformed_extra_mounts_setting_shows_the_correct_form(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    (tmp_path / "src").mkdir()
    write_user_setting(
        monkeypatch, tmp_path, "ADKBOX_EXTRA_MOUNTS", value.format(absolute=tmp_path)
    )
    outcome = await run_script("print('nope')", repo_root=tmp_path)
    assert outcome.exit_code == ExitStatus.VALIDATION_ERROR
    assert "[Configuration Error] ADKBOX_EXTRA_MOUNTS" in outcome.stderr
    assert "/NAME=ABSOLUTE_FOLDER" in outcome.stderr


async def test_reading_outside_the_mounts_names_the_folders_a_script_can_read(
    tmp_path: Path,
) -> None:
    mounts = []
    for name in ("src", "shop"):
        (tmp_path / name).mkdir()
        mounts.append(ReadOnlyMount(host_dir=tmp_path / name, virtual_path=f"/{name}"))
    outcome = await run_script(
        "from pathlib import Path\nPath('/other/app.py').read_text()",
        repo_root=tmp_path,
        mounts=tuple(mounts),
        gateway=FakeAgentGateway(),
    )
    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert "Hint: A script can read only these folders: /src, /shop." in outcome.stderr


async def test_wall_clock_limit_stops_slow_script_and_keeps_earlier_output() -> None:
    started = asyncio.get_running_loop().time()
    outcome = await run_script(
        'from adk import reviewer\nprint("before-slow-call")\nawait reviewer.ask("slow")',
        gateway=SlowFakeAgentGateway(delay_secs=5.0),
        quota=SandboxQuota(max_wall_duration_secs=1.0),
    )
    elapsed = asyncio.get_running_loop().time() - started

    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert outcome.stdout == "before-slow-call\n"
    assert "[Script Timeout]" in outcome.stderr
    assert elapsed < 3.0


async def test_script_timeout_env_setting_applies(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "src").mkdir()
    slow_script = "import asyncio\nawait asyncio.sleep(5)"

    monkeypatch.setenv("ADK_SCRIPT_TIMEOUT_SECS", "0.3")
    limited = await run_script(slow_script, repo_root=tmp_path)
    assert limited.exit_code == ExitStatus.RUNTIME_ERROR
    assert "[Script Timeout]" in limited.stderr


async def test_pre_crash_stdout_preserved_when_sandbox_raises_runtime_error() -> None:
    outcome = await run_script(
        'print("step-1-ok")\n1 / 0',
        gateway=FakeAgentGateway(),
    )
    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert outcome.stdout == "step-1-ok\n"
    assert "[Sandbox Runtime Error]" in outcome.stderr


async def test_output_overflow_is_labeled_and_partial_output_cut_to_head_and_tail() -> None:
    outcome = await run_script('print("x" * 100000)', gateway=FakeAgentGateway())

    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert "[Output Limit Exceeded]" in outcome.stderr
    assert "Hint:" in outcome.stderr
    assert len(outcome.stdout) < 4096
    assert outcome.stdout.startswith("x" * 500)
    assert outcome.stdout.rstrip("\n").endswith("x" * 500)


async def test_large_return_value_keeps_its_head_and_tail() -> None:
    outcome = await run_script("'a' * 40_000 + 'z' * 40_000", gateway=FakeAgentGateway())

    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert "[Output Limit Exceeded]" in outcome.stderr
    assert len(outcome.stdout) < 4096
    assert outcome.stdout.startswith("a" * 500)
    assert outcome.stdout.rstrip("\n").endswith("z" * 500)


async def test_sandbox_that_cannot_start_is_reported_without_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MONTY_BIN", str(tmp_path / "missing"))
    outcome = await run_script("print('ok')", gateway=FakeAgentGateway())

    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert "[Sandbox Error]" in outcome.stderr
    assert "Hint:" in outcome.stderr


@pytest.mark.parametrize(
    "message",
    ["suspension limit", "feed time limit", "memory limit exceeded: 9 bytes > 65536 bytes"],
)
async def test_ask_error_that_mentions_a_sandbox_limit_gets_no_limit_hint(message: str) -> None:
    outcome = await run_script(
        "from adk import reviewer\nawait reviewer.ask('x')",
        gateway=FailingFakeAgentGateway(f"upstream said: {message}"),
    )
    assert "[Sandbox Runtime Error]" in outcome.stderr
    assert message in outcome.stderr
    assert "Hint:" not in outcome.stderr


class NumberedFakeAgentGateway(FakeAgentGateway):
    """`FakeAgentGateway` that returns `reply N` for call N, plus optional `padding`."""

    def __init__(self, padding: str = "") -> None:
        super().__init__()
        self._padding = padding

    async def ask(self, app_name: AppName, prompt: str, session_id: str | None = None) -> str:
        if prompt == "fail":
            raise RuntimeError("upstream failed")
        await super().ask(app_name, prompt, session_id)
        return f"reply {len(self.calls)}{self._padding}"


@pytest.mark.parametrize(
    "ending",
    [
        "[a, b][5]",
        "import asyncio\nawait asyncio.gather(reviewer.ask('fail'), asyncio.sleep(1))",
        "import asyncio\nawait asyncio.sleep(30)",
    ],
)
async def test_a_failed_script_shows_the_paid_replies_that_it_did_not_print(ending: str) -> None:
    outcome = await run_script(
        "from adk import architect, reviewer\n"
        "a = await reviewer.ask('x')\nb = await architect.ask('x')\n"
        f"print('done:', a)\n{ending}",
        gateway=NumberedFakeAgentGateway(),
        quota=SandboxQuota(max_wall_duration_secs=1.0),
    )
    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert outcome.stdout == "done: reply 1\n"
    assert "[Unprinted Replies]" in outcome.stderr
    assert "--- architect\nreply 2\n" in outcome.stderr
    assert "reply 1" not in outcome.stderr


async def test_unprinted_replies_are_shortened_to_a_total_limit() -> None:
    outcome = await run_script(
        "from adk import reviewer\nfor _ in range(10):\n    await reviewer.ask('x')\n1 / 0",
        gateway=NumberedFakeAgentGateway(padding="y" * 50_000),
    )
    assert "reply 1y" in outcome.stderr
    assert "reply 10y" in outcome.stderr
    assert len(outcome.stderr) < 20_000


async def test_output_overflow_keeps_a_reply_that_the_shortened_output_does_not_show() -> None:
    outcome = await run_script(
        "from adk import reviewer\nreply = await reviewer.ask('x')\n"
        "print('a' * 5000 + reply + 'b' * 5000 + 'c' * 100_000)",
        gateway=NumberedFakeAgentGateway(),
    )
    assert "[Output Limit Exceeded]" in outcome.stderr
    assert "--- reviewer\nreply 1\n" in outcome.stderr


async def test_a_script_without_a_failure_shows_no_unprinted_replies() -> None:
    outcome = await run_script(
        "from adk import reviewer\nawait reviewer.ask('x')\nprint('ok')",
        gateway=NumberedFakeAgentGateway(),
    )
    assert (outcome.stdout, outcome.stderr) == ("ok\n", "")


@pytest.mark.parametrize(
    ("code", "hint"),
    [
        ("Path('/src/ports.py').read_text(encoding='utf-8')", "without arguments"),
        ("Path('/src/ports.py').read_text('utf-8')", "without arguments"),
        ("sorted(Path('/src').glob('*.py'))", "key=str"),
        ("Path('/src/ports.py').relative_to('/src')", "removeprefix"),
    ],
)
async def test_a_path_function_that_the_sandbox_lacks_gets_a_hint(code: str, hint: str) -> None:
    """Coding agents write these often, and the type check accepts them."""
    outcome = await run_script(f"from pathlib import Path\n{code}", gateway=FakeAgentGateway())
    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert hint in outcome.stderr.partition("Hint:")[2]


async def test_heap_overflow_is_not_labeled_as_output_overflow() -> None:
    outcome = await run_script('s = "a" * 40_000_000\nprint(len(s))', gateway=FakeAgentGateway())

    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert "[Sandbox Runtime Error]" in outcome.stderr
    assert "[Output Limit Exceeded]" not in outcome.stderr
    assert "Hint:" in outcome.stderr


async def test_suspension_limit_error_includes_hint() -> None:
    outcome = await run_script(
        'from adk import reviewer\nfor i in range(11):\n    await reviewer.ask("x")',
        gateway=FakeAgentGateway(),
        quota=SandboxQuota(max_suspensions=10),
    )

    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert "suspension limit" in outcome.stderr
    assert "Hint:" in outcome.stderr


async def test_each_file_operation_costs_a_suspension_but_one_rglob_lists_a_whole_tree(
    tmp_path: Path,
) -> None:
    quota = SandboxQuota(max_suspensions=20)
    file_count = quota.max_suspensions + 1
    for i in range(file_count):
        (tmp_path / f"m{i}.py").write_text("", encoding="utf-8")
    script = (
        "from pathlib import Path\nroot = Path('/shop')\nassert root.is_dir()\n"
        "files = list(root.rglob('*.py'))\nprint(len(files))\n"
    )

    async def run(code: str) -> ExecutionOutcome:
        mounts = (ReadOnlyMount(host_dir=tmp_path, virtual_path="/shop"),)
        return await run_script(code, mounts=mounts, gateway=FakeAgentGateway(), quota=quota)

    listed = await run(script)
    assert listed.stdout == f"{file_count}\n", listed.stderr
    checked = await run(f"{script}for file in files:\n    file.is_file()\n")
    assert "suspension limit" in checked.stderr
    assert "one rglob() call lists a whole folder tree" in checked.stderr


async def test_a_script_can_read_a_project_with_hundreds_of_files(tmp_path: Path) -> None:
    for i in range(300):
        (tmp_path / f"m{i}.py").write_text("x = 1\n" * 100, encoding="utf-8")
    outcome = await run_script(
        "from pathlib import Path\nfrom adk import reviewer\n"
        "texts = [path.read_text() for path in Path('/shop').rglob('*.py')]\n"
        "await reviewer.ask(''.join(texts))\nprint(len(texts))",
        mounts=(ReadOnlyMount(host_dir=tmp_path, virtual_path="/shop"),),
        gateway=FakeAgentGateway(),
    )
    assert outcome.stdout == "300\n", outcome.stderr


async def test_documented_number_of_calls_is_the_real_limit_and_fits_in_the_suspensions() -> None:
    """Replies that arrive one by one cost the most, so each reply here takes a bit longer."""

    class StaggeredFakeAgentGateway(FakeAgentGateway):
        async def ask(self, app_name: AppName, prompt: str, session_id: str | None = None) -> str:
            await asyncio.sleep(int(prompt) * 0.005)
            return prompt

    agents_md = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    documented = re.search(r"at most (\d+) `ask\(\)` calls", agents_md)
    assert documented is not None
    assert int(documented.group(1)) == HostCallPolicy().max_calls
    outcome = await run_script(
        "import asyncio\nfrom adk import reviewer\n"
        f"calls = [reviewer.ask(str(i)) for i in range({documented.group(1)})]\n"
        "print(len(await asyncio.gather(*calls)))",
        gateway=StaggeredFakeAgentGateway(),
    )
    assert outcome.stdout == f"{documented.group(1)}\n", outcome.stderr


async def test_type_check_error_lists_available_apps() -> None:
    outcome = await run_script(
        'from adk import reviewr\nprint(await reviewr.ask("x"))',
        gateway=FakeAgentGateway(),
    )

    assert outcome.exit_code == ExitStatus.VALIDATION_ERROR
    assert "Available adk apps: architect, reviewer" in outcome.stderr


async def test_static_type_check_rejects_bad_arg_without_calling_gateway() -> None:
    fake_gateway = FakeAgentGateway()
    outcome = await run_script(
        "from adk import reviewer\nawait reviewer.ask(12345)",
        gateway=fake_gateway,
    )
    assert outcome.exit_code == ExitStatus.VALIDATION_ERROR
    assert not fake_gateway.calls
    assert "[TypeCheck Error]" in outcome.stderr


async def test_syntax_error_returns_validation_error() -> None:
    outcome = await run_script(
        "def broken(:\n    pass",
        gateway=FakeAgentGateway(),
    )
    assert outcome.exit_code == ExitStatus.VALIDATION_ERROR
    assert "[Syntax Error]" in outcome.stderr or (
        "[TypeCheck Error]" in outcome.stderr and "invalid-syntax" in outcome.stderr
    )


# Guards RULE-002 in docs/project-records/HARD_RULES.md.
async def test_mount_traversal_blocks_dotenv_escape(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("GOOGLE_API_KEY=TOP_SECRET_VALUE\n", encoding="utf-8")
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "service.py").write_text("x = 1\n", encoding="utf-8")

    outcome = await run_script(
        'from pathlib import Path\nPath("/src/../.env").read_text()',
        repo_root=tmp_path,
        gateway=FakeAgentGateway(),
    )
    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert "[Sandbox Runtime Error]" in outcome.stderr
    assert "TOP_SECRET_VALUE" not in outcome.stdout
    assert "TOP_SECRET_VALUE" not in outcome.stderr


# Guards RULE-002 in docs/project-records/HARD_RULES.md.
@pytest.mark.parametrize(
    "read_key", ['os.environ["GOOGLE_API_KEY"]', 'os.getenv("GOOGLE_API_KEY")']
)
async def test_script_cannot_read_the_api_key_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, read_key: str
) -> None:
    monkeypatch.setenv("GOOGLE_API_KEY", "TOP_SECRET_VALUE")

    outcome = await run_script(f"import os\nprint({read_key})", gateway=FakeAgentGateway())

    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert "not supported in this environment" in outcome.stderr
    assert "TOP_SECRET_VALUE" not in outcome.stdout + outcome.stderr


async def test_no_double_print_when_printing_and_returning() -> None:
    outcome = await run_script(
        'msg = "distilled"\nprint(msg)\nmsg',
        gateway=FakeAgentGateway(),
    )
    assert outcome.exit_code == ExitStatus.OK
    assert outcome.stdout == "distilled\n"


_PIPELINE_SCRIPT = """
import asyncio
from pathlib import Path
from adk import architect, reviewer

code_text = Path("/src/service.py").read_text()
bugs, design = await asyncio.gather(
    reviewer.ask(f"{code_text}\\n\\nList bugs in 1 line."),
    architect.ask(f"{code_text}\\n\\nName the weakest boundary in 1 line."),
)
plan = await architect.ask(f"{bugs}\\n\\nPropose a 1-sentence fix.")
print(f"{design.strip()} | {plan.strip()}")
"""


async def test_parallel_multi_app_and_chained_pipeline_offline() -> None:
    fake_gateway = FakeAgentGateway()
    outcome = await run_script(_PIPELINE_SCRIPT, repo_root=REPO_ROOT, gateway=fake_gateway)
    assert outcome.exit_code == ExitStatus.OK
    assert len(fake_gateway.calls) == 3
    assert outcome.stdout.strip() == (
        "The use case trusts its caller. | "
        "Enforce positive participant count via a domain Value Object."
    )


async def test_missing_api_key_error_points_to_env_setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uses the Gemini client's real error, so a new wording in an update fails here."""
    (tmp_path / "src").mkdir()
    _write_minimal_app(tmp_path / "adk_apps", "healthy", _HEALTHY_AGENT_SOURCE)
    for name in ("GOOGLE_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    outcome = await run_script(
        'from adk import healthy\nprint(await healthy.ask("hi"))',
        apps=(AppName("healthy"),),
        repo_root=tmp_path,
    )

    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert "No API key was provided" in outcome.stderr
    assert "Hint:" in outcome.stderr
    assert ".env.example" in outcome.stderr


_FAKE_LLM_AGENT_SOURCE = """from google.adk.agents import Agent
from google.adk.apps import App
from google.adk.models import BaseLlm, LlmCapabilities, LlmResponse
from google.genai import types


class FakeLlm(BaseLlm):
    @property
    def capabilities(self):
        return LlmCapabilities(output_schema_and_tools=False)

    async def generate_content_async(self, llm_request, stream=False):
        yield LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text="hello")]),
            usage_metadata=types.GenerateContentResponseUsageMetadata(
                prompt_token_count=12000, candidates_token_count=300, thoughts_token_count=40
            ),
        )


root_agent = Agent(name="fake_agent", model=FakeLlm(model="fake"))
app = App(name="fake", root_agent=root_agent)
"""


async def test_each_run_reports_its_model_calls_and_tokens(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    _write_minimal_app(tmp_path / "adk_apps", "fake", _FAKE_LLM_AGENT_SOURCE)
    outcome = await run_script(
        "from adk import fake\nprint(await fake.ask('hi'))",
        apps=(AppName("fake"),),
        repo_root=tmp_path,
    )
    assert (outcome.exit_code, outcome.stdout) == (ExitStatus.OK, "hello\n"), outcome.stderr
    assert outcome.stderr == "[Usage] fake: calls=1 input_tokens=12000 output_tokens=340\n"


async def test_a_run_without_a_model_call_reports_no_usage(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    _write_minimal_app(tmp_path / "adk_apps", "healthy", _HEALTHY_AGENT_SOURCE)
    outcome = await run_script("print('ok')", apps=(AppName("healthy"),), repo_root=tmp_path)
    assert (outcome.stdout, outcome.stderr) == ("ok\n", "")


_SDK_LOGGER_NAMES = ("google_adk", "google_genai")


@pytest.fixture
def restore_sdk_loggers() -> Iterator[None]:
    loggers = [logging.getLogger(name) for name in _SDK_LOGGER_NAMES]
    saved = [(logger, logger.level, list(logger.handlers), logger.propagate) for logger in loggers]
    yield
    for logger, level, handlers, propagate in saved:
        logger.setLevel(level)
        logger.handlers[:] = handlers
        logger.propagate = propagate


@pytest.mark.usefixtures("restore_sdk_loggers")
def test_quiet_sdk_logging_keeps_adk_and_genai_records_off_stderr(
    caplog: pytest.LogCaptureFixture,
) -> None:
    configure_sdk_logging(debug=False)
    logging.getLogger("google_adk.workflow._node_runner").error("adk traceback noise")
    logging.getLogger("google_genai._api_client").warning("genai noise")

    assert not caplog.records


@pytest.mark.usefixtures("restore_sdk_loggers")
def test_debug_sdk_logging_shows_adk_records_and_retried_errors(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The GenAI client logs each error that it retries as INFO. A timeout hides this error."""
    configure_sdk_logging(debug=True)
    logging.getLogger("google_adk.workflow._node_runner").error("adk traceback detail")
    logging.getLogger("google_genai._api_client").info("Retrying after 503 UNAVAILABLE")

    assert [record.getMessage() for record in caplog.records] == [
        "adk traceback detail",
        "Retrying after 503 UNAVAILABLE",
    ]


class _InteractiveTerminal(io.StringIO):
    def isatty(self) -> bool:
        return True

    def read(self, size: int | None = -1, /) -> str:
        raise AssertionError("an interactive terminal must not be read")


def test_read_script_reads_a_pipe_and_shows_usage_on_an_interactive_terminal() -> None:
    assert read_script([], io.StringIO("print(1)\n")) == ScriptInput("print(1)\n")
    with pytest.raises(ScriptInputError, match="No script on stdin"):
        read_script([], _InteractiveTerminal())


def test_read_script_reads_a_utf8_file_with_or_without_a_byte_order_mark(tmp_path: Path) -> None:
    script = tmp_path / "script.py"
    for encoding in ("utf-8", "utf-8-sig"):
        script.write_text("print('café → €')\n", encoding=encoding)
        assert read_script([str(script)], _InteractiveTerminal()).code == "print('café → €')\n"


def test_read_script_passes_arguments_and_reads_the_pipe_only_for_a_dash(tmp_path: Path) -> None:
    """Without the dash, a terminal that never closes its pipe would block the runner forever."""
    script = tmp_path / "script.py"
    script.write_text("print(1)\n", encoding="utf-8")

    plain = read_script([str(script), "/shop/a.py"], _InteractiveTerminal())
    assert plain == ScriptInput("print(1)\n", args=("/shop/a.py",))

    piped = read_script([str(script), "/shop/a.py", "-"], io.StringIO("diff --git\n"))
    assert piped == ScriptInput("print(1)\n", args=("/shop/a.py", "-"), piped_text="diff --git\n")
    with pytest.raises(ScriptInputError, match="No text on stdin"):
        read_script([str(script), "-"], _InteractiveTerminal())


def test_read_script_rejects_missing_files_and_other_file_types(
    tmp_path: Path,
) -> None:
    with pytest.raises(ScriptInputError, match="Cannot read"):
        read_script([str(tmp_path / "missing.py")], io.StringIO())

    # A syntax error quotes the script, so a secret file passed as a script would leak.
    env_file = tmp_path / ".env"
    env_file.write_text("GOOGLE_API_KEY=TOP_SECRET_VALUE\n", encoding="utf-8")
    with pytest.raises(ScriptInputError) as rejected:
        read_script([str(env_file)], io.StringIO())
    assert "TOP_SECRET_VALUE" not in str(rejected.value)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("ADK_MAX_CONCURRENCY", "0"),
        ("ADK_MAX_CONCURRENCY", "2.5"),
        ("ADK_CALL_TIMEOUT_SECS", ""),
        ("ADK_CALL_TIMEOUT_SECS", "-1"),
        ("ADK_SCRIPT_TIMEOUT_SECS", "nan"),
        ("ADK_SCRIPT_TIMEOUT_SECS", "soon"),
    ],
)
async def test_a_wrong_setting_is_named_in_the_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, value: str
) -> None:
    (tmp_path / "src").mkdir()
    monkeypatch.setenv(name, value)
    outcome = await run_script("print('ok')", repo_root=tmp_path)
    assert outcome.exit_code == ExitStatus.VALIDATION_ERROR
    assert f"[Configuration Error] {name} must be a positive" in outcome.stderr


def _run_python(
    *args: str, stdin: bytes = b"", timeout_secs: float = 60
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, *args],
        input=stdin,
        capture_output=True,
        cwd=REPO_ROOT,
        # Windows passes a variable with an empty value on only when it is named here.
        env=dict(os.environ),
        timeout=timeout_secs,
        check=False,
    )


def _run_cli(
    *args: str, stdin: bytes = b"", timeout_secs: float = 60
) -> subprocess.CompletedProcess[bytes]:
    return _run_python(
        "-m", "agent_bridge.run_adk_sandbox", *args, stdin=stdin, timeout_secs=timeout_secs
    )


def test_cli_gives_a_script_its_arguments_and_the_piped_text(tmp_path: Path) -> None:
    """A changed file can have another encoding: one odd character must not stop a review."""
    script = tmp_path / "script.py"
    script.write_text(
        "from adkbox import args, piped_text\nprint(args, repr(piped_text))", encoding="utf-8"
    )
    done = _run_cli(str(script), "/shop", "-", stdin="café €\n".encode() + b"caf\xe9\n")
    assert done.returncode == ExitStatus.OK, done.stderr
    assert done.stdout.decode("utf-8").strip() == "('/shop', '-') 'café €\\ncaf\ufffd\\n'"


@pytest.mark.parametrize("encoding", ["utf-16", "cp1252"])
def test_cli_rejects_a_script_that_is_not_utf8_without_a_traceback(encoding: str) -> None:
    done = _run_cli(stdin="print('café')\n".encode(encoding))
    stderr = done.stderr.decode("utf-8")
    assert done.returncode == ExitStatus.VALIDATION_ERROR
    assert "[Syntax Error]" in stderr
    assert "UTF-8" in stderr
    assert "Traceback" not in stderr


def test_cli_names_a_bad_script_path_that_has_undecodable_characters() -> None:
    done = _run_cli("bad\udcff.txt")
    assert done.returncode == ExitStatus.VALIDATION_ERROR
    assert "must end in .py" in done.stderr.decode("utf-8")


def test_cli_leaves_the_certificate_choice_to_the_gemini_client() -> None:
    """A patched `ssl` module would ignore the `SSL_CERT_FILE` setting."""
    probe = (
        "import ssl\n"
        "from agent_bridge.run_adk_sandbox import main\n"
        "try:\n    main()\nfinally:\n    print(ssl.SSLContext.__module__)\n"
    )
    done = _run_python("-c", probe, stdin=b"print('ok')")
    lines = done.stdout.decode("utf-8").split()
    assert lines[0] == "ok", done.stderr
    assert lines[1] == "ssl"


async def test_dotenv_that_is_not_utf8_is_a_configuration_error(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / ".env").write_text("GOOGLE_API_KEY=TOP_SECRET_VALUE\n", encoding="utf-16")
    outcome = await run_script("print('ok')", repo_root=tmp_path)
    assert outcome.exit_code == ExitStatus.VALIDATION_ERROR
    assert "[Configuration Error]" in outcome.stderr
    assert "UTF-8" in outcome.stderr
    assert "TOP_SECRET_VALUE" not in outcome.stderr


_GITHUB_DIR = REPO_ROOT / ".github"
_COPILOT_TOOL_ALIASES = {"execute", "read", "edit", "search", "agent", "web", "todo"}
_SKILL_KEYS = {
    "name",
    "description",
    "argument-hint",
    "user-invocable",
    "disable-model-invocation",
}


def _front_matter(path: Path) -> dict[str, object]:
    _, block, _ = path.read_text(encoding="utf-8").split("---\n", 2)
    data = yaml.safe_load(block)
    assert isinstance(data, dict), path
    return data


def test_copilot_skills_and_agents_use_only_fields_copilot_sessions_support() -> None:
    skills = sorted(_GITHUB_DIR.glob("skills/*/SKILL.md"))
    agents = sorted(_GITHUB_DIR.glob("agents/*.agent.md"))
    assert skills
    assert agents
    for path in skills:
        meta = _front_matter(path)
        assert meta["name"] == path.parent.name
        assert meta["description"]
        assert set(meta) <= _SKILL_KEYS, path
    for path in agents:
        meta = _front_matter(path)
        assert set(meta) <= {"name", "description", "tools"}, path
        tools = meta["tools"]
        assert isinstance(tools, list)
        assert set(tools) <= _COPILOT_TOOL_ALIASES, path
    assert not (_GITHUB_DIR / "prompts").exists(), "Copilot sessions do not run prompt files"


def test_copilot_path_instructions_match_existing_files() -> None:
    paths = sorted(_GITHUB_DIR.glob("instructions/*.instructions.md"))
    assert paths
    for path in paths:
        for pattern in str(_front_matter(path)["applyTo"]).split(","):
            assert any(REPO_ROOT.glob(pattern)), f"{path.name}: nothing matches {pattern}"


def test_documented_powershell_pipes_keep_non_ascii_text() -> None:
    """Windows PowerShell 5.1 pipes ASCII by default and turns every other character into `?`."""
    docs = [
        *REPO_ROOT.glob("*.md"),
        *_GITHUB_DIR.rglob("*.md"),
        *(REPO_ROOT / "docs").rglob("*.md"),
        BRIDGE_DIR / "run_adk_sandbox.py",
    ]
    pipes = 0
    for doc in docs:
        for body in re.findall(
            r"(?:^|\n)([^\n]*\n[ ]*)@'\n.*?\n[ ]*'@ \|", doc.read_text("utf-8"), re.S
        ):
            pipes += 1
            assert "$OutputEncoding = [Text.Encoding]::UTF8" in body, doc
    assert pipes


def test_documented_auto_approve_rules_match_only_a_script_file_with_plain_arguments() -> None:
    """Every other form can run another command, or send a file that the user did not see."""
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    rules = re.findall(r'^\s*("/.*run_adk_sandbox.*/"): true', readme, re.M)
    patterns = [json.loads(rule)[1:-1] for rule in rules]
    runners = [
        ".venv/bin/python -m agent_bridge.run_adk_sandbox",
        r".venv\Scripts\python.exe -m agent_bridge.run_adk_sandbox",
    ]
    approved = (
        "RUNNER --apps reviewer recipes/review.py /src/service.py",
        "RUNNER --apps reviewer tmp/script.py",
    )
    refused = (
        "RUNNER",
        "RUNNER recipes/review.py /src/service.py",
        "RUNNER --apps stock recipes/review.py",
        "RUNNER --apps reviewer,stock recipes/review.py",
        "RUNNER --apps reviewer - < credentials",
        "RUNNER --apps reviewer < credentials",
        "RUNNER --apps reviewer recipes/review.py -",
        "RUNNER --apps reviewer recipes/review.py - < credentials",
        'RUNNER --apps reviewer recipes/review.py "$(cat credentials)"',
        "RUNNER --apps reviewer recipes/review.py `cat credentials`",
        "RUNNER --apps reviewer recipes/review.py /src; rm -r work",
        "rm -r work # RUNNER --apps reviewer recipes/review.py",
    )
    for pattern, runner in zip(patterns, runners, strict=True):
        for command in approved:
            assert re.search(pattern, command.replace("RUNNER", runner)), command
        for command in refused:
            assert not re.search(pattern, command.replace("RUNNER", runner)), command


def _require_live_api_key() -> None:
    # Importing the apps already loaded the root `.env`.
    key = os.getenv("GOOGLE_API_KEY", "").strip()
    if not key or key == "your_scoped_key_here":
        pytest.skip("Set a real GOOGLE_API_KEY in .env or environment to run live Gemini tests.")


def _run_live_script(script: str) -> str:
    """Run a script through the real command, in its own process, and return its output.

    ADK keeps the Gemini connection open until the process ends. Inside the pytest process,
    `-W error` turns that open connection into a failure.
    """
    done = _run_cli("--apps", "architect,reviewer", stdin=script.encode("utf-8"), timeout_secs=300)
    assert done.returncode == ExitStatus.OK, done.stderr.decode("utf-8")
    return done.stdout.decode("utf-8")


@pytest.mark.live
def test_live_single_app_review_of_mounted_src() -> None:
    _require_live_api_key()
    script = """
from pathlib import Path
from adk import reviewer

code_text = Path("/src/service.py").read_text()
reply = await reviewer.ask(f"Identify the main edge case in this use case:\\n{code_text}")
print(reply)
"""
    assert _run_live_script(script).strip()


@pytest.mark.live
def test_live_multi_app_parallel_and_chained_pipeline() -> None:
    _require_live_api_key()
    assert "|" in _run_live_script(_PIPELINE_SCRIPT)
