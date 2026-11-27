"""Отдельные операции точечной доработки и полной регенерации."""

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

from foundary.common import ApplicationError, Audit, canonical, checksum, new_id, require_uuid
from foundary.resumes.application.adaptation import GENERATION_KIND, PrepareAdaptationPlan, PrepareAdaptationPlanUseCase
from foundary.resumes.application.adaptation_inputs import AdaptationSelection
from foundary.resumes.domain.adaptation_plan import OPERATION_KIND, locations
from foundary.resumes.domain.validation import validate_document
from foundary.runs.domain.execution import StageDefinition, prepare_operation
from foundary.runs.domain.snapshot import create_artifact, create_snapshot


class AdaptationResults(Protocol):
    def base(self, operation_id: str, expected_revision: int) -> dict: ...


class RefinementWriter(Protocol):
    def save(self, snapshot, artifact, operation, manual_result: str | None = None) -> None: ...


@dataclass(frozen=True)
class RefineInput:
    operation_id: str
    expected_revision: int
    entity_id: str
    field: str
    method: str
    reason: str
    value: str | tuple[str, ...] | None = None


@dataclass(frozen=True)
class RegenerateInput:
    operation_id: str
    expected_revision: int
    reason: str


class RefineAdaptationUseCase:
    def __init__(self, results: AdaptationResults, plans: RefinementWriter):
        self.results, self.plans = results, plans

    def execute(self, value: RefineInput) -> str:
        require_uuid(value.entity_id)
        audit = Audit("local_operator", value.reason)
        base = self.results.base(value.operation_id, value.expected_revision)
        document, body, original_plan = base["document"], base["snapshot"], base["plan"]
        if document is None:
            raise ApplicationError("REFINEMENT_RESULT_REQUIRED", "Для точечной правки нужен результат генерации.", 409)
        definition = body["definition"]
        validate_document(definition, document)
        location = next((item for item in locations(document, definition)
                         if (item["entity_id"], item["field"]) == (value.entity_id, value.field)), None)
        if not location or not (location["writable"] or location["skill"] or
                                definition["bindings"].get("summary") == f"{location['entity_type']}.{value.field}"):
            raise ApplicationError("REFINEMENT_TARGET_INVALID", "Выберите доступное для изменения поле резюме.")
        if value.method not in {"agent", "manual"} or (value.method == "manual") != (value.value is not None):
            raise ApplicationError("REFINEMENT_INPUT_INVALID", "Укажите способ работы и значение для ручной правки.")

        operation_id, snapshot_id, plan_id = new_id(), new_id(), new_id()
        manual = value.method == "manual"
        refinement = {"method": value.method, "entity_id": value.entity_id, "field": value.field,
                      "base_operation_id": value.operation_id, "base_result_id": base["result_id"],
                      "base_revision": value.expected_revision, "reason": value.reason}
        previous = body["adaptation"]
        executor = body["executor"]
        if manual:
            executor = {"kind": "manual", "adapter_type": "local_operator", "connection_id": None,
                        "model": "Ручная правка", "parameters": {}}
        elif previous.get("refinement", {}).get("method") == "manual":
            executor = previous["generation_executor"]
        body = {**body, "source_document": document, "generated_at": datetime.now(timezone.utc).isoformat(),
                "executor": executor, "adaptation": {**previous, "refinement": refinement,
                    "workspace": base["workspace"], "source_checksum": checksum(document), "generation_executor": previous.get("generation_executor", body["executor"])}}
        snapshot = create_snapshot(snapshot_id, operation_id, body, audit.actor, audit.reason, managed_executor=not manual)
        plan = {**original_plan, "plan_id": plan_id, "snapshot_id": snapshot_id, "snapshot_hash": snapshot.checksum,
                "base_version_id": document["version_id"], "generation_document": document,
                "base_plan_id": original_plan["plan_id"], "refinement": refinement,
                "prior_additions": base["additions"]}
        plan.pop("approval_hash")
        for channel in ("channel1_skills", "channel2_terms", "inject"):
            plan[channel] = [item for item in plan[channel] if item["target_entity_id"] == value.entity_id
                             and item["target_field"] == value.field]
        plan["approval_hash"] = checksum({"snapshot_hash": snapshot.checksum, "plan_body": plan})
        artifact = create_artifact(plan_id, snapshot_id, "plan", plan, audit.actor, audit.reason)
        stage = StageDefinition(GENERATION_KIND, "Точечная доработка", canonical({
            "contract": OPERATION_KIND, "plan": plan,
            "instructions": "Измени только поле input.plan.refinement.field элемента input.plan.refinement.entity_id, "
                            "сохрани весь остальной документ. Выполни просьбу из refinement.reason без новых фактов. "
                            "Верни полный document, changes с причинами и findings по применимым смысловым правилам.",
        }), "resume", approval_required=not manual)
        operation = prepare_operation(operation_id, snapshot_id, snapshot.checksum, OPERATION_KIND,
                                      operation_id, (stage,), audit)
        result = None
        if manual:
            revised = deepcopy(document)
            entity = next(item for item in revised["entities"] if item["id"] == value.entity_id)
            raw = list(value.value) if isinstance(value.value, tuple) else value.value
            if entity["values"].get(value.field) == raw:
                raise ApplicationError("REFINEMENT_INPUT_INVALID", "Внесите изменение в выбранное поле.")
            entity["values"][value.field] = raw
            validate_document(definition, revised)
            result = canonical({"kind": GENERATION_KIND, "warnings": [],
                                "payload": {"document": revised, "changes": [], "findings": []}})
        self.plans.save(snapshot, artifact, operation, result)
        return operation_id


class RegenerateAdaptationUseCase:
    def __init__(self, results: AdaptationResults, prepare: PrepareAdaptationPlanUseCase):
        self.results, self.prepare = results, prepare

    def execute(self, value: RegenerateInput) -> str:
        base = self.results.base(value.operation_id, value.expected_revision)
        selection = AdaptationSelection(**base["snapshot"]["adaptation"]["selection"])
        return self.prepare.execute(PrepareAdaptationPlan(selection, value.reason))
