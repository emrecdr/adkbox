"""Fixtures for all test files."""

from pathlib import Path

import pytest


def write_user_setting(
    monkeypatch: pytest.MonkeyPatch, repo_root: Path, name: str, value: str | None
) -> None:
    """Write a line in `.env`, as the user does. The runner refuses a value from elsewhere.

    The variable is set too. Otherwise the value would stay in this process after the test.
    """
    env_file = repo_root / ".env"
    lines = env_file.read_text(encoding="utf-8").splitlines() if env_file.exists() else []
    lines = [line for line in lines if not line.startswith(f"{name}=")]
    if value is None:
        monkeypatch.delenv(name, raising=False)
    else:
        lines.append(f"{name}={value}")
        monkeypatch.setenv(name, value.strip())
    env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.fixture(autouse=True)
def no_own_folders(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the developer's own folders out of the tests: importing the apps loads the root `.env`.

    A new process gets the empty value too, and `load_dotenv` does not replace it.
    """
    monkeypatch.setenv("ADKBOX_EXTRA_MOUNTS", "")
    monkeypatch.setenv("ADKBOX_APPS_DIR", "")
    # An empty list allows no app. Without the setting, the apps of the repository are allowed.
    monkeypatch.delenv("ADKBOX_ALLOWED_APPS", raising=False)
