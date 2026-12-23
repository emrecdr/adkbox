from __future__ import annotations

import os
from pathlib import Path

from dotenv import dotenv_values, load_dotenv
from google.adk.agents import Agent
from google.adk.apps import App
from google.adk.models import BaseLlm, Gemini
from google.adk.models.registry import LLMRegistry
from google.genai import types

_APP_DIR = Path(__file__).resolve().parent
_APP_ENV = dotenv_values(_APP_DIR / ".env")
# An empty key in the shell must not hide the key in `.env`.
for _key in ("GOOGLE_API_KEY", "GEMINI_API_KEY"):
    if not os.getenv(_key):
        os.environ.pop(_key, None)
# ADK_MODEL from this app's own .env must not reach other apps through the shared environment.
for _key, _value in _APP_ENV.items():
    if _key != "ADK_MODEL" and _value is not None:
        os.environ.setdefault(_key, _value)
load_dotenv(_APP_DIR.parents[1] / ".env")

MODEL_NAME = _APP_ENV.get("ADK_MODEL") or os.getenv("ADK_MODEL") or "gemini-3.8-flash"
# Waits about half a minute in total: enough for a short overload, not for every quota per minute.
_RETRY_OPTIONS = types.HttpRetryOptions(attempts=6, initial_delay=1.0, max_delay=16.0)


def resolve_model(name: str) -> str | BaseLlm:
    """Give Gemini model names bounded HTTP retries; pass any other name to ADK unchanged."""
    try:
        llm_class = LLMRegistry.resolve(name)
    except ValueError:
        return name
    if llm_class is Gemini:
        # ADK drops a `gemini:` prefix from the name.
        return Gemini(model=LLMRegistry.new_llm(name).model, retry_options=_RETRY_OPTIONS)
    return name


def build_root_agent(model: str | BaseLlm | None = None) -> Agent:
    """Build the architect agent using the configured model or an injected `BaseLlm`."""
    return Agent(
        name="software_architect",
        model=resolve_model(MODEL_NAME) if model is None else model,
        description="Designs lean, flat Hexagonal/Clean/DDD Python architectures without ceremony.",
        instruction=(
            "You are a pragmatic software architect applying only the high-leverage parts of "
            "Onion, Hexagonal (Ports & Adapters via `typing.Protocol`), Clean Architecture "
            "(strict inward dependencies and pure composition roots), and Tactical DDD "
            "(small frozen Value Objects enforcing invariants). Never over-engineer: avoid "
            "deep Java-style folder trees, speculative abstractions, or redundant layers. "
            "Keep responses concise and structured."
        ),
    )


def build_app(model: str | BaseLlm | None = None) -> App:
    """Build the standalone architect ADK `App`."""
    return App(
        name="architect",
        root_agent=build_root_agent(model=model),
    )


root_agent = build_root_agent()

app = App(
    name="architect",
    root_agent=root_agent,
)
