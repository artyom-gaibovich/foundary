"""Предметное сохранение, проверка и чтение профессиональных настроек."""

from dataclasses import dataclass
from typing import Protocol
import json

from foundary.common import ApplicationError, Audit, canonical, checksum, new_id, require_uuid, view_json
from foundary.settings.domain.revision import SettingsRevision, WorkspaceUpdate, WorkspaceWriteRepository
from foundary.settings.domain.rules import DIMENSIONS, PROFILES, RuleLayer, check, record, resolve, strings, text_value, validate_rule, validate_rules
from foundary.settings.domain.workspace import prepare


class WorkspaceReader(Protocol):
    def catalog(self) -> list[dict]: ...
    def workspace(self, definition_id: str) -> dict: ...
    def entries(self, definition_id: str) -> list[dict]: ...
    def active_workspaces(self) -> list[dict]: ...
    def entry(self, definition_id: str, revision_id: str) -> dict: ...


@dataclass(frozen=True)
class EditSettingsInput:
    definition_id: str
    kind: str
    stage: str
    expected_revision_id: str | None
    body_json: str
    actor: str
    reason: str
    restored_from: str | None = None


class EditSettingsUseCase:
    def __init__(self, reader: WorkspaceReader, writer: WorkspaceWriteRepository):
        self.reader = reader
        self.writer = writer

    def execute(self, value: EditSettingsInput) -> str:
        require_uuid(value.definition_id)
        if value.expected_revision_id:
            require_uuid(value.expected_revision_id)
        check(value.stage in ("draft", "active"), "stage", "Выберите черновик или утверждение.")
        body_json = value.body_json
        if value.restored_from:
            original = self.reader.entry(value.definition_id, value.restored_from)
            check(original["kind"] == value.kind and value.stage == "active", "restored_from", "Восстановление создаёт активную редакцию того же вида.")
            body_json = view_json(original["body"])
        revision_id = new_id()
        body, key = prepare(value.kind, json.loads(body_json), value.definition_id, revision_id)
        revision = SettingsRevision(revision_id, value.definition_id, value.kind, canonical(body), checksum(body),
                                    Audit(value.actor, value.reason), value.restored_from)
        return view_json(self.writer.save(WorkspaceUpdate(revision, key, value.expected_revision_id, value.stage)))


@dataclass(frozen=True)
class SettingsQuery:
    definition_id: str | None = None
    history: bool = False


class QuerySettingsUseCase:
    def __init__(self, reader: WorkspaceReader):
        self.reader = reader

    def execute(self, value: SettingsQuery) -> str:
        if value.definition_id is None:
            return view_json({"workspaces": self.reader.catalog()})
        if value.history:
            return view_json({"revisions": self.reader.entries(value.definition_id)})
        return view_json(self.reader.workspace(value.definition_id))


@dataclass(frozen=True)
class CheckSettingsInput:
    definition_id: str
    kind: str
    body_json: str


class CheckSettingsUseCase:
    def execute(self, value: CheckSettingsInput) -> str:
        require_uuid(value.definition_id)
        body, _ = prepare(value.kind, json.loads(value.body_json), value.definition_id, new_id())
        examples = len(body.get("examples", []))
        return canonical({"valid": True, "examples_checked": examples})


@dataclass(frozen=True)
class ResolveInput:
    profession_id: str | None
    profile_id: str | None
    profile: str
    policy: str | None
    context_json: str
    gap: tuple[str, ...]
    one_off_json: str
    operation_id: str | None
    semantic_reviews_json: str


def active_entry(workspaces, definition_id, kind, path):
    entry = workspaces.get(definition_id)
    check(entry and entry["kind"] == kind, path, "Рабочая область не найдена или ещё не утверждена.")
    return entry


def operation_rules(raw, operation_id):
    values = json.loads(raw)
    validate_rules(values, "one_off")
    if values:
        check(bool(operation_id), "operation_id", "Укажите операцию для разовых правок.")
        require_uuid(operation_id)
    return values


