"""Подготовка плана и применение решения к зафиксированным входам."""

from dataclasses import dataclass, replace
import json
from typing import Protocol

from foundary.common import ApplicationError, Audit, canonical, checksum, new_id
from foundary.resumes.application.adaptation_inputs import (
    OPERATION_KIND, AdaptationSelection, PrepareAdaptationInputs, PrepareAdaptationInputsUseCase,
)
from foundary.resumes.domain.adaptation_generation import FIELD_EDITS
from foundary.resumes.domain.adaptation_plan import assess_terms, make_plan
from foundary.runs.domain.execution import OperationDefinition, StageDefinition, prepare_operation
from foundary.runs.domain.snapshot import RunArtifact, RunSnapshot, create_artifact
from foundary.settings.domain.rules import JOB_TITLES_RULE


GENERATION_KIND = "resume_proposal"
GENERATION_INSTRUCTIONS = (
    "Верни edits только для изменённых полей из input.editable_fields. Для каждого изменения укажи entity_id, field, "
    "полное новое значение value и причину reason. Приложение само соберёт документ по утверждённому плану. "
    "Перепиши доступное саммари под input.plan.target_role. Начни с подтверждённого опыта по роли. "
    "Если план содержит experience_focus, в саммари оставь серверный вклад и релевантные технологии. "
    "В полях purpose=role_focus кратко опиши назначение проекта и подтверждённую серверную работу. "
    "Не приписывай Go проекту, в котором он не использовался. Убери подробности реализации фронтенда. "
    "Сохрани фактические числа каждого поля и точную связь технологий с проектами. "
    "Не используй заголовок, формулировки должностей или добавленные навыки как подтверждение опыта. "
    "Термины из excluded_terms можно сохранить, если они уже есть в исходном значении поля. "
    "Для поля со списком сохрани исходные пункты и добавляй только термины из approved_terms. "
    "В соседние поля эти термины не переноси. Список навыков уже применён. "
    "В findings оцени применимые смысловые правила, указав rule_id, status (pass, weak или fail) и message. "
    "Применяй указания profile_guidance и ограничения effective_rules."
)


class AdaptationPlanWriter(Protocol):
    def save(self, snapshot: RunSnapshot, plan: RunArtifact, operation: OperationDefinition) -> None: ...


@dataclass(frozen=True)
class PrepareAdaptationPlan:
    selection: AdaptationSelection
    reason: str


def with_job_titles(selection, titles):
    rules = [rule for rule in json.loads(selection.one_off_json) if rule["rule_id"] != JOB_TITLES_RULE]
    rules.append({
        "rule_id": JOB_TITLES_RULE, "revision_id": new_id(), "scope": {"mode": ["point"]},
        "statement": "Применить выбранные оператором формулировки должностей из плана Overreach.",
        "purpose": "Зафиксировать список замен должностей для этой адаптации.", "severity": "required",
        "check_method": "deterministic", "detector": "fact_preservation", "parameters": {"titles": titles},
        "override_policy": "editable", "provenance": "Оператор", "examples": [], "active": True,
    })
    return replace(selection, one_off_json=canonical(rules))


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
        plan = make_plan(plan_id, snapshot_id, snapshot.checksum, body, assessed, locations, new_id,
                         operation_id=operation_id)
        stage = StageDefinition(GENERATION_KIND, "Подготовка адаптированного резюме", canonical({
            "contract": OPERATION_KIND, "plan": plan, "instructions": GENERATION_INSTRUCTIONS,
            "output": FIELD_EDITS,
        }), "resume", approval_required=True)
        artifact = create_artifact(plan_id, snapshot_id, "plan", plan, audit.actor, audit.reason)
        operation = prepare_operation(operation_id, snapshot_id, snapshot.checksum, OPERATION_KIND,
                                      operation_id, (stage,), audit)
        self.plans.save(snapshot, artifact, operation)
        return operation_id
