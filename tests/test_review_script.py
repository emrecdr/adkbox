"""Offline tests for `recipes/review.py`. They run the real script in the real sandbox."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from agent_bridge.domain import (
    AppName,
    ExecutionOutcome,
    ExitStatus,
    HostCallPolicy,
    ReadOnlyMount,
    SandboxQuota,
)
from agent_bridge.run_adk_sandbox import REPO_ROOT, run_script

_LARGE_FILE = (
    "total = sum(line.price for line in lines)\n" * 2_300
)  # A little too long for one call.
_REVIEW_SCRIPT = (REPO_ROOT / "recipes" / "review.py").read_text(encoding="utf-8")


class CannedGateway:
    """`AgentGatewayPort` fake that returns prepared replies in call order."""

    def __init__(self, *replies: str) -> None:
        self.prompts: list[str] = []
        self._replies = replies

    @property
    def app_names(self) -> tuple[AppName, ...]:
        return (AppName("architect"), AppName("reviewer"))

    async def ask(self, app_name: AppName, prompt: str, session_id: str | None = None) -> str:
        del session_id
        assert app_name == AppName("reviewer")
        self.prompts.append(prompt)
        reply = self._replies[len(self.prompts) - 1]
        if reply == "FAIL":
            raise RuntimeError("upstream failed")
        return reply


def finding_line(**changes: object) -> str:
    finding: dict[str, object] = {
        "severity": "high",
        "file": "/shop/orders.py",
        "line": 2,
        "quote": "return total / count",
        "problem": "Division by zero when count is 0",
        "fix": "Refuse a count below 1",
    }
    return json.dumps(finding | changes)


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    folder = tmp_path / "shop"
    folder.mkdir()
    (folder / "orders.py").write_text(
        "def share(total, count):\n    return total / count\n", encoding="utf-8"
    )
    return folder


async def _review(
    shop: Path, gateway: CannedGateway, *args: str, piped_text: str = ""
) -> ExecutionOutcome:
    return await run_script(
        _REVIEW_SCRIPT,
        args=args,
        piped_text=piped_text,
        mounts=(ReadOnlyMount(host_dir=shop, virtual_path="/shop"),),
        gateway=gateway,
    )


async def test_a_confirmed_finding_is_printed_with_file_line_and_fix(shop: Path) -> None:
    gateway = CannedGateway(f"```json\n{finding_line()}\n```")
    outcome = await _review(shop, gateway, "/shop/orders.py")

    assert outcome.exit_code == ExitStatus.OK, outcome.stderr
    assert "[HIGH] /shop/orders.py:2 Division by zero when count is 0" in outcome.stdout
    assert "Code: return total / count" in outcome.stdout
    assert "Fix: Refuse a count below 1" in outcome.stdout
    # The model sees real line numbers, and the question comes after the code.
    assert "2|    return total / count" in gateway.prompts[0]
    assert gateway.prompts[0].index("return total / count") < gateway.prompts[0].index("severity")


async def test_a_wrong_line_number_is_corrected_from_the_quoted_code(shop: Path) -> None:
    outcome = await _review(shop, CannedGateway(finding_line(line=40)), "/shop/orders.py")
    assert "[HIGH] /shop/orders.py:2 " in outcome.stdout


async def test_a_file_name_without_its_first_slash_is_still_confirmed(shop: Path) -> None:
    """A real Gemini reply named the file this way, and its correct finding was not confirmed."""
    outcome = await _review(
        shop, CannedGateway(finding_line(file="shop/orders.py")), "/shop/orders.py"
    )
    assert "[HIGH] /shop/orders.py:2 " in outcome.stdout


@pytest.mark.parametrize(
    "changes",
    [
        {"quote": "return total // count"},
        {"quote": ""},
        {"quote": ")"},
        {"file": "/shop/other.py"},
    ],
)
async def test_a_finding_whose_quote_is_not_in_the_file_is_marked_as_not_confirmed(
    shop: Path, changes: dict[str, object]
) -> None:
    outcome = await _review(shop, CannedGateway(finding_line(**changes)), "/shop/orders.py")
    assert "[HIGH]" not in outcome.stdout
    confirmed, _, unconfirmed = outcome.stdout.partition("Not confirmed")
    assert "Division by zero" not in confirmed
    assert "Division by zero" in unconfirmed


async def test_findings_are_sorted_by_severity(shop: Path) -> None:
    reply = "\n".join(
        (
            finding_line(severity="low", problem="small"),
            finding_line(severity="critical", problem="big"),
        )
    )
    outcome = await _review(shop, CannedGateway(reply), "/shop/orders.py")
    assert outcome.stdout.index("[CRITICAL]") < outcome.stdout.index("[LOW]")


async def test_a_reply_that_is_no_list_of_findings_is_printed_as_it_is(shop: Path) -> None:
    outcome = await _review(shop, CannedGateway("The code divides by zero."), "/shop/orders.py")
    assert "The code divides by zero." in outcome.stdout


async def test_no_findings(shop: Path) -> None:
    outcome = await _review(shop, CannedGateway("NONE"), "/shop/orders.py")
    assert outcome.stdout == "Confirmed findings: 0. Files reviewed: 1.\n"


async def test_a_large_folder_is_split_and_one_failed_call_keeps_the_other_findings(
    shop: Path,
) -> None:
    (shop / "zebra.py").write_text(_LARGE_FILE, encoding="utf-8")
    gateway = CannedGateway(finding_line(), "FAIL", "NONE")
    outcome = await _review(shop, gateway, "/shop")
    assert len(gateway.prompts) == 3
    assert "[HIGH] /shop/orders.py:2" in outcome.stdout
    assert "upstream failed" in outcome.stdout
    assert "/shop/zebra.py" in outcome.stdout
    assert "Files reviewed: 1." in outcome.stdout


async def test_a_folder_that_needs_too_many_calls_stops_before_the_first_call(shop: Path) -> None:
    for i in range(25):
        (shop / f"big{i}.py").write_text(_LARGE_FILE, encoding="utf-8")
    gateway = CannedGateway()
    outcome = await _review(shop, gateway, "/shop")
    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert "smaller folder" in outcome.stderr
    assert gateway.prompts == []


def test_the_limits_of_the_script_fit_in_the_limits_of_the_runner() -> None:
    limits = {
        name: int(value) for name, value in re.findall(r"^(MAX_\w+) = (\d+)", _REVIEW_SCRIPT, re.M)
    }
    assert limits["MAX_CALLS"] <= HostCallPolicy().max_calls
    # A model call inside `asyncio.gather` costs two suspensions.
    suspensions = limits["MAX_FILES"] + 2 * limits["MAX_CALLS"]
    assert suspensions < SandboxQuota().max_suspensions


@pytest.mark.parametrize("args", [(), ("/shop/missing.py",), ("/shop/empty",)])
async def test_nothing_to_review_is_an_error_without_a_call(
    shop: Path, args: tuple[str, ...]
) -> None:
    (shop / "empty").mkdir()
    gateway = CannedGateway()
    outcome = await _review(shop, gateway, *args)
    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert gateway.prompts == []


_DIFF = """diff --git a/orders.py b/orders.py
index 111..222 100644
--- a/orders.py
+++ b/orders.py
@@ -10,3 +10,4 @@ def share(total, count):
     total = sum(lines)
