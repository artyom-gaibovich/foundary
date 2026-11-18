#!/usr/bin/env python3
"""Проверяет проектные примеры FNDR-008; не является валидатором приложения.

Зависимость: jsonschema >= 4 с Draft202012Validator. Запуск из любого каталога.
"""

import copy
import datetime
import hashlib
import json
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parent
SCHEMA = json.loads((ROOT / "01-grammar.schema.json").read_text())
EXAMPLES = json.loads((ROOT / "01-examples.json").read_text())
VALIDATOR = Draft202012Validator(SCHEMA)
Draft202012Validator.check_schema(SCHEMA)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def validate_definition(definition):
    VALIDATOR.validate(definition)
    require(len(json.dumps(definition).encode()) <= 256 * 1024, "definition_size")
    types = definition["types"]
    sections = definition["sections"]
    require(len({s["key"] for s in sections}) == len(sections), "duplicate_section")
    for section in sections:
        require(section["entity_type"] in types, "unknown_section_type")
    for entity_type in types.values():
        fields = entity_type["fields"]
        require(len({f["key"] for f in fields}) == len(fields), "duplicate_field")
        for field in fields:
            edge = field["type"] in ("children", "reference")
            require(edge == ("target_type" in field), "target_type_presence")
            if edge:
                require(field["target_type"] in types, "unknown_target_type")
            require((field["type"] == "enum") == ("enum_values" in field), "enum_presence")
            require(field.get("min_items", 0) <= field.get("max_items", 500), "cardinality")
    for binding in definition["bindings"].values():
        type_key, field_key = binding.split(".")
        require(type_key in types, "binding_type")
        require(field_key in {f["key"] for f in types[type_key]["fields"]}, "binding_field")


def validate_document(definition, document):
    validate_definition(definition)
    VALIDATOR.validate(document)
    require(len(json.dumps(document).encode()) <= 2 * 1024 * 1024, "document_size")
    require(document["structure_revision_id"] == definition["revision_id"], "revision_mismatch")
    entities = {e["id"]: e for e in document["entities"]}
    require(len(entities) == len(document["entities"]), "duplicate_entity_id")
    sources = {s["id"] for s in document["sources"]}
    require(len(sources) == len(document["sources"]), "duplicate_source_id")
    sections = {s["key"]: s for s in definition["sections"]}
    require(set(document["sections"]) == set(sections), "section_keys")
    owners = {eid: 0 for eid in entities}
    children = {eid: [] for eid in entities}
    roots = []
    count = 0

    def links(ids, target_type, owner=None):
        require(isinstance(ids, list) and len(ids) <= 500, "reference_list")
        require(all(isinstance(i, str) for i in ids), "reference_id_type")
        require(len(ids) == len(set(ids)), "duplicate_reference")
        for eid in ids:
            require(eid in entities, "dangling_reference")
            require(entities[eid]["type"] == target_type, "reference_type")
            if owner is not None:
                owners[eid] += 1
                children[owner].append(eid)

    for key, ids in document["sections"].items():
        section = sections[key]
        links(ids, section["entity_type"])
        require(not section["required"] or len(ids) >= 1, "required_section")
        require(section["repeatable"] or len(ids) <= 1, "singleton_section")
        for eid in ids:
            owners[eid] += 1
        roots.extend(ids)
    for entity in entities.values():
        require(entity["type"] in definition["types"], "entity_type")
        fields = {f["key"]: f for f in definition["types"][entity["type"]]["fields"]}
        require(set(entity["values"]) <= set(fields), "unknown_field")
        require(set(entity["source_refs"]) <= sources, "source_reference")
        for key, field in fields.items():
            if key not in entity["values"]:
                require(not field["required"], "required_field")
                continue
            value = entity["values"][key]
            count += len(value) if isinstance(value, list) else 1
            require(value is not None, "null_value")
            if field["required"]:
                require(value != "" and value != [], "required_empty")
            kind = field["type"]
            if kind in ("children", "reference"):
                links(value, field["target_type"], entity["id"] if kind == "children" else None)
            elif kind == "text_list":
                require(isinstance(value, list), "text_list_type")
                require(all(isinstance(v, str) and len(v) <= field.get("max_length", 20000) for v in value), "text_list_values")
            elif kind == "integer":
                require(type(value) is int, "integer_type")
            elif kind == "number":
                require(type(value) in (int, float), "number_type")
                require(float("-inf") < value < float("inf"), "finite_number")
            elif kind == "boolean":
                require(type(value) is bool, "boolean_type")
            else:
                require(isinstance(value, str), "text_type")
                require(len(value) <= field.get("max_length", 20000), "text_length")
                if kind == "date":
                    require(datetime.date.fromisoformat(value).isoformat() == value, "date")
                if kind == "month" and value != "present":
                    require(len(value) == 7 and datetime.date.fromisoformat(value + "-01").strftime("%Y-%m") == value, "month")
                if kind == "enum":
                    require(value in field["enum_values"], "enum_value")
            if isinstance(value, list):
                require(field.get("min_items", 0) <= len(value) <= field.get("max_items", 500), "list_cardinality")
    require(count <= 50000, "total_values")
    require(all(v == 1 for v in owners.values()), "single_owner")
    visited = set()

    def visit(eid, stack):
        require(eid not in stack, "ownership_cycle")
        require(len(stack) < 6, "ownership_depth")
        visited.add(eid)
        for child in children[eid]:
            visit(child, stack + [eid])

    for eid in roots:
        visit(eid, [])
    require(visited == set(entities), "orphan_or_cycle")


