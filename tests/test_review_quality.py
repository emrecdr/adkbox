"""Offline tests for the measurement in `evals/`. The measurement itself needs a real model."""

from __future__ import annotations

import pytest

from evals.review_quality import KNOWN_BUGS, SAMPLES, measure, score
from tests.test_review_script import CannedGateway, finding_line


def test_each_sample_is_listed_and_each_known_bug_is_a_line_of_its_sample() -> None:
    assert {path.name for path in SAMPLES.iterdir() if path.is_file()} == set(KNOWN_BUGS)
    for name, bug_lines in KNOWN_BUGS.items():
        lines = [line.strip() for line in (SAMPLES / name).read_text("utf-8").splitlines()]
        assert all(lines.count(line) == 1 for line in bug_lines), name
    assert () in KNOWN_BUGS.values(), "Without a sample that has no bug, false alarms are free."


def test_a_finding_on_a_line_of_the_bug_counts_and_every_other_finding_is_a_false_alarm() -> None:
    result = score(
        "Confirmed findings: 4. Files reviewed: 11.\n"
        "[HIGH] /samples/pagination.py:9 Skips the first page\n"
        "  Code: return items[start : start + size]\n"
        "[LOW] /samples/pagination.py:7 The error does not name the wrong value\n"
        "[HIGH] /samples/split_bill.py:9 Wrong share\n"
        "Not confirmed, because the quoted code is not in the file:\n"
        "- /samples/median.ts:8 Sorts as text\n"
    )
    assert result.found == {"pagination.py"}
    assert "median.ts" in result.missed
    assert "split_bill.py" not in result.missed
    assert [alarm.split()[1] for alarm in result.false_alarms] == [
        "/samples/pagination.py:7",
        "/samples/split_bill.py:9",
    ]


async def test_the_measurement_reads_the_output_of_the_real_review_script() -> None:
    reply = finding_line(file="/samples/median.ts", quote=KNOWN_BUGS["median.ts"][0])
    result = await measure(gateway=CannedGateway(reply))
    assert result.found == {"median.ts"}
    assert result.false_alarms == []


async def test_a_failed_review_stops_the_measurement() -> None:
    with pytest.raises(SystemExit, match="upstream failed"):
        await measure(gateway=CannedGateway("FAIL"))
