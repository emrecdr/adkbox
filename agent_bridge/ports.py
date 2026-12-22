from __future__ import annotations

from typing import Protocol

from agent_bridge.domain import AppName, ExecutionOutcome, SandboxRequest


class AgentGatewayPort(Protocol):
    """Driven port for invoking standalone agent applications on the host."""

    @property
    def app_names(self) -> tuple[AppName, ...]:
        """Sorted tuple of available standalone agent application names."""
        ...

    async def ask(
        self,
        app_name: AppName,
        prompt: str,
        session_id: str | None = None,
    ) -> str:
        """Send a prompt to the named agent application and return its distilled text reply."""
        ...


class CodeSandboxPort(Protocol):
    """Driven port for type-checking and executing untrusted Python scripts."""

    async def execute(
        self,
        request: SandboxRequest,
        gateway: AgentGatewayPort,
    ) -> ExecutionOutcome:
        """Run the request inside an isolated sandbox wired to the agent gateway."""
        ...
