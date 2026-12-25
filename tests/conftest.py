"""Fixtures for all test files."""

import pytest


@pytest.fixture(autouse=True)
def no_own_folders(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the developer's own folders out of the tests: importing the apps loads the root `.env`.

    A new process gets the empty value too, and `load_dotenv` does not replace it.
    """
    monkeypatch.setenv("ADKBOX_EXTRA_MOUNTS", "")
    monkeypatch.setenv("ADKBOX_APPS_DIR", "")