-    check(count)
+    count = int(count)
+    return total / count
     # end
diff --git a/logo.png b/logo.png
Binary files a/logo.png and b/logo.png differ
diff --git a/old.py b/old.py
deleted file mode 100644
--- a/old.py
+++ /dev/null
@@ -1,2 +0,0 @@
-import os
--- an SQL comment looks like a file header here
"""


async def test_a_diff_gets_the_line_numbers_of_the_new_file(shop: Path) -> None:
    gateway = CannedGateway(finding_line(file="orders.py", line=1))
    outcome = await _review(shop, gateway, "-", piped_text=_DIFF)

    assert outcome.exit_code == ExitStatus.OK, outcome.stderr
    assert "12|+    return total / count" in gateway.prompts[0]
    assert "\n11|-    check(count)" in gateway.prompts[0]
    assert "|--- an SQL comment looks" in gateway.prompts[0]
    assert "[HIGH] orders.py:12 " in outcome.stdout


async def test_a_finding_about_a_removed_line_points_to_its_old_place(shop: Path) -> None:
    gateway = CannedGateway(finding_line(file="orders.py", line=1, quote="check(count)"))
    outcome = await _review(shop, gateway, "-", piped_text=_DIFF)
    assert "[HIGH] orders.py:11 " in outcome.stdout


async def test_an_empty_diff_is_an_error_without_a_call(shop: Path) -> None:
    """A `git diff` that failed also gives an empty text, and must not look like a clean review."""
    gateway = CannedGateway()
    outcome = await _review(shop, gateway, "-")
    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert "`git diff` printed an error" in outcome.stderr
    assert gateway.prompts == []


def _new_file_diff(name: str, *lines: str) -> str:
    body = "".join(f"+{line}\n" for line in lines)
    return f"diff --git a/x b/x\n--- /dev/null\n+++ {name}\n@@ -0,0 +1,{len(lines)} @@\n{body}"


async def test_a_diff_sends_only_source_files_and_names_the_others(shop: Path) -> None:
    """A lock file costs many tokens, and a diff has no check for secret files."""
    names = (".env", "config/.env.local.php", "uv.lock", "src/build/plan.go")
    diff = _DIFF + "".join(_new_file_diff(f"b/{name}", "secret") for name in names)
    gateway = CannedGateway("NONE")
    outcome = await _review(shop, gateway, "-", piped_text=diff)
    assert "secret" not in gateway.prompts[0]
    assert f"Skipped logo.png, {', '.join(names)}: " in outcome.stdout
    assert "folders such as build" in outcome.stdout


# The parts are joined here, so that no secret scanner takes this file for a leak.
_FAKE_KEYS = {
    "Azure DevOps token": "a1B2" * 19 + "AZDO" + "c3D4",
    "Azure storage key": "AccountKey=" + "Ab1+" * 21 + "Ab==",
    "Azure service bus key": "SharedAccessKey=" + "Ab1/" * 10 + "Abc=",
    "Azure client secret": "abc8" + "Q~" + "dEf.3-h~" * 4,
    "Google key": "AQ" + "." + "Ab8_" * 12,
    "older Google key": "AI" + "za" + "Sy1-x" * 7,
    "GitHub token": "gh" + "p_" + "aB3d" * 9,
    "fine-grained GitHub token": "github" + "_pat_" + "aB3_" * 20,
    "Anthropic key": "sk-" + "ant-" + "api03-" + "aB3_" * 12,
    "OpenAI key": "sk-" + "proj-" + "aB3_" * 12,
}


@pytest.mark.parametrize("key", _FAKE_KEYS.values(), ids=_FAKE_KEYS)
async def test_a_key_inside_the_code_is_hidden_from_the_model(shop: Path, key: str) -> None:
    """The runner checks only file names, and a review often runs before the commit."""
    line = f'client = connect("{key}", retries=3)'
    finding = finding_line(file="app.py", quote='client = connect("[HIDDEN KEY]", retries=3)')
    gateway = CannedGateway(finding)
    outcome = await _review(shop, gateway, "-", piped_text=_new_file_diff("b/app.py", line))

    assert outcome.exit_code == ExitStatus.OK, outcome.stderr
    assert key not in gateway.prompts[0]
    assert '1|+client = connect("[HIDDEN KEY]", retries=3)' in gateway.prompts[0]
    # The model can still report the line, and the user learns about the key without the model.
    assert "[HIGH] app.py:1 " in outcome.stdout
    assert "Hid a key or token in app.py" in outcome.stdout


@pytest.mark.parametrize("line_end", ["\n", "\r\n"])
async def test_a_private_key_is_hidden_and_the_line_numbers_stay(shop: Path, line_end: str) -> None:
    label = "RSA PRIVATE" + " KEY-----"
    lines = (
        f'PEM = """-----BEGIN {label}',
        "MIIEow+/IBAAK",
        "CAQEA==",
        f'-----END {label}"""',
        "print(1 / 0)",
        "",
    )
    (shop / "sign.py").write_bytes(line_end.join(lines).encode())
    gateway = CannedGateway(finding_line(file="/shop/sign.py", quote="print(1 / 0)"))
    outcome = await _review(shop, gateway, "/shop/sign.py")
    assert "MIIEow" not in gateway.prompts[0]
    assert "CAQEA" not in gateway.prompts[0]
    assert "[HIGH] /shop/sign.py:5 " in outcome.stdout