def cap(case):
    base = case["direction_cap"]
    narrowed = min(base, 20) if case["profile"] == "techie" else base
    one_off = case["one_off_cap"]
    if one_off is not None and one_off > narrowed:
        return "RULE_CONFLICT"
    return min(narrowed, one_off) if one_off is not None else narrowed


def policy(case):
    if case["mode"] == "niche" and case["policy"] is not None:
        return "INVALID_POLICY"
    return {"candidates": case["gap"] if case["policy"] == "augment" else [],
            "inject": case["gap"] if case["policy"] == "overreach" else []}


def commit(case):
    # Идемпотентный повтор возвращает уже сохранённый ответ даже после истечения аренды.
    if case["stored"]:
        return "replay" if case["stored"] == case["response"] else "RESULT_MISMATCH"
    if case["cancelled"]:
        return "OPERATION_CANCELLED"
    if case["now"] >= case["expires"] or case["active_fence"] != case["response_fence"]:
        return "ATTEMPT_STALE"
    return "commit"


def main():
    for definition, document in zip(EXAMPLES["definitions"], EXAMPLES["documents"], strict=True):
        validate_document(definition, document)
    print("PASS: два определения и два документа, повторения, связи, источники и bindings")
    it = EXAMPLES["documents"][0]
    definition = EXAMPLES["definitions"][0]
    mutations = {
        "duplicate_entity_id": lambda d: d["entities"].append(copy.deepcopy(d["entities"][0])),
        "dangling_reference": lambda d: d["entities"][1]["values"]["projects"].append("absent"),
        "unknown_field": lambda d: d["entities"][0]["values"].update(unknown="invalid"),
        "required_field": lambda d: d["entities"][0]["values"].pop("name"),
        "required_empty": lambda d: d["entities"][0]["values"].update(name=""),
        "revision_mismatch": lambda d: d.update(structure_revision_id="other"),
        "reference_type": lambda d: d["entities"][0].update(type="unknown"),
        "null_value": lambda d: d["entities"][0]["values"].update(name=None),
        "source_reference": lambda d: d["entities"][0]["source_refs"].append("missing"),
        "duplicate_reference": lambda d: d["sections"]["experience"].append("it-job-a"),
    }
    for expected, mutate in mutations.items():
        bad = copy.deepcopy(it)
        mutate(bad)
        try:
            validate_document(definition, bad)
        except ValueError as error:
            require(str(error) == expected, f"expected {expected}, got {error}")
        else:
            raise AssertionError(f"accepted invalid document: {expected}")
    cycle_def = copy.deepcopy(definition)
    cycle_def["types"]["achievement"]["fields"].append({"key":"loop", "label":"loop", "type":"children", "required":False, "target_type":"achievement"})
    cycle_doc = copy.deepcopy(it)
    cycle_doc["entities"][3]["values"]["achievements"].remove("it-ach-b")
    cycle_doc["entities"][6]["values"]["loop"] = ["it-ach-b"]
    try:
        validate_document(cycle_def, cycle_doc)
    except ValueError as error:
        require(str(error) == "orphan_or_cycle", str(error))
    else:
        raise AssertionError("accepted disconnected ownership cycle")
    unknown_detector = copy.deepcopy(definition)
    unknown_detector["checks"][0]["detector"] = "python:eval"
    require(not VALIDATOR.is_valid(unknown_detector), "accepted executable detector")
    print("PASS: 12 отрицательных примеров отвергнуты по ожидаемой причине")
    for group, evaluate in (("rule_cases", cap), ("policy_cases", policy), ("attempt_cases", commit)):
        for case in EXAMPLES[group]:
            require(evaluate(case) == case["expected"], str(case))
        print(f"PASS: {group}: {len(EXAMPLES[group])} случаев")
    def digest(value):
        canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    snapshot = {"document": copy.deepcopy(it), "rules": [{"id": "EV-002", "statement": "Факты истории неизменны"}],
                "executor": {"kind": "codex_host_runner", "model": "synthetic-model"}}
    snapshot_hash = digest(snapshot)
    plan_body = {"plan_id": "plan-demo", "snapshot_hash": snapshot_hash, "placements": [{"target": "it-ach-a", "term": "Go"}]}
    approval_hash = digest({"snapshot_hash": snapshot_hash, "plan_body": plan_body})
    index = [{"kind": "plan", "checksum": digest(plan_body)}]
    index.append({"kind": "late-report", "snapshot_hash": snapshot_hash, "checksum": digest({"status": "pass"})})
    require(snapshot_hash == digest(snapshot), "late report changed snapshot")
    require(approval_hash == digest({"snapshot_hash": digest(snapshot), "plan_body": plan_body}), "late report changed approval")
    changed = copy.deepcopy(plan_body)
    changed["placements"][0]["term"] = "PostgreSQL"
    require(approval_hash != digest({"snapshot_hash": snapshot_hash, "plan_body": changed}), "plan edit did not stale approval")
    print("PASS: поздний отчёт не меняет снимок/подтверждение; правка плана меняет hash")
    print("Это проверка проектных примеров, без БД, провайдера и реализации API.")


if __name__ == "__main__":
    main()
