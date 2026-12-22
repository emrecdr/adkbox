---
title: "A confident audit contained wrong claims about the SDKs"
status: active
date: 2026-12-22
applies_to:
  - "adk_apps/**"
  - "agent_bridge/**"
rule: "Prove each claim about google-adk, google-genai or pydantic-monty with a small run of that package itself, or in its installed source, before you plan on it"
revisit_by: 2027-06-20
---

## What happened

The first audit proposed a shared package and a new sandbox API. A second validation tested its claims, and several were wrong. For example, it said that `gemini-2.5-flash` returns `404`, that `pyrefly` cannot check a module against a `Protocol`, and that scripts cannot choose an app by name. The proposal lost most of its reasons.

The validation report had errors too. The main example of its own proposal failed the type check.

The trap came back during the fixes. A test with another HTTP client seemed to show that Gemini calls ignore the certificates of the system. We added `truststore`. The real Gemini client then showed that `truststore` was not needed. `truststore` also ignored the `SSL_CERT_FILE` setting, so we removed it.

## Why

The claims sounded exact, but nobody had run them. These packages change fast, and their documents do not always match the installed version.

## Can a machine catch it?

Only in part. The tests now check the documented sandbox modules, the documented limit on parallel calls and the certificate choice. No test can check a claim in a plan.

Evidence: `_docs/adkbox_audit_and_roadmap.md` and `_docs/adkbox_validation_and_recommendations.md` in commit `5ff014f`.