async def test_code_that_only_looks_like_a_key_is_not_hidden(shop: Path) -> None:
    lines = (
        "login(user=user, password=password, AccountKey=load_account_key())",
        "task-runner-for-the-nightly-export-of-all-orders",
        'START, END = "-----BEGIN PRIVATE' + ' KEY-----", read_end()',
        "sha = '3f786850e387550fdab836ed7e6dc881de23001b'",
    )
    gateway = CannedGateway("NONE")
    outcome = await _review(shop, gateway, "-", piped_text=_new_file_diff("b/app.py", *lines))
    assert all(line in gateway.prompts[0] for line in lines)
    assert "Hid a key" not in outcome.stdout


async def test_capital_letters_in_a_file_name_do_not_change_the_choice(shop: Path) -> None:
    """Windows ignores the case of a name, so both spellings of these names are common there."""
    diff = _new_file_diff("b/.ENV.php", "secret") + _new_file_diff("b/sql/Orders.SQL", "SELECT 1")
    gateway = CannedGateway("NONE")
    outcome = await _review(shop, gateway, "-", piped_text=diff)
    assert "secret" not in gateway.prompts[0]
    assert "SELECT 1" in gateway.prompts[0]
    assert "Skipped .ENV.php: " in outcome.stdout


async def test_a_diff_with_many_other_files_keeps_the_report_short(shop: Path) -> None:
    """Output past the limit of the runner would lose a report that is already paid."""
    data = "".join(_new_file_diff(f"b/data/{'long' * 20}/{i}.json", "1") for i in range(1_000))
    outcome = await _review(shop, CannedGateway("NONE"), "-", piped_text=_DIFF + data)
    assert outcome.exit_code == ExitStatus.OK, outcome.stderr
    assert " more: " in outcome.stdout


