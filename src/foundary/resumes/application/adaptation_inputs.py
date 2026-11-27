"""Подготовка неизменяемых входов управляемой адаптации."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from importlib.resources import files
import json
from typing import Protocol

from foundary.common import ApplicationError, require_uuid
from foundary.resumes.domain.adaptation_plan import OPERATION_KIND
from foundary.resumes.domain.validation import validate_document
from foundary.runs.domain.snapshot import RunSnapshot, create_snapshot


RESPONSE_SCHEMA = "resume-proposal/1.0"


def source_review_blocked():
    return ApplicationError("SOURCE_REVIEW_BLOCKED", "Выберите принятую исходную версию с пройденной входной проверкой.", 409)


@dataclass(frozen=True)
class AdaptationSelection:
    source_version_id: str
    demand_snapshot_id: str
    connection_id: str
    profile: str = "balance"
    profile_id: str | None = None
    policy: str | None = None
    role: str | None = None
    grade: str | None = None
    specialization: str | None = None
    platform: str | None = None
    one_off_json: str = "[]"
    semantic_reviews_json: str = "[]"
    evidence_json: str = "[]"


@dataclass(frozen=True)
class AdaptationInputs:
    source_document: dict
    source_checksum: str
    source_review: dict | None
    source_files: list[dict]
    definition: dict
    settings: list[dict]
    demand: dict
    executor: dict
    source_head: str
    demand_head: int
    workspace: dict


class AdaptationInputReader(Protocol):
    def read(self, selection: AdaptationSelection) -> AdaptationInputs: ...


class AdaptationRules(Protocol):
    def resolve(self, settings: list[dict], profession_id: str, context: dict,
                selection: AdaptationSelection, operation_id: str) -> dict: ...


@dataclass(frozen=True)
class PrepareAdaptationInputs:
    selection: AdaptationSelection
    operation_id: str
    snapshot_id: str
    actor: str
    reason: str


def target_role(selection, document, definition, demand, source_target):
    if selection.role is not None:
        return selection.role
    if demand["mode"] == "point":
        title = demand["vacancies"][0]["title"]
        if title:
            return title
    if source_target:
        return source_target
    path = definition["bindings"].get("target_role", "desired_position.title")
    entity_type, field = path.split(".", 1)
    return next((entity["values"][field] for entity in document["entities"]
                 if entity["type"] == entity_type and entity["values"].get(field)), None)


def applied_settings(settings, profession_id, profile_id):
    by_id = {str(item["definition_id"]): item for item in settings}
    profession_ids = set()
    while profession_id:
        profession_ids.add(profession_id)
        profession_id = by_id[profession_id]["body"]["parent_id"]
    selected_ids = profession_ids | {profile_id}
    return [{"definition_id": str(item["definition_id"]), "revision_id": str(item["revision_id"]),
             "kind": item["kind"], "body": item["body"]} for item in settings
            if item["kind"] == "rule_pack" or str(item["definition_id"]) in selected_ids]


class PrepareAdaptationInputsUseCase:
    def __init__(self, reader: AdaptationInputReader, rules: AdaptationRules):
        self.reader, self.rules = reader, rules

    def execute(self, value: PrepareAdaptationInputs) -> RunSnapshot:
        selection = value.selection
        for identifier in (selection.source_version_id, selection.demand_snapshot_id, selection.connection_id):
            require_uuid(identifier)
        if selection.profile_id is not None:
            require_uuid(selection.profile_id)
        inputs = self.reader.read(selection)
        return freeze_inputs(value, inputs, self.rules)


def freeze_inputs(value, inputs, rules):
    selection = value.selection
    review = inputs.source_review
    if not review or review["gate"] not in {"pass", "weak"} or (
        review["gate"] == "weak" and not review["acknowledged_weak"]
    ):
        raise source_review_blocked()
    validate_document(inputs.definition, inputs.source_document)
    mode = inputs.demand["mode"]
    context = {
        "mode": mode, "stage": "adaptation",
        "role": target_role(selection, inputs.source_document, inputs.definition, inputs.demand, review.get("source_target")),
        "grade": selection.grade, "specialization": selection.specialization, "platform": selection.platform,
    }
    profession_id = inputs.definition["definition_id"]
    resolution = rules.resolve(inputs.settings, profession_id, context, selection, value.operation_id)
    if not resolution["can_start"]:
        raise ApplicationError("RULE_CONFLICT", "Разрешите противоречия правил перед запуском адаптации.",
                               details=tuple(resolution["conflicts"]))
    body = {
        "format_version": "1.0", "operation_kind": OPERATION_KIND,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_document": inputs.source_document, "source_files": inputs.source_files,
        "definition": inputs.definition, "effective_rules": resolution, "policy": selection.policy,
        "profile": resolution["profile"], "demand": inputs.demand,
        "executor": {**inputs.executor, "prompt_version": OPERATION_KIND + "/1.0",
                     "methodology_version": "admin-contracts/1.0", "algorithm_version": "resume-planning/1.0",
                     "response_schema_version": RESPONSE_SCHEMA},
        "response_schema_version": RESPONSE_SCHEMA,
        "adaptation": {
            "source_checksum": inputs.source_checksum, "source_review": review,
            "target": resolution["context"],
            "settings": applied_settings(inputs.settings, profession_id, selection.profile_id),
            "selection": asdict(selection), "workspace": inputs.workspace,
            "source_head": inputs.source_head, "demand_head": inputs.demand_head,
            "lexicon": json.loads(files("foundary.resumes.domain").joinpath("adaptation_lexicon.json").read_text(encoding="utf-8")),
        },
    }
    return create_snapshot(value.snapshot_id, value.operation_id, body, value.actor, value.reason,
                           managed_executor=True)
