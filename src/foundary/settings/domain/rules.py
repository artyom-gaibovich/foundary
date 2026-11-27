"""Декларативные правила и разрешение применимости по редакциям."""

from dataclasses import dataclass
from foundary.common import ApplicationError, checksum, require_uuid
import re

DIMENSIONS = ("mode", "profession", "specialization", "role", "grade", "entity_type", "section", "field", "platform", "stage")
METHODS = ("deterministic", "llm", "mixed", "human")
DETECTORS = ("required_fields", "reference_integrity", "date_order", "skill_cap", "fact_preservation")
PROFILES = {"balance": "Сбалансированная подача", "techie": "Технический акцент", "monster": "Плотная подача"}
POLICIES = ("honest", "augment", "overreach")
JOB_TITLES_RULE = "JOB-TITLES"
KEY = re.compile(r"^[a-z][a-z0-9_]{0,79}$")
RULE_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")


def check(condition, path, reason, code="SETTINGS_INVALID"):
    if not condition:
        raise ApplicationError(code, "Проверьте настройки в указанном поле.", details=({"path": path, "reason": reason},))


def record(value, allowed, required, path):
    check(isinstance(value, dict), path, "Ожидается объект.")
    for key in value:
        check(key in allowed, f"{path}.{key}", "Неподдержанное свойство.")
    for key in required:
        check(key in value, f"{path}.{key}", "Обязательное свойство.")


def text_value(value, path, limit=20000):
    check(isinstance(value, str) and bool(value.strip()) and len(value) <= limit, path, f"Введите непустой текст до {limit} символов.")


def strings(value, path, *, limit=64):
    check(isinstance(value, list) and len(value) <= limit, path, f"Допустимо до {limit} значений.")
    for index, entry in enumerate(value):
        text_value(entry, f"{path}.{index}")
    check(len(set(value)) == len(value), path, "Значения должны быть уникальными.")


def validate_rules(rules, path="rules"):
    check(isinstance(rules, list) and len(rules) <= 256, path, "Допустимо до 256 правил.")
    seen = set()
    for index, rule in enumerate(rules):
        rule_path = f"{path}.{index}"
        validate_rule(rule, rule_path)
        revision_id = rule["revision_id"]
        check(revision_id not in seen, rule_path + ".revision_id", "Редакция правила уже присутствует.")
        seen.add(revision_id)


def validate_rule(rule, path):
    required = ("rule_id", "revision_id", "statement", "purpose", "scope", "severity", "check_method",
                "parameters", "override_policy", "provenance", "examples", "active")
    optional = ("detector", "overrides_revision_id", "conflicts_with")
    record(rule, required + optional, required, path)
    for key in ("rule_id", "revision_id", "statement", "purpose", "provenance"):
        text_value(rule[key], f"{path}.{key}", 20000 if key in ("statement", "purpose") else 200)
    try:
        require_uuid(rule["revision_id"])
    except ApplicationError:
        check(False, path + ".revision_id", "Укажите UUIDv4 редакции правила.")
    check(RULE_KEY.fullmatch(rule["rule_id"]), path + ".rule_id", "Укажите устойчивый код правила.")
    check(rule["severity"] in ("required", "advisory"), path + ".severity", "Выберите критичность.")
    check(rule["override_policy"] in ("locked", "tighten_only", "editable"), path + ".override_policy", "Выберите способ переопределения.")
    check(type(rule["active"]) is bool, path + ".active", "Укажите состояние правила.")
    method = rule["check_method"]
    detector = rule.get("detector")
    check(method in METHODS, path + ".check_method", "Неизвестный способ проверки.")
    if method in ("deterministic", "mixed"):
        check(detector in DETECTORS, path + ".detector", "Выберите поддержанный детектор.")
    else:
        check(detector is None, path + ".detector", "Этот способ проверки не использует детектор.")
    if rule["rule_id"] in ("CR-006", "LOG-001"):
        check(method != "deterministic", path + ".check_method", "Смысловая оценка требует модельной или ручной проверки.")
    parameters = rule["parameters"]
    if rule["rule_id"] == JOB_TITLES_RULE:
        check(method == "deterministic" and detector == "fact_preservation", path + ".check_method",
              "Для замен должностей выберите детектор сохранения фактов.")
        record(parameters, ("titles",), ("titles",), path + ".parameters")
        titles = parameters["titles"]
        check(isinstance(titles, dict) and len(titles) <= 50, path + ".parameters.titles",
              "Укажите не больше 50 замен должности.")
        for entity_id, title in titles.items():
            require_uuid(entity_id)
            text_value(title, path + ".parameters.titles." + entity_id, 200)
    elif detector == "skill_cap":
        record(parameters, ("max_skills",), ("max_skills",), path + ".parameters")
        cap = parameters["max_skills"]
        check(type(cap) is int and 1 <= cap <= 500, path + ".parameters.max_skills", "Укажите целое число от 1 до 500.")
    else:
        record(parameters, (), (), path + ".parameters")
    scope = rule["scope"]
    record(scope, DIMENSIONS, (), path + ".scope")
    for dimension, values in scope.items():
        strings(values, f"{path}.scope.{dimension}")
        check(bool(values) and ("*" not in values or values == ["*"]), f"{path}.scope.{dimension}", "Укажите значения либо один символ *.")
    strings(rule["examples"], path + ".examples")
    strings(rule.get("conflicts_with", []), path + ".conflicts_with")
    if "overrides_revision_id" in rule:
        text_value(rule["overrides_revision_id"], path + ".overrides_revision_id", 200)