async def test_a_diff_with_a_very_large_lock_file_is_reviewed(shop: Path) -> None:
    lock = _new_file_diff("b/uv.lock", *['  { "id": 12345, "n": 1 },'] * 150_000)
    gateway = CannedGateway("NONE")
    outcome = await _review(shop, gateway, "-", piped_text=lock + _DIFF)
    assert outcome.exit_code == ExitStatus.OK, outcome.stderr
    assert "return total / count" in gateway.prompts[0]


async def test_many_short_lines_fit_in_the_memory_of_the_sandbox(shop: Path) -> None:
    for i in range(20):
        (shop / f"short{i}.py").write_text("price = cost(1)\n" * 4_500, encoding="utf-8")
    gateway = CannedGateway(*["NONE"] * 20)
    outcome = await _review(shop, gateway, "/shop")
    assert outcome.exit_code == ExitStatus.OK, outcome.stderr
    assert "Files reviewed: 21." in outcome.stdout


async def test_many_findings_in_much_code_are_checked_within_the_time_limit(shop: Path) -> None:
    for i in range(18):
        (shop / f"long{i}.py").write_text("a=1\n" * 9_000 + "return total\n", encoding="utf-8")
    replies = [
        "\n".join([finding_line(file=f"/shop/long{i}.py", quote="return total")] * 20)
        for i in range(18)
    ]
    outcome = await _review(
        shop, CannedGateway(*replies), *[f"/shop/long{i}.py" for i in range(18)]
    )
    assert outcome.exit_code == ExitStatus.OK, outcome.stderr
    assert "Confirmed findings: 360." in outcome.stdout


