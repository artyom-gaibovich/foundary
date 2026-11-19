"""Проекция перенесённой структуры и правил для явного принятия оператором."""

from collections import defaultdict
from typing import Protocol

from foundary.common import ApplicationError, view_json
from foundary.settings.domain.rules import DETECTORS, validate_rule

APPLICABILITY = {
    "rules.rule_applies_role": ("role", "role"),
    "rules.rule_applies_platform": ("platform", "platform"),
    "rules.rule_applies_seniority": ("grade", "seniority"),
    "rules.rule_applies_section": ("section", "section"),
}
SOURCE_TABLES = (
    "rules.rule", "rules.category", "rules.role", "rules.role_pack",
    "rules.role_pack_stack", "rules.role_pack_archetype", "rules.role_pack_specific",
    "rules.role_pack_red_flag", "rules.role_pack_about_example", "rules.changelog", *APPLICABILITY,
)


class ImportedSettingsReader(Protocol):
    def imported(self, tables: tuple[str, ...]) -> tuple[list[dict], list[dict]]: ...


class ReadImportedSettingsUseCase:
    def __init__(self, reader: ImportedSettingsReader):
        self.reader = reader

    def execute(self) -> str:
        structures, rows = self.reader.imported(SOURCE_TABLES)
        groups = defaultdict(list)
        scopes = defaultdict(lambda: defaultdict(list))
        for row in rows:
            table = row["source_table"]
            source = row["source_body"]
            groups[table].append((str(row["target_id"]), source))
            if table in APPLICABILITY:
                dimension, field = APPLICABILITY[table]
                scopes[source["rule_id"]][dimension].append(source[field])
        categories = {category["id"]: category for _, category in groups["rules.category"]}
        rules = []
        for target_id, source in groups["rules.rule"]:
            code = source["id"]
            category = categories.get(source["category_id"], {})
            scope = {dimension: sorted(set(values)) for dimension, values in scopes[code].items()}
            if scope.get("role") == ["_general"]:
                del scope["role"]
            elif not category.get("role_agnostic"):
                scope["profession"] = ["it"]
            detector, method = source["detector"], source["check_method"]
            rule = {
                "rule_id": code, "revision_id": target_id, "statement": source["statement"],
                "purpose": source["rationale"] or category.get("purpose") or category.get("name") or "Перенесённое правило",
                "severity": "required" if source["severity"] in ("blocker", "error") else "advisory",
                "check_method": method, "scope": scope, "override_policy": "editable", "active": True,
                "parameters": {}, "provenance": "Перенос · " + (category.get("name") or source["category_id"]),
                "examples": list(dict.fromkeys(value for value in (source["example_good"], source["example_bad"]) if value)),
            }
            if detector:
                rule["detector"] = detector
            issue = None
            if method in ("deterministic", "mixed") and (detector not in DETECTORS or detector == "skill_cap"):
                issue = "Для исходного детектора нет проверенной реализации или необходимых параметров."
            else:
                try:
                    validate_rule(rule, "rule")
                except ApplicationError:
                    issue = "Перенесённые значения требуют сверки с новым форматом."
            if issue:
                # Карточка остаётся выключенной до явного выбора метода и активации.
                rule.pop("detector", None)
                rule.update(check_method="human", active=False)
            rules.append({"rule": rule, "source_check_method": method, "source_detector": detector, "source_severity": source["severity"],
                          "category": category.get("name", source["category_id"]), "issue": issue})
        return view_json({
            "structures": structures, "rules": sorted(rules, key=lambda row: row["rule"]["rule_id"]),
            "roles": [body for _, body in groups["rules.role"]],
            "role_packs": [body for _, body in groups["rules.role_pack"]],
        })
