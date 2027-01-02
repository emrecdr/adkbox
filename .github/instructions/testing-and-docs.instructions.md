---
name: Testing, Quality Gates & Doc Consistency
description: Offline-first testing with Protocol/BaseLlm fakes, Ruff/Pyrefly/Pytest gates, and doc consistency rules.
applyTo: "tests/**,docs/**,.github/**,README.md,AGENTS.md,CLAUDE.md"
---

# Testing, Quality Gates & Doc Consistency Rules

- **Offline-first deterministic tests:**
  - Prefer structural fakes (`FakeAgentGateway` for `AgentGatewayPort`) and `DeterministicFakeLlm(BaseLlm)` over `monkeypatch`.
  - Any `BaseLlm` test subclass must override `@property def capabilities(self) -> LlmCapabilities` so `uv run pytest -W error` emits zero `FutureWarning`s.
  - Use `monkeypatch` only for environment variables: the settings and API keys that `run_adk_sandbox.py` reads, and `ADK_MODEL` / app `.env` handling in `adk_apps/`. Use clean `tmp_path` directories without `.env` so `load_dotenv()` does not pollute subsequent tests.
- **Live integration tests:** Decorate tests that require a real `GOOGLE_API_KEY` and network access with `@pytest.mark.live`, call `_require_live_api_key()`, and run the script with `_run_live_script()`, which uses a separate process. The default `uv run pytest` leaves these tests out; start them with `uv run pytest -m live`.
- **Doc consistency:** [docs/project-records/ARCHITECTURE.md](../../docs/project-records/ARCHITECTURE.md) is the design document; it does not copy the code. Update it when the architecture, security model, or sandbox limits change. When a user-visible error header, limit, or setting changes, update `AGENTS.md`, `README.md`, `CLAUDE.md`, and `.github/skills/adkbox-sandbox-orchestration/SKILL.md` together.
- **Copilot files:** `.github/` skills and agents may use only the front matter fields that Copilot sessions support. Do not add prompt files, `handoffs`, or an agent `argument-hint`. Tests check this, and also that every documented PowerShell pipe sets `$OutputEncoding`.
- **The personal skill is a tested document:** `tests/test_review_script.py` runs the install command from `README.md` and the commands in [docs/personal-skill/SKILL.md](../../docs/personal-skill/SKILL.md), on each system. Keep `-I` in those commands. The installed skill is a copy: after a change, tell the user to run the install command again.
- **The guide for apps is a tested document:** a test loads the template and compares the example report in [docs/build-an-app.md](../../docs/build-an-app.md) with the real one. It is the only full guide for apps: link to it, and do not copy its rules.
- **Markdown code blocks are formatted:** `ruff format` also checks Python blocks inside Markdown files (two blank lines around top-level functions).
- **Mandatory quality gates:**

  ```bash
  uv run ruff check .
  uv run ruff format --check .
  uv run pyrefly check
  uv run pytest -W error -v
  ```