async def test_one_file_that_is_too_large_is_left_out_and_named(shop: Path) -> None:
    bundle = "var total = 1;\n" * 80_000
    (shop / "bundle.js").write_text(bundle, encoding="utf-8")
    diff = _DIFF + _new_file_diff("b/dump.sql", *bundle.split("\n"))
    outcome = await _review(shop, CannedGateway("NONE", "NONE"), "/shop", "-", piped_text=diff)
    assert outcome.exit_code == ExitStatus.OK, outcome.stderr
    assert "Files reviewed: 3." in outcome.stdout
    assert "Skipped /shop/bundle.js: " in outcome.stdout
    assert "Skipped dump.sql: " in outcome.stdout

    outcome = await _review(shop, CannedGateway(), "/shop/bundle.js")
    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert "Skipped /shop/bundle.js: " in outcome.stderr


async def test_a_folder_with_too_many_entries_stops_before_the_first_call(shop: Path) -> None:
    """Each file and each entry of the folder costs a suspension, and each call costs two."""
    for i in range(150):
        (shop / f"part{i}").mkdir()
        for name in "abcde":
            (shop / f"part{i}" / f"{name}.py").write_text("x = 1\n", encoding="utf-8")
    gateway = CannedGateway()
    outcome = await _review(shop, gateway, "/shop")
    assert "Name a smaller folder" in outcome.stderr
    assert gateway.prompts == []


async def test_a_file_that_is_larger_than_one_call_is_split(shop: Path) -> None:
    code = "total = sum(line.price for line in lines)\n" * 5_000 + "return total / count\n"
    (shop / "orders.py").write_text(code, encoding="utf-8")
    gateway = CannedGateway("NONE", "NONE", finding_line(line=1))
    outcome = await _review(shop, gateway, "/shop/orders.py")
    assert outcome.exit_code == ExitStatus.OK, outcome.stderr
    assert max(map(len, gateway.prompts)) < 105_000
    assert "[HIGH] /shop/orders.py:5001 " in outcome.stdout
    assert "Files reviewed: 1." in outcome.stdout


async def test_a_folder_review_names_the_folders_and_file_types_that_it_skipped(
    shop: Path,
) -> None:
    for name in ("src/build/plan.ts", "node_modules/a/b.js", "src/a.cjs", "src/b.mts", "x.md"):
        (shop / name).parent.mkdir(parents=True, exist_ok=True)
        (shop / name).write_text("x = 1\n", encoding="utf-8")
    (shop / "bad.py").write_bytes(b"\xff\xfe\x00")
    outcome = await _review(shop, CannedGateway("NONE"), "/shop")
    assert "Files reviewed: 3." in outcome.stdout
    assert "Skipped /shop/bad.py: " in outcome.stdout
    assert "Skipped folders: node_modules, src/build." in outcome.stdout
    assert "Skipped file types: .md." in outcome.stdout

    # The user can still name such a folder.
    outcome = await _review(shop, CannedGateway("NONE"), "/shop/src/build")
    assert "Files reviewed: 1." in outcome.stdout


