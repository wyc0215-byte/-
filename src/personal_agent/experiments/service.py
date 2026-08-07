"""Explicit application service for the governed isolated-experiment lifecycle."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from personal_agent.capabilities.models import ExecutionEnvironment
from personal_agent.capabilities.skills.models import SkillExecutionRequest, SkillStep

from .capabilities import PLAN_READ_ID, RUN_ID, VERSION
from .persistence import SqlExperimentStore, StoredExperiment

SKILL_ID = "coding-agent-isolated-experiment"
SKILL_VERSION = "1.0.0"
_EFFECT_OPERATIONS = frozenset({"run", "apply_patch", "rollback", "retain", "cleanup"})


@dataclass(frozen=True)
class ExperimentStatus:
    run_id: str
    status: str
    result: dict[str, object] | None


class ExperimentApplicationService:
    """Builds fixed skill steps from persisted IDs; it never accepts executable plans."""

    def __init__(self, store: SqlExperimentStore) -> None:
        self._store = store

    def create_proposal(self, user_id: str, proposal: dict[str, object]) -> tuple[str, str]:
        proposal_id = uuid4().hex
        return proposal_id, self._store.create_proposal(proposal_id, user_id, proposal)

    def create_plan(
        self,
        user_id: str,
        proposal_id: str,
        source_revision: str,
        plan: dict[str, object],
    ) -> tuple[str, str]:
        plan_id = uuid4().hex
        return plan_id, self._store.create_plan(
            plan_id, proposal_id, user_id, source_revision, plan
        )

    def reserve_run(
        self, user_id: str, plan_id: str, idempotency_material: dict[str, object]
    ) -> StoredExperiment:
        run_id = uuid4().hex
        item = self._store.reserve_run(run_id, user_id, plan_id, idempotency_material)
        self._store.append_audit(
            item.run_id,
            user_id,
            "run_reserved",
            "persisted",
            {"plan_id": plan_id},
        )
        return item

    def block_run_after_preflight(
        self,
        user_id: str,
        plan_id: str,
        idempotency_material: dict[str, object],
        reason_code: str,
    ) -> StoredExperiment:
        item = self.reserve_run(user_id, plan_id, idempotency_material)
        if item.status == "reserved":
            self._store.complete_run(item.run_id, user_id, "blocked", {"reason_code": reason_code})
            self._store.append_audit(
                item.run_id,
                user_id,
                "run_blocked",
                reason_code,
                {"plan_id": plan_id},
            )
            return self._store.get_run(item.run_id, user_id) or item
        return item

    def cancel(self, user_id: str, run_id: str) -> ExperimentStatus:
        item = self._store.cancel_run(run_id, user_id)
        self._store.append_audit(
            item.run_id,
            user_id,
            "run_cancelled",
            "cancelled_by_user",
            {},
        )
        return ExperimentStatus(item.run_id, item.status, item.result)

    def status(self, user_id: str, run_id: str) -> ExperimentStatus | None:
        stored = self._store.get_run(run_id, user_id)
        if stored is None:
            return None
        return ExperimentStatus(stored.run_id, stored.status, stored.result)

    def record_evidence(
        self,
        user_id: str,
        proposal_id: str,
        manifest_hash: str,
        evidence: dict[str, object],
    ) -> str:
        evidence_id = uuid4().hex
        self._store.create_evidence(evidence_id, user_id, proposal_id, manifest_hash, evidence)
        return evidence_id

    def add_candidate(
        self,
        user_id: str,
        plan_id: str,
        patch_hash: str,
        candidate: dict[str, object],
    ) -> str:
        candidate_id = uuid4().hex
        self._store.create_candidate(candidate_id, user_id, plan_id, patch_hash, candidate)
        return candidate_id

    def request_approval(
        self,
        user_id: str,
        operation: str,
        binding: dict[str, object],
        *,
        expires_after: timedelta = timedelta(minutes=10),
    ) -> tuple[str, str, str]:
        if operation not in _EFFECT_OPERATIONS:
            raise ValueError("unsupported approval operation")
        if not binding:
            raise ValueError("approval binding is required")
        approval_id = uuid4().hex
        token = self._store.create_approval(
            approval_id, user_id, operation, binding, expires_after
        )
        from .models import canonical_hash

        return approval_id, token, canonical_hash(binding)

    def consume_approval(
        self, user_id: str, token: str, operation: str, binding: dict[str, object]
    ) -> str:
        if operation not in _EFFECT_OPERATIONS:
            raise ValueError("unsupported approval operation")
        return self._store.consume_approval(user_id, token, operation, binding)

    def mark_reconciliation(
        self, user_id: str, run_id: str, reason_code: str, payload: dict[str, object]
    ) -> None:
        self._store.mark_reconciliation(run_id, user_id, reason_code, payload)

    def build_skill_request(
        self,
        *,
        user_id: str,
        run_id: str,
        plan_id: str,
        operation: str,
        interactive: bool,
    ) -> SkillExecutionRequest:
        if operation not in {"read_plan", "run"}:
            raise ValueError("unsupported experiment operation")
        capability_id = PLAN_READ_ID if operation == "read_plan" else RUN_ID
        arguments = {"plan_id": plan_id} if operation == "read_plan" else {"run_id": run_id}
        return SkillExecutionRequest(
            skill_run_id=uuid4().hex,
            run_id=run_id,
            user_id=user_id,
            skill_id=SKILL_ID,
            skill_version=SKILL_VERSION,
            input={"operation": operation},
            planned_steps=(SkillStep("operation", capability_id, VERSION, arguments),),
            environment=ExecutionEnvironment.INTERACTIVE
            if interactive
            else ExecutionEnvironment.HEADLESS,
            interactive=interactive,
            allowed_capability_ids=(capability_id,),
            created_at=datetime.now(UTC),
        )