def review_pairs(raw):
    reviews = json.loads(raw)
    check(isinstance(reviews, list) and len(reviews) <= 256, "semantic_reviews", "Допустимо до 256 решений.")
    result = {}
    for index, review in enumerate(reviews):
        path = f"semantic_reviews.{index}"
        record(review, ("revision_ids", "reason"), ("revision_ids", "reason"), path)
        strings(review["revision_ids"], path + ".revision_ids", limit=2)
        check(len(review["revision_ids"]) == 2, path + ".revision_ids", "Укажите две разные редакции.")
        text_value(review["reason"], path + ".reason", 2000)
        pair = frozenset(review["revision_ids"])
        check(pair not in result, path, "Решение по этой паре уже есть.")
        result[pair] = review["reason"]
    return result


class ResolveSettingsUseCase:
    def __init__(self, reader: WorkspaceReader):
        self.reader = reader

    def execute(self, value: ResolveInput) -> str:
        context = json.loads(value.context_json)
        record(context, DIMENSIONS, ("mode",), "context")
        for key, dimension in context.items():
            if dimension is not None:
                text_value(dimension, f"context.{key}", 200)
        one_off = operation_rules(value.one_off_json, value.operation_id)
        strings(list(value.gap), "gap", limit=500)
        reviewed = review_pairs(value.semantic_reviews_json)
        entries = self.reader.active_workspaces()
        workspaces = {str(entry["definition_id"]): entry for entry in entries}
        layers = []

        def add(entry, kind):
            body = entry["body"]
            title = body["structure"]["label"] if kind in ("parent", "profession") else body["label"]
            layers.append(RuleLayer(title, body["rules"], kind, str(entry["revision_id"])))

        for entry in entries:
            if entry["kind"] == "rule_pack" and entry["body"]["placement"] == "general":
                add(entry, "general")
        if value.profession_id:
            selected = active_entry(workspaces, value.profession_id, "profession", "profession_id")
            profession = selected["body"]["structure"]["profession_key"]
            check(context.get("profession") in (None, profession), "context.profession", "Контекст относится к другому направлению.")
            context["profession"] = profession
            parent_id = selected["body"]["parent_id"]
            parents = []
            seen = {value.profession_id}
            while parent_id:
                check(len(parents) < 4 and parent_id not in seen, "profession_id", "Наследование содержит цикл или больше четырёх родителей.")
                parent = active_entry(workspaces, parent_id, "profession", "profession_id")
                parents.append(parent)
                seen.add(parent_id)
                parent_id = parent["body"]["parent_id"]
            for parent in reversed(parents):
                add(parent, "parent")
            add(selected, "profession")
        for entry in entries:
            if entry["kind"] == "rule_pack" and entry["body"]["placement"] == "platform":
                add(entry, "platform")
        profile = value.profile
        if value.profile_id:
            selected = active_entry(workspaces, value.profile_id, "profile", "profile_id")
            profile = selected["body"]["preset"]
            add(selected, "profile")
        check(profile in PROFILES, "profile", "Выберите профиль подачи.")
        temporary = RuleLayer("Разовая правка операции", one_off, "one_off", value.operation_id)
        result = resolve(context, layers, profile, value.policy, list(value.gap), reviewed, temporary)
        return canonical(result)


@dataclass(frozen=True)
class ReuseRuleInput:
    definition_id: str
    expected_revision_id: str
    operation_id: str
    rule_json: str
    actor: str
    reason: str


class ReuseRuleUseCase:
    def __init__(self, reader: WorkspaceReader, edit: EditSettingsUseCase):
        self.reader = reader
        self.edit = edit

    def execute(self, value: ReuseRuleInput) -> str:
        require_uuid(value.operation_id)
        target = self.reader.workspace(value.definition_id)
        kind = target["kind"]
        check(kind in ("profession", "profile"), "definition_id", "Выберите направление или профиль.")
        latest = target["latest"]
        if str(latest["revision_id"]) != value.expected_revision_id:
            raise ApplicationError("REVISION_CONFLICT", "Настройки изменились. Перечитайте редакцию перед сохранением.", 409)
        rule = json.loads(value.rule_json)
        validate_rule(rule, "rule")
        body = latest["body"]
        rule["revision_id"] = new_id()
        rule["provenance"] = "Перенесено из операции " + value.operation_id
        body["rules"].append(rule)
        # Постоянное изменение сохраняется в историю выбранного объекта как черновик.
        return self.edit.execute(EditSettingsInput(value.definition_id, kind, "draft", value.expected_revision_id,
                                                   canonical(body), value.actor, value.reason))