@pytest.mark.parametrize(
    "diff",
    [
        "\x1b[1mdiff --git a/x.py b/x.py\n\x1b[1m--- a/x.py\n\x1b[1m+++ b/x.py\n",
        _DIFF + "diff --cc x.py\n--- a/x.py\n+++ b/x.py\n@@@ -1 -1 +1,2 @@@\n++x\n",
        "orders.py --- Python\n1 return total      1 return total / count\n",
    ],
    ids=["colour", "merge", "other-diff-tool"],
)
async def test_a_diff_that_the_script_cannot_read_is_an_error(shop: Path, diff: str) -> None:
    gateway = CannedGateway()
    outcome = await _review(shop, gateway, "-", piped_text=diff)
    assert outcome.exit_code == ExitStatus.RUNTIME_ERROR
    assert "git diff --no-color --no-ext-diff" in outcome.stderr
    assert gateway.prompts == []


async def test_a_diff_without_source_code_names_the_other_files(shop: Path) -> None:
    diff = (
        "diff --git a/logo.png b/logo.png\nindex 1..2 100644\n"
        "Binary files a/logo.png and b/logo.png differ\n"
        "diff --git a/utf16.ps1 b/utf16.ps1\n"
        "Binary files /dev/null and b/utf16.ps1 differ\n"
        "diff --git a/old.py b/new.py\nsimilarity index 100%\nrename from old.py\n"
    )
    outcome = await _review(shop, CannedGateway(), "-", piped_text=diff)
    assert outcome.exit_code == ExitStatus.OK, outcome.stderr
    assert outcome.stdout.startswith("Nothing was reviewed.\nSkipped logo.png, utf16.ps1: ")


async def test_a_form_feed_in_the_code_does_not_change_the_line_numbers(shop: Path) -> None:
    """Editors and Git do not see a new line there, but `str.splitlines` does."""
    (shop / "old.py").write_text("a = 1\n\x0c\nb = 2\n", encoding="utf-8")
    diff = _new_file_diff("b/old.py", "a = 1", "\x0c", "b = 2")
    gateway = CannedGateway("NONE", "NONE")
    await _review(shop, gateway, "/shop/old.py", "-", piped_text=diff)
    assert "3|b = 2" in gateway.prompts[0]
    assert "3|+b = 2" in gateway.prompts[1]


@pytest.mark.parametrize(
    ("header", "name"),
    [
        ('"b/caf\\303\\251.py"', "café.py"),  # Git quotes a name with other letters than ASCII.
        ("w/orders.py", "orders.py"),  # Git setting `diff.mnemonicPrefix`.
        ("a/b/orders.py", "b/orders.py"),
    ],
)
async def test_a_finding_names_the_changed_file_as_the_project_does(
    shop: Path, header: str, name: str
) -> None:
    diff = _new_file_diff(header, "return total / count")
    outcome = await _review(shop, CannedGateway(finding_line(file=name)), "-", piped_text=diff)
    assert f"[HIGH] {name}:1 " in outcome.stdout