def system_rule(rule_id, statement, *, detector=None, method="human", override="locked", parameters=None, scope=None):
    value = {
        "rule_id": rule_id, "revision_id": f"system:{rule_id}:1", "statement": statement,
        "purpose": "Ограничения адаптации", "scope": scope or {}, "severity": "required", "check_method": method,
        "parameters": parameters or {}, "override_policy": override, "provenance": "Системные правила",
        "examples": [], "active": True,
    }
    if detector:
        value["detector"] = detector
    return value


SYSTEM_RULES = (
    system_rule("EV-002", "Сохранять компании, периоды, должности и состав существующих проектов.", detector="fact_preservation", method="deterministic"),
    system_rule("EV-003", "Не добавлять неподтверждённые сведения в текст резюме."),
    system_rule("STRUCT-001", "Сохранять идентификаторы, владение сущностями и целостность ссылок.", detector="reference_integrity", method="deterministic"),
    system_rule("ACCEPT-001", "Изменение вступает в силу после принятия оператором."),
    system_rule("SECRETS-001", "Не включать секреты в контекст исполнения."),
    system_rule("COMMIT-001", "Принимать ответ только от действующей попытки."),
)
GENERAL_RULES = (
    system_rule("MAX-SKILLS", "Ограничивать число профессиональных навыков.", detector="skill_cap",
                method="deterministic", override="tighten_only", parameters={"max_skills": 30}),
)
IT_RULES = (
    system_rule("CR-006", "Формулировать достижения в порядке «что → как именно → результат».", method="mixed",
                detector="required_fields", scope={"profession": ["it"]}),
    system_rule("LOG-001", "Проверять причинно-следственную связь и техническую конкретность достижения.",
                scope={"profession": ["it"]}),
)


@dataclass(frozen=True)
class RuleLayer:
    source: str
    rules: list[dict] | tuple[dict, ...]
    kind: str
    revision_id: str | None = None


def applicability(rule, context):
    if not rule["active"]:
        return "inactive", []
    unknown = []
    for key, allowed in rule["scope"].items():
        actual = context.get(key)
        if actual in (None, "", "unknown", "*"):
            unknown.append(key)
        elif "*" not in allowed and actual not in allowed:
            return "out_of_scope", [key]
    return ("needs_context", unknown) if unknown else ("applied", [])


def override_problem(previous, current):
    if current.get("overrides_revision_id") != previous["revision_id"]:
        return "Нужно явно указать предыдущую редакцию этого правила."
    if previous["override_policy"] == "locked":
        return "Защищённое правило нельзя переопределить."
    if (current["check_method"], current.get("detector")) != (previous["check_method"], previous.get("detector")):
        return "Переопределение не может менять способ проверки или детектор."
    if previous["severity"] == "required" and current["severity"] != "required":
        return "Обязательную проверку нельзя сделать рекомендательной."
    if previous["override_policy"] == "tighten_only":
        if current.get("detector") != "skill_cap":
            return "Для этой проверки нет типизированного способа ужесточения."
        if current["parameters"]["max_skills"] > previous["parameters"]["max_skills"] or current["override_policy"] == "editable":
            return "Допускается только уменьшение предела навыков без расширения прав переопределения."
    return None


