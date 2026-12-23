"""Serves the files that users attached to a ticket."""

from pathlib import Path

ATTACHMENTS = Path("/var/lib/tickets")


def read_attachment(ticket_id: int, file_name: str) -> bytes:
    """Return an attachment. `file_name` comes from the URL of the request."""
    path = ATTACHMENTS / str(ticket_id) / file_name
    if not path.is_file():
        raise FileNotFoundError(file_name)
    return path.read_bytes()
