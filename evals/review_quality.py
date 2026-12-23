"""Count the known bugs that the `reviewer` app finds in `samples/`, and its false alarms.

    uv run python -m evals.review_quality

Run it before and after a change of the reviewer instruction or the model. It calls the real model
and uses the quota of your API key. Results differ from run to run, so compare several runs.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from pathlib import Path

from agent_bridge.domain import ExitStatus, ReadOnlyMount
from agent_bridge.ports import AgentGatewayPort
from agent_bridge.run_adk_sandbox import (
    REPO_ROOT,
    configure_sdk_logging,
    configure_utf8_stdio,
    run_script,
)

SAMPLES = Path(__file__).resolve().parent / "samples"
# The lines that a correct finding can quote: the cause of the bug, or the place where it shows. A
# sample without a bug has none. The samples do not name their bugs, because the model reads them.
KNOWN_BUGS: dict[str, tuple[str, ...]] = {
    "admin_route.ts": ("if (!users.isAdmin(callerId)) {",),
    "attachment.py": (
        "path = ATTACHMENTS / str(ticket_id) / file_name",
        "return path.read_bytes()",
    ),
    "customer_search.py": (
        "query = f\"SELECT id, name FROM customers WHERE name LIKE '%{name}%'\"",
        'return db.execute(f"{query} ORDER BY name LIMIT ?", (limit,)).fetchall()',
    ),
    "median.ts": ("const sorted = [...prices].sort();",),
    "pagination.py": ("start = page * size", "return items[start : start + size]"),
    "rental.py": ("seconds = (end - start).seconds", "hours = -(-seconds // 3600)"),
    "settings_file.py": (),
    "split_bill.py": (),
    "transfer.py": (
        "if await accounts.balance(account) < cents:",
        "await accounts.change(account, -cents)",
    ),
    "unique_tags.ts": (),
    "upload.py": (
        "except ConnectionError:",
        "time.sleep(2**attempt)",
        'log.append(f"archived as {report_id}")',
    ),
}
_FINDING_RE = re.compile(r"^\[[A-Z]+\] /samples/(\S+):(\d+) .*", re.MULTILINE)


@dataclass(slots=True)
class Result:
    found: set[str] = field(default_factory=set)
    missed: set[str] = field(default_factory=set)
    false_alarms: list[str] = field(default_factory=list)


def score(report: str) -> Result:
    """Compare the confirmed findings in the output of `recipes/review.py` with the known bugs."""
    result = Result()
    for match in _FINDING_RE.finditer(report):
        name, number = match[1], int(match[2])
        line = (SAMPLES / name).read_text(encoding="utf-8").splitlines()[number - 1]
        if line.strip() in KNOWN_BUGS[name]:
            result.found.add(name)
        else:
            result.false_alarms.append(match[0])
    result.missed = {name for name, bug_lines in KNOWN_BUGS.items() if bug_lines} - result.found
    return result


async def measure(*, gateway: AgentGatewayPort | None = None) -> Result:
    """Review all samples with the real review script and print its report."""
    outcome = await run_script(
        (REPO_ROOT / "recipes" / "review.py").read_text(encoding="utf-8"),
        args=("/samples",),
        mounts=(ReadOnlyMount(host_dir=SAMPLES, virtual_path="/samples"),),
        gateway=gateway,
    )
    if outcome.exit_code != ExitStatus.OK:
        raise SystemExit(outcome.stderr)
    print(outcome.stdout + outcome.stderr)
    return score(outcome.stdout)


def main() -> None:
    configure_utf8_stdio()  # A model can answer with `→`, which a Windows file or pipe refuses.
    configure_sdk_logging(debug=False)
    result = asyncio.run(measure())
    print(f"Found {len(result.found)} of {len(result.found | result.missed)} known bugs.")
    print(f"Missed: {', '.join(sorted(result.missed)) or 'none'}")
    print(f"Possible false alarms: {len(result.false_alarms)}. Read them: some can be right.")
    for alarm in result.false_alarms:
        print(f"  {alarm}")


if __name__ == "__main__":
    main()
