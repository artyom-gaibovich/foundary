"""Предложение направления с явной базовой редакцией и разрешёнными изменениями."""

from dataclasses import dataclass
from itertools import combinations
import json

from foundary.common import ApplicationError, canonical, require_uuid
from foundary.runs.domain.snapshot import safe_context
from foundary.settings.domain.rules import (
    GENERAL_RULES, IT_RULES, SYSTEM_RULES, RuleLayer, check, record, resolve, text_value,
)
from foundary.settings.domain.workspace import prepare, validate_inheritance

OPERATION_KIND = "profession_design"
STAGE_KIND = "profession_proposal"
INTERVIEW_CONTRACT = "profession-design:1.0"
CHANGE_FIELDS = {"definition": "structure", "rules": "rules", "examples": "examples",
                 "dictionary": "dictionary", "parent_id": "parent_id"}
UUID_SCHEMA = {"type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"}
INTERVIEW_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["message", "proposal"],
    "properties": {
        "message": {"type": "string", "minLength": 1, "maxLength": 20000},
        "proposal": {"anyOf": [
            {"type": "null"},
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["expected_revision_id", "changes"],
                "properties": {
                    "expected_revision_id": {"anyOf": [UUID_SCHEMA, {"type": "null"}]},
                    "changes": {
                        "type": "object",
                        "minProperties": 1,
                        "additionalProperties": False,
                        "properties": {
                            "definition": {"type": "object"},
                            "rules": {"type": "array", "maxItems": 256, "items": {"type": "object"}},
                            "examples": {"type": "array", "maxItems": 8, "items": {"type": "object"}},
                            "dictionary": {"type": "array", "maxItems": 256, "items": {"type": "object"}},
                            "parent_id": {"anyOf": [UUID_SCHEMA, {"type": "null"}]},
                        },
                    },
                },
            },
        ]},
    },
}


def require_base(base, actual):
    if base != actual:
        raise ApplicationError("REVISION_CONFLICT", "Черновик изменился. Запросите предложение для новой редакции.", 409,
                               details=({"path": "expected_revision_id", "reason": actual or "Черновик ещё не сохранён."},))


@dataclass(frozen=True)
class DesignProposal:
    expected_revision_id: str | None
    changes_json: str

    def __post_init__(self):
        if self.expected_revision_id is not None:
            require_uuid(self.expected_revision_id)
        changes = json.loads(self.changes_json)
        record(changes, CHANGE_FIELDS, (), "proposal.changes")
        check(bool(changes), "proposal.changes", "Укажите хотя бы одну часть настроек.")

    def candidate(self, definition_id, current):
        actual = str(current["revision_id"]) if current else None
        require_base(self.expected_revision_id, actual)
        changes = {CHANGE_FIELDS[key]: value for key, value in json.loads(self.changes_json).items()}
        previous = current["body"] if current else {}
        body = {**previous, **changes}
        safe_context(body)
        # При сравнении идентификаторы задаёт приложение, как и при записи новой редакции.
        prepared, key = prepare("profession", body, definition_id, actual or definition_id)
        check(not previous or previous["structure"]["profession_key"] == key,
              "body.structure.profession_key", "Код сохранённого направления неизменяем.")
        check(prepared != previous, "proposal.changes", "Предложение совпадает с текущим черновиком.")
        return prepared


def read_proposal(value):
    record(value, ("expected_revision_id", "changes"), ("expected_revision_id", "changes"), "proposal")
    return DesignProposal(value["expected_revision_id"], canonical(value["changes"]))


def settings_layers(body, definition_id, active):
    parents = {str(entry["definition_id"]): entry for entry in active if entry["kind"] == "profession"}
    validate_inheritance({identity: entry["body"]["parent_id"] for identity, entry in parents.items()},
                         definition_id, body["parent_id"])
    layers = []
    parent_id = body["parent_id"]
    while parent_id:
        entry = parents[parent_id]
        parent = entry["body"]
        layers.append(RuleLayer(parent["structure"]["label"], parent["rules"], "parent", str(entry["revision_id"])))
        parent_id = parent["parent_id"]
    layers.reverse()
    layers.append(RuleLayer(body["structure"]["label"], body["rules"], "profession"))
    for entry in active:
        if entry["kind"] == "rule_pack":
            pack = entry["body"]
            layers.append(RuleLayer(pack["label"], pack["rules"], pack["placement"], str(entry["revision_id"])))
    return layers