def resolve(context, layers, profile, policy, gap, reviewed, temporary=None):
    check(context.get("mode") in ("niche", "point"), "context.mode", "Выберите нишевый или точечный режим.", "INVALID_POLICY")
    check(policy is None if context["mode"] == "niche" else policy in POLICIES,
          "policy", "Политика дополнений доступна только в точечном режиме.", "INVALID_POLICY")
    effective, excluded, overrides, conflicts = {}, [], [], []
    observed = {}

    def conflict(code, reason, entries, status="blocked"):
        conflicts.append({"code": code, "status": status, "reason": reason, "rules": entries})

    def ordered_chain(entries):
        if len(entries) <= 1:
            return entries
        remaining = {entry["rule"]["revision_id"]: entry for entry in entries}
        if len(remaining) != len(entries):
            return None
        roots = [entry for entry in entries if entry["rule"].get("overrides_revision_id") not in remaining]
        if len(roots) != 1:
            return None
        chain = roots
        remaining.pop(chain[-1]["rule"]["revision_id"])
        while remaining:
            previous_id = chain[-1]["rule"]["revision_id"]
            next_entries = [entry for entry in remaining.values() if entry["rule"].get("overrides_revision_id") == previous_id]
            if len(next_entries) != 1:
                return None
            chain.append(next_entries[0])
            remaining.pop(chain[-1]["rule"]["revision_id"])
        return chain

    def apply_layer(*group):
        grouped = {}
        for layer, rule in ((layer, rule) for layer in group for rule in layer.rules):
            entry = {"rule": rule, "source": layer.source, "layer": layer.kind, "source_revision_id": layer.revision_id}
            verdict, dimensions = applicability(rule, context)
            if verdict != "applied":
                excluded.append({**entry, "reason": verdict, "dimensions": dimensions})
                if verdict == "needs_context" and rule["severity"] == "required":
                    conflict("NEEDS_CONTEXT", "Уточните обязательный контекст: " + ", ".join(dimensions), [entry])
                continue
            grouped.setdefault(rule["rule_id"], []).append(entry)
        for key, entries in grouped.items():
            chain = ordered_chain(entries)
            if chain is None:
                conflict("RULE_CONFLICT", "В одной области несколько редакций без однозначной цепочки.", entries)
                continue
            for entry in chain:
                rule = entry["rule"]
                previous = effective.get(key)
                duplicate = observed.get(rule["revision_id"])
                if duplicate is not None:
                    if duplicate["rule"] != rule:
                        conflict("RULE_CONFLICT", "Идентификатор редакции используется для разного содержания.", [duplicate, entry])
                    continue
                observed[rule["revision_id"]] = entry
                if previous:
                    problem = override_problem(previous["rule"], rule)
                    if problem:
                        conflict("RULE_CONFLICT", problem, [previous, entry])
                        continue
                    overrides.append({"from": previous, "to": entry, "reason": "Явное допустимое переопределение редакции."})
                elif rule.get("overrides_revision_id"):
                    conflict("RULE_CONFLICT", "Указанная исходная редакция правила не действует в этом контексте.", [entry])
                    continue
                effective[key] = entry

    apply_layer(RuleLayer("Системные инварианты", SYSTEM_RULES + IT_RULES, "system"))
    apply_layer(RuleLayer("Общий реестр", GENERAL_RULES, "general"), *(layer for layer in layers if layer.kind == "general"))
    for layer in layers:
        if layer.kind in ("parent", "profession"):
            apply_layer(layer)
    apply_layer(*(layer for layer in layers if layer.kind == "platform"))
    apply_layer(*(layer for layer in layers if layer.kind == "profile"))
    previous_cap = effective["MAX-SKILLS"]
    if profile == "techie" and previous_cap["rule"]["parameters"]["max_skills"] > 20:
        capped_rule = {
            **previous_cap["rule"], "revision_id": "profile:techie:cap:1",
            "overrides_revision_id": previous_cap["rule"]["revision_id"], "parameters": {"max_skills": 20},
        }
        capped = {"rule": capped_rule, "source": PROFILES["techie"], "layer": "profile", "source_revision_id": None}
        effective["MAX-SKILLS"] = capped
        overrides.append({"from": previous_cap, "to": capped, "reason": "Профиль techie ограничивает предел до 20 навыков."})
    if temporary:
        apply_layer(temporary)
    cap = effective["MAX-SKILLS"]["rule"]["parameters"]["max_skills"]

    semantic = [entry for entry in effective.values() if entry["layer"] != "system" and entry["rule"]["check_method"] != "deterministic"]
    examined = set()
    for entry in effective.values():
        for target in entry["rule"].get("conflicts_with", []):
            other = effective.get(target)
            pair = frozenset((entry["rule"]["revision_id"], other["rule"]["revision_id"])) if other else None
            if pair and pair not in examined:
                examined.add(pair)
                conflict("RULE_CONFLICT", "Заявлено прямое противоречие двух действующих правил.", [entry, other])
    for index, first in enumerate(semantic):
        for second in semantic[index + 1:]:
            pair = frozenset((first["rule"]["revision_id"], second["rule"]["revision_id"]))
            if pair not in examined and pair not in reviewed:
                conflict("SEMANTIC_REVIEW_REQUIRED", "Нужно проверить совместимость смысловых инструкций.", [first, second], "unreviewed")

    inject = gap if policy == "overreach" else []
    candidates = gap if policy == "augment" else []
    exceptions = []
    if inject:
        exceptions.append({"rule_id": "EV-003", "inject": inject, "reason": "Точечная политика overreach разрешает перечисленные дополнения с обязательной маркировкой."})
    result = {
        "context": context, "profile": profile, "policy": policy, "effective_rules": list(effective.values()),
        "excluded": excluded, "overrides": overrides, "conflicts": conflicts, "policy_exceptions": exceptions,
        "candidates": candidates, "inject": inject, "max_skills": cap, "can_start": not conflicts,
        "semantic_reviews": [{"revision_ids": sorted(pair), "reason": reason} for pair, reason in sorted(reviewed.items(), key=lambda item: sorted(item[0]))],
    }
    return {**result, "resolution_hash": checksum(result)}
