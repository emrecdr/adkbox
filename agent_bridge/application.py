from __future__ import annotations

from dataclasses import dataclass

from agent_bridge.domain import (
    ExecutionOutcome,
    ExitStatus,
    MountConfigurationError,
    SandboxRequest,
    validate_disjoint_mounts,
)
from agent_bridge.ports import AgentGatewayPort, CodeSandboxPort


def validate_sandbox_request(request: SandboxRequest) -> ExecutionOutcome | None:
    """Validate script presence and mount invariants before booting host runtimes."""
    if not request.code.strip():
        return ExecutionOutcome(
            exit_code=ExitStatus.VALIDATION_ERROR,
            stderr="Pass Python code via stdin.\n",
        )

    try:
        validate_disjoint_mounts(request.mounts, forbidden_roots=request.forbidden_roots)
    except MountConfigurationError as exc:
        return ExecutionOutcome(
            exit_code=ExitStatus.VALIDATION_ERROR,
            stderr=f"[Mount Error] {exc}\n",
        )

    return None


@dataclass(frozen=True, slots=True)
class RunSandboxScriptUseCase:
    """Application use case orchestrating validated sandbox script execution."""

    sandbox: CodeSandboxPort

    async def execute(
        self,
        request: SandboxRequest,
        gateway: AgentGatewayPort,
    ) -> ExecutionOutcome:
        if (error := validate_sandbox_request(request)) is not None:
            return error

        return await self.sandbox.execute(request, gateway)