def matching_context(base, *rules):
    context = dict(base)
    for key in {key for rule in rules for key in rule["scope"]}:
        if key in base:
            if any(key in rule["scope"] and "*" not in rule["scope"][key] and base[key] not in rule["scope"][key]
                   for rule in rules):
                return None
            continue
        scopes = [set(rule["scope"][key]) for rule in rules if key in rule["scope"] and "*" not in rule["scope"][key]]
        allowed = set.intersection(*scopes) if scopes else {"__any__"}
        if not allowed:
            return None
        context[key] = min(allowed)
    return context


def may_conflict(first, second):
    return (first["rule_id"] == second["rule_id"] or first["revision_id"] == second["revision_id"]
            or first["rule_id"] in second.get("conflicts_with", ())
            or second["rule_id"] in first.get("conflicts_with", ())
            or first["check_method"] != "deterministic" and second["check_method"] != "deterministic")


def covers_scope(previous, current, base):
    for dimension, allowed in previous["scope"].items():
        if allowed == ["*"]:
            continue
        current_values = [base[dimension]] if dimension in base else current["scope"].get(dimension)
        if current_values is None or not set(current_values) <= set(allowed):
            return False
    return True


def check_design(body, definition_id, active, reviewed=None):
    layers = settings_layers(body, definition_id, active)
    current = body["structure"]["profession_key"]
    rules = [rule for rule in (*SYSTEM_RULES, *IT_RULES, *GENERAL_RULES,
                              *(rule for layer in layers for rule in layer.rules)) if rule["active"]]
    by_revision = {rule["revision_id"]: rule for rule in rules}
    pairs = [(first, second) for first, second in combinations(rules, 2) if may_conflict(first, second)]
    findings = {}
    for mode in ("niche", "point"):
        base = {"mode": mode, "profession": current}
        contexts = {canonical(base)}
        for rule in rules:
            previous = by_revision.get(rule.get("overrides_revision_id"))
            if previous and matching_context(base, rule) and not covers_scope(previous, rule, base):
                reason = "Исходная редакция не действует во всей области переопределения."
                revision_ids = sorted([previous["revision_id"], rule["revision_id"]])
                findings["RULE_CONFLICT", reason, tuple(revision_ids)] = {
                    "code": "RULE_CONFLICT", "reason": reason, "revision_ids": revision_ids,
                    "rule_ids": [rule["rule_id"]],
                }
        for group in [*((rule,) for rule in rules), *pairs]:
            context = matching_context(base, *group)
            if context is not None:
                contexts.add(canonical(context))
        for context_json in sorted(contexts):
            result = resolve(json.loads(context_json), layers, "balance", "honest" if mode == "point" else None, [], reviewed or {})
            for finding in result["conflicts"]:
                if finding["code"] == "NEEDS_CONTEXT":
                    continue
                revision_ids = tuple(sorted({entry["rule"]["revision_id"] for entry in finding["rules"]}))
                key = finding["code"], finding["reason"], revision_ids
                findings[key] = {
                    "code": finding["code"], "reason": finding["reason"], "revision_ids": list(revision_ids),
                    "rule_ids": [entry["rule"]["rule_id"] for entry in finding["rules"]],
                }
    return {
        "examples_checked": len(body["examples"]),
        "methods": [{"rule_id": rule["rule_id"], "method": rule["check_method"]} for rule in body["rules"]],
        "findings": list(findings.values()),
        "can_apply": not findings,
    }


def require_checked(report):
    if not report["can_apply"]:
        raise ApplicationError("DESIGN_CHECK_FAILED", "Проверка выявила противоречия или требует смыслового решения.",
                               details=tuple({"path": ", ".join(item["rule_ids"]), "reason": item["reason"]}
                                             for item in report["findings"]))


def check_interview_message(payload):
    text_value(payload["message"], "message", 20000)
    check("\x00" not in payload["message"], "message", "Реплика содержит неподдержанный символ.")
