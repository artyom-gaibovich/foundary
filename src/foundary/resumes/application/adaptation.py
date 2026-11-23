"""Подготовка плана и применение решения к зафиксированным входам."""

from dataclasses import dataclass
import json
from typing import Protocol

from foundary.common import ApplicationError, Audit, canonical, checksum, new_id
from foundary.resumes.application.adaptation_inputs import (
    OPERATION_KIND, AdaptationSelection, PrepareAdaptationInputs, PrepareAdaptationInputsUseCase,
)
from foundary.resumes.domain.adaptation_plan import assess_terms, make_plan
from foundary.runs.domain.execution import OperationDefinition, StageDefinition, prepare_operation
from foundary.runs.domain.snapshot import RunArtifact, RunSnapshot, create_artifact


GENERATION_KIND = "resume_proposal"
GENERATION_INSTRUCTIONS = (
    "Перепиши input.plan.generation_document по утверждённому input.plan. Верни полный document в переданной структуре, сохрани идентификаторы, "
    "источники, организацию разделов, компании, должности, даты и состав мест работы и проектов. "
    "Первый канал уже применён к списку навыков. Сохрани этот список. Второй канал относится к указанным полям опыта. "
    "Не переноси кандидатов на добор в документ. Дополнения вводи только из inject в указанный элемент. "
    "Changes перечисляет entity_id, field и reason, findings перечисляет rule_id, status и message. "
    "Применяй указания profile_guidance и ограничения effective_rules."
)


class AdaptationPlanWriter(Protocol):
    def save(self, snapshot: RunSnapshot, plan: RunArtifact, operation: OperationDefinition) -> None: ...


@dataclass(frozen=True)
class PrepareAdaptationPlan:
    selection: AdaptationSelection
    reason: str


def fingerprint(body):
    return checksum({key: value for key, value in body.items() if key != "generated_at"})


class PrepareAdaptationPlanUseCase:
    def __init__(self, inputs: PrepareAdaptationInputsUseCase, plans: AdaptationPlanWriter):
        self.inputs = inputs
        self.plans = plans

    def execute(self, value: PrepareAdaptationPlan) -> str:
        audit = Audit("local_operator", value.reason)
        operation_id, snapshot_id, plan_id = new_id(), new_id(), new_id()
        snapshot = self.inputs.execute(PrepareAdaptationInputs(
            value.selection, operation_id, snapshot_id, audit.actor, audit.reason,
        ))
        body = json.loads(snapshot.body_json)
        assessed, locations = assess_terms(body["source_document"], body["definition"], body["demand"],
                                          body["adaptation"]["lexicon"], json.loads(value.selection.evidence_json))
        if not assessed:
            raise ApplicationError("DEMAND_EMPTY", "В снимке спроса нет отобранных терминов для адаптации.")
        plan = make_plan(plan_id, snapshot_id, snapshot.checksum, body, assessed, locations, new_id)
        stage = StageDefinition(GENERATION_KIND, "Подготовка адаптированного резюме", canonical({
            "contract": OPERATION_KIND, "plan": plan, "instructions": GENERATION_INSTRUCTIONS,
        }), "resume", approval_required=True)
        artifact = create_artifact(plan_id, snapshot_id, "plan", plan, audit.actor, audit.reason)
        operation = prepare_operation(operation_id, snapshot_id, snapshot.checksum, OPERATION_KIND,
                                      operation_id, (stage,), audit)
        self.plans.save(snapshot, artifact, operation)
        return operation_id
