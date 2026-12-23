# Hard rules

<!--
Rules that must never break. Only a human changes this file.
Start with three to five. A preference is not a hard rule.
Other texts call them invariants.
"Enforced by" names a file in backticks, and that file must contain the ID. If no check is possible, write: review - who checks it, and when.
Never delete an entry. Add "- Status: retired, REASON" to it.

Example:
  RULE-001: Webhooks are idempotent
  - Rule: A repeated webhook MUST change nothing.
  - Why: The payment provider sends duplicates. See docs/project-records/incidents/2026-03-02-double-refund.md.
  - Enforced by: `tests/test_webhook.py`
Write the ID line as a level-two heading.
-->

## RULE-001: ADK apps never import the sandbox
- Rule: Code in `adk_apps/` MUST NOT import `agent_bridge`, `src` or `pydantic_monty`.
- Why: Each app must run alone with `adk web` and `adk run`. Without `agent_bridge/`, all apps must still work.
- Enforced by: `tests/test_sandbox_bridge.py`

## RULE-002: The API key never enters the sandbox
- Rule: A sandbox script MUST NOT be able to read `GOOGLE_API_KEY`, `GEMINI_API_KEY` or a `.env` file.
- Why: Coding agents write the scripts. A script that can read the key can print it into the chat.
- Enforced by: `tests/test_sandbox_bridge.py`

## RULE-003: A folder with a secret file is never mounted
- Rule: The sandbox MUST refuse each mount that contains a file with the name of a secret file, at any depth. These are `.env` and `.env.*`, private keys such as `*.pem` and `id_rsa`, and login files such as `.npmrc` and `credentials.json`. The full list is `_SECRET_FILE_PATTERNS` in `agent_bridge/domain.py`. Templates such as `.env.example` and the public certificate file `cacert.pem` are allowed.
- Why: A mounted file is readable for every sandbox script.
- Enforced by: `tests/test_sandbox_bridge.py`

## RULE-004: Every change works on Windows and macOS
- Rule: The quality gates MUST pass on Windows and on macOS.
- Why: Both are supported from the first day. Text encoding and shell pipes behave differently on Windows.
- Enforced by: `.github/workflows/ci.yml`
