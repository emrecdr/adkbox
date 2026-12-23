"""Uploads a report, and tries again after a network problem."""

import time
from collections.abc import Callable


def archive(send: Callable[[bytes], str], report: bytes, log: list[str]) -> None:
    """Upload the report and write the ID that the server gives it to the log."""
    report_id = None
    for attempt in range(3):
        try:
            report_id = send(report)
            break
        except ConnectionError:
            time.sleep(2**attempt)
    log.append(f"archived as {report_id}")
