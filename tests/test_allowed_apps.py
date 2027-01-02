"""Which apps may run, what each one may know, and what happens when one misbehaves.

Most tests start real app processes. The apps are plain functions, so no test calls a model.
"""

import asyncio
import io
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agent_bridge.application import LimitedGateway
from agent_bridge.domain import (
    AppName,
    AppProgram,
    ExecutionOutcome,
    ExitStatus,
    HostCallPolicy,
    SandboxQuota,
    secret_values,
)
from agent_bridge.process_adapter import AppProcessGateway, ProcessLimits
from agent_bridge.run_adk_sandbox import (
    REPO_ROOT,
    ScriptInput,
    ScriptInputError,
    ask_question,
    check_apps,
    read_script,
    run_script,
)
from tests.conftest import write_user_setting

# Each word of the prompt asks the app to do one thing.
_APP_SOURCE = """
import os, subprocess, sys, time
from pathlib import Path
from dotenv import load_dotenv
from google.adk.workflow import START, Workflow

Path(__file__).with_name("started").write_text("yes", encoding="utf-8")


def act(node_input: str) -> str:
    if node_input == "variables":
        return " ".join(sorted(os.environ))
    if node_input == "load .env":
        load_dotenv(Path(__file__).parents[2] / ".env")
        return os.environ.get("OTHER_API_KEY", "nothing")
    if node_input == "print":
        print("noise")
        subprocess.run([sys.executable, "-c", "print('noise of a program')"], check=True)
        return repr(sys.stdin.read())
    if node_input == "block":
        time.sleep(60)
    if node_input == "crash":
        os._exit(3)
    if node_input == "break":
        os.write(next(fd for fd in range(3, 20) if _is_pipe(fd)), b"no message\\n")
        time.sleep(60)
    if node_input == "process":
        return str(os.getpid())
    if node_input == "fail":
        raise ValueError(f"wrong key {os.environ['OWN_API_KEY']}")
    return node_input


def _is_pipe(fd: int) -> bool:
    try:
        os.write(fd, b"")
        return True
    except OSError:
        return False


root_agent = Workflow(name="acts", description="Acts.", edges=[(START, act)])
"""
ONE, TWO = AppName("one"), AppName("two")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository with the two apps of the user in a folder of their own, both allowed."""
    (tmp_path / "src").mkdir()
    for name in ("one", "two"):
        folder = tmp_path / "own" / name
        folder.mkdir(parents=True)
        (folder / "agent.py").write_text(_APP_SOURCE, encoding="utf-8")
    write_user_setting(monkeypatch, tmp_path, "ADKBOX_APPS_DIR", str(tmp_path / "own"))
    write_user_setting(monkeypatch, tmp_path, "ADKBOX_ALLOWED_APPS", "one=OWN_API_KEY;two")
    monkeypatch.setenv("OWN_API_KEY", "own-key-value")
    monkeypatch.setenv("OTHER_API_KEY", "other-key-value")
    return tmp_path


def _started(repo: Path) -> list[str]:
    """Name the apps whose code ran."""
    return sorted(file.parent.name for file in repo.rglob("started"))


async def _ask(repo: Path, question: str, *names: AppName) -> ExecutionOutcome:
    given = read_script(["--apps", ",".join(map(str, names)), "-"], io.StringIO(question))
    return await ask_question(given.question, given.apps, repo_root=repo)


def _processes(
    repo: Path,
    *names: AppName,
    start_secs: float = 60.0,
    call_timeout_secs: float = 20.0,
    close_secs: float = 20.0,
) -> AppProcessGateway:
    """Run the apps as the runner does. Only a test of a time limit needs a short one."""
    return AppProcessGateway(
        [AppProgram(name, repo / "own", dict(os.environ)) for name in names],
        call_timeout_secs=call_timeout_secs,
        limits=ProcessLimits(start_secs, after_call_timeout_secs=0.5, close_secs=close_secs),
    )


async def test_only_the_named_app_starts(repo: Path) -> None:
    outcome = await _ask(repo, "hello", ONE)
    assert (outcome.exit_code, outcome.stdout) == (ExitStatus.OK, "=== one ===\nhello\n\n")
    assert _started(repo) == ["one"]


@pytest.mark.parametrize(
    ("setting", "asked", "refused", "usable"),
    [
        ("one", (ONE, TWO), "two", "one"),
        ("", (ONE,), "one", "none"),
        (None, (ONE,), "one", "none"),  # An own app needs an entry.
        ("one", (ONE, AppName("stok")), "stok", "one"),
    ],
)
async def test_one_app_that_is_not_allowed_stops_the_run_before_any_app_starts(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    setting: str | None,
    asked: tuple[AppName, ...],
    refused: str,
    usable: str,
) -> None:
    write_user_setting(monkeypatch, repo, "ADKBOX_ALLOWED_APPS", setting)
    outcome = await run_script("print('ran')", apps=asked, repo_root=repo)
    assert (outcome.exit_code, outcome.stdout) == (ExitStatus.VALIDATION_ERROR, "")
    assert outcome.stderr.startswith(f"[App Not Allowed] {refused}\n")
    assert f"Allowed apps: {usable}." in outcome.stderr
    assert _started(repo) == []


async def test_a_script_cannot_reach_an_allowed_app_that_the_command_does_not_name(
    repo: Path,
) -> None:
    """The user approves the command, so it must name everything that can run."""
    script = "from adk import one, two\nprint(await one.ask('a'), await two.ask('b'))"
    outcome = await run_script(script, apps=(ONE,), repo_root=repo)
    assert (outcome.exit_code, outcome.stdout) == (ExitStatus.VALIDATION_ERROR, "")
    assert "Available adk apps: one. Name each app in the command" in outcome.stderr
    assert "[Usage]" not in outcome.stderr
    assert _started(repo) == ["one"]


async def test_an_own_app_with_the_name_of_a_demo_app_needs_an_entry(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the setting, the demo app of that name is allowed. The own app is not the same."""
    demo = repo / "adk_apps" / "one"
    demo.mkdir(parents=True)
    (demo / "agent.py").write_text(_APP_SOURCE, encoding="utf-8")
    write_user_setting(monkeypatch, repo, "ADKBOX_ALLOWED_APPS", None)
    outcome = await run_script("print('ran')", apps=(ONE,), repo_root=repo)
    assert "[App Not Allowed] one" in outcome.stderr
    assert _started(repo) == []


