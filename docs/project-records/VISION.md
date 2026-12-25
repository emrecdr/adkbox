# Vision

<!-- One page. Written once by a human. When the purpose changes, change it here and tell the reason in STORY.md. -->

## Why this project exists

AI coding agents lose context tokens and time when they pass large results through many tool calls or background servers. ADK Box lets one set of Google ADK agents work in two ways: alone, with the normal ADK commands, or together, from one short script in a local sandbox. Only the final answer goes back into the chat.

## What success looks like

- Each app in `adk_apps/` still works when `agent_bridge/` is deleted.
- GitHub Copilot and Gemini can call several apps in one script and get only the final result.
- All quality gates pass on macOS and on Windows.
- The main use always has priority: GitHub Copilot in VS Code on Windows, with projects in Azure DevOps. `reviewer` and `architect` are only demo apps: the product is the runner.

## What we will not build

- MCP servers, A2A servers or HTTP bridges: they add the background servers that this project avoids.
- Docker, Kubernetes or cloud sandboxes: they need extra software or a second account, and a channel back to the host. A cloud sandbox also gives the code to one more company.
- Network access or free host functions inside the sandbox: blocking both is the purpose of the sandbox.
- A central ADK agent that routes to the other apps: the coding agent is the only orchestrator.
- Deep folder trees, dependency injection containers or speculative abstractions: ceremony without a use here.
- A web dashboard: `adk web` already gives one.

## Where it came from

The first specification is from 2026-12-19, under the name `adk-codemode`. It joined two ideas: ADK apps that run alone, and one short sandboxed script that calls several of them. The second idea came from Cloudflare Code Mode, code execution with MCP by Anthropic, and Pydantic Monty. The name ADK Box came later.

Not recorded: the event that led to the first specification.
