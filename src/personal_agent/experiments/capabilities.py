"""Typed V2 capability registrations for isolated experiment lifecycle actions."""

from __future__ import annotations

from personal_agent.capabilities.models import (
    CapabilityDefinition,
    CapabilityDescriptor,
    CapabilityInvocation,
    RawCapabilityResult,
    RiskLevel,
)

from .sandbox_preflight import WindowsSandboxPreflight

PLAN_READ_ID = "experiment.plan.read"
RUN_ID = "experiment.run"
VERSION = "1.0.0"


def definitions(preflight: WindowsSandboxPreflight) -> tuple[CapabilityDefinition, ...]:
    """Return the fixed V2-only capability set; no caller expands this registry."""

    async def read_plan(invocation: CapabilityInvocation) -> RawCapabilityResult:
        return RawCapabilityResult({"plan_id": str(invocation.arguments["plan_id"])})

    async def run_experiment(invocation: CapabilityInvocation) -> RawCapabilityResult:
        # A production runner cannot begin until the OS sandbox proof is established.
        preflight.require()
        return RawCapabilityResult(
            {
                "run_id": str(invocation.arguments["run_id"]),
                "status": "blocked",
                "reason_code": "experiment_runner_not_configured",
            }
        )

    return (
        CapabilityDefinition(
            CapabilityDescriptor(
                capability_id=PLAN_READ_ID,
                version=VERSION,
                input_schema={"type": "object", "required": ("plan_id",)},
                output_schema={"type": "object", "required": ("plan_id",)},
                risk_level=RiskLevel.READ_ONLY,
                policy_scope="experiment:plan:read",
                timeout_seconds=30.0,
                result_budget_bytes=16 * 1024,
                preview_budget_bytes=4 * 1024,
                external_item_budget_bytes=4 * 1024,
                external_aggregate_budget_bytes=16 * 1024,
            ),
            read_plan,
        ),
        CapabilityDefinition(
            CapabilityDescriptor(
                capability_id=RUN_ID,
                version=VERSION,
                input_schema={"type": "object", "required": ("run_id",)},
                output_schema={"type": "object", "required": ("run_id", "status", "reason_code")},
                risk_level=RiskLevel.EXTERNAL_EFFECT,
                policy_scope="experiment:run",
                has_external_effect=True,
                timeout_seconds=30.0,
                result_budget_bytes=16 * 1024,
                preview_budget_bytes=4 * 1024,
                external_item_budget_bytes=4 * 1024,
                external_aggregate_budget_bytes=16 * 1024,
            ),
            run_experiment,
        ),
    )