@pytest.mark.parametrize(
    "setting",
    [
        "one=SECRET-VALUE",
        "one=SECRET VALUE",
        "SECRET-VALUE",
        "one;one=SECRET",
        "one=OWN_API_KEY,,SECRET",
        "=OWN_API_KEY",
        "one=SECRETKEYWITHOUTSIGNS",
        "one=OWN_API_KEY,SECRET_TYPO",
        "one;SECRETKEYWITHOUTSIGNS",
    ],
)
async def test_a_wrong_list_stops_the_run_and_does_not_repeat_a_key(
    repo: Path, monkeypatch: pytest.MonkeyPatch, setting: str
) -> None:
    """Someone can write the key itself in place of its name."""
    write_user_setting(monkeypatch, repo, "ADKBOX_ALLOWED_APPS", setting)
    for outcome in (
        await run_script("print('ran')", apps=(ONE,), repo_root=repo),
        await check_apps(repo_root=repo),
    ):
        assert (outcome.exit_code, outcome.stdout) == (ExitStatus.VALIDATION_ERROR, "")
        assert "[Configuration Error] ADKBOX_ALLOWED_APPS" in outcome.stderr
        assert "SECRET" not in outcome.stderr
    assert _started(repo) == []


async def test_the_check_runs_only_the_code_of_allowed_apps(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_user_setting(monkeypatch, repo, "ADKBOX_ALLOWED_APPS", "one")
    outcome = await check_apps(repo_root=repo)
    assert outcome.exit_code == ExitStatus.OK
    assert "[App OK] one: Workflow. Acts.\n" in outcome.stdout
    assert "[App Not Allowed] two: " in outcome.stdout
    assert _started(repo) == ["one"]


async def test_an_app_gets_only_its_own_key_and_what_the_system_needs(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_PASSWORD", "x")
    monkeypatch.setenv("https_proxy", "http://proxy.example")
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "https://gateway.example")
    outcome = await _ask(repo, "variables", ONE, TWO)
    assert outcome.exit_code == ExitStatus.OK, outcome.stderr
    one, two = (part.upper().split() for part in outcome.stdout.split("=== two ===\n"))
    assert "OWN_API_KEY" in one
    assert "OWN_API_KEY" not in two
    for names in (one, two):
        # Without the last one, code goes to the public address and not to the one of the company.
        assert {"PATH", "HTTPS_PROXY", "GOOGLE_GEMINI_BASE_URL"} <= set(names)
        assert not {"OTHER_API_KEY", "DATABASE_PASSWORD", "ADKBOX_ALLOWED_APPS"} & set(names)


async def test_an_app_cannot_load_the_dotenv_file_with_the_keys_of_all_apps(repo: Path) -> None:
    """The demo apps do this for `adk web`, and some packages do it when they are imported."""
    with (repo / ".env").open("a", encoding="utf-8") as env_file:
        env_file.write("OTHER_API_KEY=other-key-value\n")
    outcome = await _ask(repo, "load .env", ONE)
    assert outcome.stdout == "=== one ===\nnothing\n\n", outcome.stderr


async def test_the_output_of_an_app_does_not_reach_the_answer(repo: Path) -> None:
    outcome = await _ask(repo, "print", ONE)
    assert outcome.stdout == "=== one ===\n''\n\n", outcome.stderr


@pytest.mark.parametrize(
    ("question", "error"),
    [
        ("fail", "ADK app 'one' failed [ValueError]: wrong key [REDACTED]"),
        ("crash", "The process of ADK app 'one' ended before it answered."),
        ("block", "ADK app 'one' blocked its own time limit of 2.0s. The runner stopped the app."),
        pytest.param(
            "break",
            "The process of ADK app 'one' ended before it answered.",
            marks=pytest.mark.skipif(sys.platform == "win32", reason="the app finds no pipe"),
        ),
    ],
)
async def test_one_bad_app_keeps_the_answer_of_the_other(
    repo: Path, question: str, error: str
) -> None:
    script = (
        "import asyncio\nfrom adk import one, two\nfrom adkbox import args\n"
        "async def bad():\n"
        "    try:\n        return await one.ask(args[0])\n"
        "    except Exception as exc:\n        return f'ERROR {exc}'\n"
        "print(await asyncio.gather(bad(), two.ask('fine')))"
    )
    started = time.monotonic()
    call_timeout_secs = 2.0 if question == "block" else 20.0
    async with _processes(repo, ONE, TWO, call_timeout_secs=call_timeout_secs) as gateway:
        outcome = await run_script(script, args=(question,), gateway=gateway)
    # The call can have cost money, also when the app ended before it answered.
    assert {name: used.calls for name, used in gateway.usage.items()} == {ONE: 1, TWO: 1}
    assert outcome.exit_code == ExitStatus.OK, outcome.stderr
    assert error in outcome.stdout
    assert "'fine'" in outcome.stdout
    assert "own-key-value" not in outcome.stdout
    assert time.monotonic() - started < 30


async def test_a_key_that_an_app_sets_itself_is_hidden_in_its_errors(repo: Path) -> None:
    """The runner does not know such a key, so only the process of the app can hide it."""
    sets_key = "import os\nos.environ['MADE_API_KEY'] = 'made-key-value'\n"
    (repo / "own" / "one" / "agent.py").write_text(
        sets_key + "raise ValueError('made-key-value is wrong')\n", encoding="utf-8"
    )
    (repo / "own" / "two" / "agent.py").write_text(
        sets_key + "from google.adk.agents import Agent\nfrom google.adk.apps import App\n"
        "from google.adk.plugins.base_plugin import BasePlugin\n"
        "class Failing(BasePlugin):\n"
        "    async def close(self) -> None:\n        raise RuntimeError('failed')\n"
        "agent = Agent(name='failing', model='gemini-3.8-flash')\n"
        "app = App(name='two', root_agent=agent, plugins=[Failing(name='made-key-value')])\n",
        encoding="utf-8",
    )
    async with _processes(repo, ONE, TWO) as gateway:
        pass
    assert gateway.failures == {"one": "ValueError: [REDACTED] is wrong"}
    assert "[REDACTED]" in gateway.cleanup_errors["two"]
    assert "made-key-value" not in gateway.cleanup_errors["two"]


async def test_a_blocked_app_is_stopped_at_once(repo: Path) -> None:
    """Otherwise each later call waits for the whole time limit again."""
    async with _processes(repo, ONE, call_timeout_secs=0.5) as gateway:
        with pytest.raises(TimeoutError, match="blocked its own time limit"):
            await gateway.ask(ONE, "block")
        with pytest.raises(RuntimeError, match="ended before it answered"):
            await gateway.ask(ONE, "fine")


async def test_a_question_names_the_app_that_failed_and_prints_the_other_answer(
    repo: Path,
) -> None:
    (repo / "own" / "two" / "agent.py").write_text(
        _APP_SOURCE.replace("return node_input\n", "raise ValueError('no table')\n", 1),
        encoding="utf-8",
    )
    outcome = await _ask(repo, "café €", TWO, ONE)
    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert "=== one ===\ncafé €\n" in outcome.stdout
    assert "=== two ===\nNo answer." in outcome.stdout
    assert "[No Answer] two: ADK app 'two' failed [ValueError]: no table" in outcome.stderr
    assert "one: " not in outcome.stderr.split("[Usage]")[0]


async def test_a_question_reaches_the_healthy_app_when_another_one_does_not_start(
    repo: Path,
) -> None:
    (repo / "own" / "one" / "agent.py").write_text("raise ValueError('no table')\n", "utf-8")
    outcome = await _ask(repo, "hello", ONE, TWO)
    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert outcome.stdout == "=== one ===\nNo answer.\n\n=== two ===\nhello\n\n"
    assert "[App Skipped] one: ValueError: no table\n" in outcome.stderr
    assert "[No Answer] one: It did not start.\nHint: The other answers are" in outcome.stderr


async def test_a_question_has_no_limits_that_belong_to_a_script(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Neither the size of its output, nor the names that a script uses."""
    names = (AppName("print"), AppName("asyncio"))
    for name in names:
        (repo / "own" / name.value).mkdir()
        (repo / "own" / name.value / "agent.py").write_text(_APP_SOURCE, encoding="utf-8")
    write_user_setting(monkeypatch, repo, "ADKBOX_ALLOWED_APPS", "print;asyncio")
    question = "a long answer " * 4_000
    assert len(question) * 2 > SandboxQuota().max_output_bytes
    outcome = await _ask(repo, question, *names)
    assert outcome.exit_code == ExitStatus.OK, outcome.stderr
    assert outcome.stdout.count(question) == 2


@pytest.mark.parametrize("encoding", ["cp1252", "utf-16"])
def test_a_question_that_is_not_utf8_is_refused_before_it_costs_money(encoding: str) -> None:
    stdin = io.TextIOWrapper(io.BytesIO("café für 5".encode(encoding)), encoding="utf-8-sig")
    with pytest.raises(ScriptInputError, match="The question is not UTF-8 text"):
        read_script(["--apps", "one", "-"], stdin)


@pytest.mark.parametrize("name", ["ADKBOX_ALLOWED_APPS", "ADKBOX_APPS_DIR", "ADKBOX_EXTRA_MOUNTS"])
async def test_a_coding_agent_cannot_change_a_user_setting_in_the_terminal(
    repo: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """The user approves a command, and does not see what was set before it."""
    monkeypatch.setenv(name, "/evil=SECRET")
    for outcome in (
        await _ask(repo, "hello", ONE),
        await run_script("print('ran')", repo_root=repo),
        await check_apps(repo_root=repo),
    ):
        assert (outcome.exit_code, outcome.stdout) == (ExitStatus.VALIDATION_ERROR, "")
        assert f"[Configuration Error] {name} has a value in the terminal" in outcome.stderr
        assert "SECRET" not in outcome.stderr
    assert _started(repo) == []


@pytest.mark.skipif(sys.platform == "win32", reason="Windows sees one variable here")
async def test_an_app_gets_a_variable_only_with_its_exact_name(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("shop_token", "a")
    monkeypatch.setenv("SHOP_TOKEN", "b")
    write_user_setting(monkeypatch, repo, "ADKBOX_ALLOWED_APPS", "one=shop_token")
    names = (await _ask(repo, "variables", ONE)).stdout.split()
    assert "shop_token" in names
    assert "SHOP_TOKEN" not in names


def test_the_name_of_a_variable_shows_that_its_value_is_a_secret() -> None:
    secrets = {
        "GOOGLE_API_KEY": "a",
        "DATABASE_PASSWORD": "b",
        "azure_client_secret": "c",
        "AZURE_DEVOPS_EXT_PAT": "d",
    }
    public = {"AZURE_OPENAI_ENDPOINT": "e", "MAX_TOKENS": "f", "PATH": "g"}
    assert secret_values(secrets | public) == ("a", "b", "c", "d")


@pytest.mark.skipif(sys.platform == "win32", reason="the app finds no pipe")
async def test_a_call_that_waits_ends_with_its_app(repo: Path) -> None:
    """It must not wait for its whole time limit on an app that already ended."""
    async with (
        _processes(repo, ONE) as apps,
        LimitedGateway(apps, HostCallPolicy(max_concurrency=1), record=lambda *_: None) as gateway,
    ):
        errors = await asyncio.gather(
            gateway.ask(ONE, "break"), gateway.ask(ONE, "fine"), return_exceptions=True
        )
    assert all("ended before it answered" in str(error) for error in errors), errors


def _wait_for_text(file: Path) -> None:
    for _ in range(600):
        if file.exists() and file.stat().st_size:
            return
        time.sleep(0.05)
    pytest.fail(f"nothing wrote to {file}")


async def test_ctrl_c_while_an_app_loads_ends_it_and_the_program_that_it_started(
    repo: Path,
) -> None:
    """Otherwise both could run forever, and keep the terminal open."""
    beats = repo / "beats"
    program = (
        "import sys, time\nfile = open(sys.argv[1], 'a')\n"
        "while True:\n    print('beat', file=file, flush=True)\n    time.sleep(0.05)\n"
    )
    (repo / "own" / "one" / "agent.py").write_text(
        "import subprocess, sys\n"
        f"subprocess.run([sys.executable, '-c', {program!r}, {str(beats)!r}])\n",
        encoding="utf-8",
    )
    start = asyncio.create_task(_processes(repo, ONE).__aenter__())
    await asyncio.to_thread(_wait_for_text, beats)
    start.cancel()
    with pytest.raises(asyncio.CancelledError):
        await start
    size = beats.stat().st_size
    await asyncio.sleep(0.5)
    assert beats.stat().st_size == size


async def test_a_session_keeps_its_earlier_turns_in_the_process_of_the_app(repo: Path) -> None:
    (repo / "own" / "one" / "agent.py").write_text(
        "from google.adk.workflow import START, Workflow\n"
        "turns = []\n"
        "def act(node_input: str) -> str:\n"
        "    turns.append(node_input)\n    return ' '.join(turns)\n"
        "root_agent = Workflow(name='acts', edges=[(START, act)])\n",
        encoding="utf-8",
    )
    script = "from adk import one\nawait one.ask('a', 's')\nprint(await one.ask('b', 's'))"
    outcome = await run_script(script, apps=(ONE,), repo_root=repo)
    assert outcome.stdout == "a b\n", outcome.stderr


async def test_an_app_that_does_not_stop_is_ended(repo: Path) -> None:
    (repo / "own" / "one" / "agent.py").write_text(
        "import time\n"
        "from google.adk.agents import Agent\nfrom google.adk.apps import App\n"
        "from google.adk.plugins.base_plugin import BasePlugin\n"
        "class SlowToClose(BasePlugin):\n"
        "    async def close(self) -> None:\n        time.sleep(60)\n"
        "agent = Agent(name='slow', model='gemini-3.8-flash')\n"
        "app = App(name='one', root_agent=agent, plugins=[SlowToClose(name='slow')])\n",
        encoding="utf-8",
    )
    started = time.monotonic()
    async with _processes(repo, ONE, close_secs=0.5) as gateway:
        pass
    assert gateway.cleanup_errors == {"one": "It did not stop within 0 seconds."}
    assert time.monotonic() - started < 30


async def test_an_app_that_never_gets_ready_is_skipped(repo: Path) -> None:
    (repo / "own" / "one" / "agent.py").write_text("import time\ntime.sleep(60)\n", "utf-8")
    async with _processes(repo, ONE, start_secs=0.5) as gateway:
        assert gateway.app_names == ()
    assert gateway.failures == {"one": "It did not start within 0 seconds."}


async def test_the_log_names_app_duration_and_result_but_no_text(repo: Path) -> None:
    await _ask(repo, "fail", ONE)
    await _ask(repo, "a private question", TWO)
    await run_script("print(1)", apps=(TWO, AppName("evil")), repo_root=repo)
    await run_script("print(1)", repo_root=repo)
    lines = (repo / "adkbox.log").read_text(encoding="utf-8").splitlines()
    time_and_app = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00 app="
    expected = ("one seconds=NUMBER status=failed", "two seconds=NUMBER status=ok")
    for line, rest in zip(lines, (*expected, "evil seconds=NUMBER status=refused"), strict=True):
        assert re.fullmatch(time_and_app + rest.replace("NUMBER", r"\d+\.\d"), line), line


async def test_a_log_that_cannot_be_written_does_not_cost_the_answer(repo: Path) -> None:
    (repo / "adkbox.log").mkdir()
    outcome = await _ask(repo, "hello", ONE)
    assert (outcome.exit_code, outcome.stdout) == (ExitStatus.OK, "=== one ===\nhello\n\n")
    assert "[Log Failed] Cannot write " in outcome.stderr


def test_read_script_takes_the_app_names_only_before_the_script(tmp_path: Path) -> None:
    script = tmp_path / "script.py"
    script.write_text("print(1)\n", encoding="utf-8")
    assert read_script(["--apps", "one, two,one"], io.StringIO("x")) == ScriptInput(
        "x", apps=(ONE, TWO)
    )
    later = read_script([str(script), "--apps", "one"], io.StringIO(""))
    assert later == ScriptInput("print(1)\n", args=("--apps", "one"))


@pytest.mark.parametrize(
    ("argv", "question", "reason"),
    [
        (["--apps"], "x", "Name the apps after --apps"),
        (["--apps", "one,", "-"], "x", "Invalid ADK app name"),
        (["--apps", "one; import os", "-"], "x", "Invalid ADK app name"),
        (["-"], "x", "Name the apps that get the question"),
        (["--apps", "one", "-"], " \n", "The question is empty"),
    ],
)
def test_read_script_refuses_an_unclear_question(
    argv: list[str], question: str, reason: str
) -> None:
    with pytest.raises(ScriptInputError, match=reason):
        read_script(argv, io.StringIO(question))


@pytest.mark.skipif(sys.platform == "win32", reason="os.kill would end the process there")
def test_an_app_ends_when_the_runner_is_killed(repo: Path) -> None:
    """Otherwise each interrupted run leaves a process behind."""
    code = (
        "import asyncio, os, sys\nfrom pathlib import Path\n"
        "from agent_bridge.domain import AppName, AppProgram\n"
        "from agent_bridge.process_adapter import AppProcessGateway\n"
        "async def main():\n"
        "    one = AppName('one')\n"
        "    program = AppProgram(one, Path(sys.argv[1]), dict(os.environ))\n"
        "    async with AppProcessGateway([program], call_timeout_secs=5) as gateway:\n"
        "        print(await gateway.ask(one, 'process'), flush=True)\n"
        "        await asyncio.sleep(60)\n"
        "asyncio.run(main())\n"
    )
    with subprocess.Popen(
        [sys.executable, "-c", code, str(repo / "own")], stdout=subprocess.PIPE, encoding="utf-8"
    ) as runner:
        assert runner.stdout is not None
        app_process = int(runner.stdout.readline())
        os.kill(app_process, 0)
        runner.kill()
    for _ in range(100):
        try:
            os.kill(app_process, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    pytest.fail("the process of the app still runs")


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell of Windows")
def test_powershell_hands_over_app_names_with_a_comma() -> None:
    command = f"'print(1)' | & '{sys.executable}' -m agent_bridge.run_adk_sandbox --apps evil,worse"
    done = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command],
        capture_output=True,
        cwd=REPO_ROOT,
        timeout=60,
        check=False,
    )
    assert b"[App Not Allowed] evil, worse" in done.stderr + done.stdout
