"""Reads the settings of the desktop app."""

import json
from pathlib import Path


def load_theme(path: Path) -> str:
    """Return the theme name, or `light` when the file or the setting is missing or damaged."""
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return "light"
    theme = settings.get("theme") if isinstance(settings, dict) else None
    return theme if isinstance(theme, str) else "light"