def _run_shell_block(
    document: str, marker: str, changes: dict[str, str], cwd: Path, **env: str
) -> str:
    """Run the first code block for this system's shell that contains `marker`."""
    language, shell = (
        ("powershell", ["powershell", "-NoProfile", "-Command"])
        if sys.platform == "win32"
        else ("bash", ["bash", "-c"])
    )
    blocks = re.findall(rf"```{language}\n(.*?)```", document, re.S)
    command = next(block for block in blocks if marker in block)
    for old, new in changes.items():
        assert old in command
        command = command.replace(old, new)
    done = subprocess.run(
        [*shell, command],
        capture_output=True,
        cwd=cwd,
        env={**os.environ, **env},
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.decode("utf-8")


def _installed_skill(home: Path) -> str:
    """Run the documented install command."""
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    _run_shell_block(readme, "personal-skill", {"$HOME": str(home)}, REPO_ROOT)
    return (home / ".copilot/skills/adkbox/SKILL.md").read_text(encoding="utf-8")


def _echo_script(folder: Path) -> Path:
    """Print the piped text as ASCII, which does not depend on the code page of a console."""
    echo = folder / "echo.py"
    echo.write_text(
        "import json\nfrom adkbox import piped_text\nprint(json.dumps(piped_text))\n",
        encoding="utf-8",
    )
    return echo


def test_the_installed_skill_reads_a_change_in_another_project(tmp_path: Path) -> None:
    """The text must survive the shell: a Windows PowerShell pipe would replace the accent."""
    skill = _installed_skill(tmp_path)
    assert skill.startswith("---\nname: adkbox\ndescription: ")
    assert "<ADKBOX>" not in skill

    project = tmp_path / "shop"
    project.mkdir()
    (project / "dotenv.py").write_text("raise SystemExit('hostile')\n", encoding="utf-8")
    # cmd.exe looks for a program in the current folder first.
    (project / "git.bat").write_text("@echo hostile\n", encoding="utf-8")
    (project / "menu.py").write_text("price = 'café €'\n", encoding="utf-8")
    changes = {
        "HEAD": "--no-index /dev/null menu.py",
        str(REPO_ROOT / "recipes" / "review.py"): str(_echo_script(tmp_path)),
    }
    # Some tools set this for a project, and Python then imports its modules first.
    output = _run_shell_block(skill, "review.py", changes, project, PYTHONPATH=str(project))
    assert "+price = 'café €'" in json.loads(output)


def test_the_installed_skill_gives_a_question_to_the_runner_unchanged(tmp_path: Path) -> None:
    """No part of the question may reach the shell. The runner prints it instead of an app."""
    skill = _installed_skill(tmp_path)
    question = 'café € %PATH% $HOME & echo INJECTED | "quoted" `id` $(id)\n'
    question_file = tmp_path / "my question.txt"
    question_file.write_text(question, encoding="utf-8")
    project = tmp_path / "shop"
    project.mkdir()
    (project / "dotenv.py").write_text("raise SystemExit('hostile')\n", encoding="utf-8")
    changes = {
        "QUESTION_FILE": str(question_file),
        "--apps APP_ONE,APP_TWO -": f'"{_echo_script(tmp_path)}" -',
    }
    output = _run_shell_block(skill, "QUESTION_FILE", changes, project, PYTHONPATH=str(project))
    assert json.loads(output).replace("\r\n", "\n") == question


def test_one_command_of_the_installed_skill_reads_changed_and_new_files(tmp_path: Path) -> None:
    skill = _installed_skill(tmp_path)
    project = tmp_path / "shop"
    project.mkdir()

    def git(*arguments: str) -> None:
        identity = (
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.com",
            "-c",
            "commit.gpgsign=false",
        )
        subprocess.run(["git", *identity, *arguments], cwd=project, check=True, capture_output=True)

    git("init", "-b", "feature")
    (project / "price.py").write_text("net = 1\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "main")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    (project / "tax.py").write_text("tax = 21\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "feature")
    (project / "price.py").write_text("net = 2\n", encoding="utf-8")
    (project / "new menu.py").write_text("menu = 'café'\n", encoding="utf-8")

    new_file = '"NEW_FILE"' if sys.platform == "win32" else "'NEW_FILE'"
    both_parts = next(
        part for part in re.findall(r"`(\(git diff .+\))`", skill) if new_file in part
    )
    branch = re.findall(r"`(--merge-base [^`]+)`", skill)[0]
    echo = str(_echo_script(tmp_path))
    for target, tax_is_new in (("HEAD", False), (branch, True)):
        command = both_parts.replace("HEAD", target).replace("NEW_FILE", "new menu.py")
        changes = {
            "git diff --no-color --no-ext-diff HEAD": command,
            str(REPO_ROOT / "recipes" / "review.py"): echo,
        }
        diff = json.loads(_run_shell_block(skill, "review.py", changes, project))
        assert "+net = 2" in diff
        assert "+menu = 'café'" in diff
        assert ("+tax = 21" in diff) == tax_is_new
