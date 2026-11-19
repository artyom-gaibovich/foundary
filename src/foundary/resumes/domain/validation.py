"""Проверка формы, типов, владения и ссылок профессионального документа 1.0."""

import datetime
from jsonschema import Draft202012Validator
from foundary.common import ApplicationError, canonical
from foundary.resumes.domain.grammar import SCHEMA

VALIDATORS = {kind: Draft202012Validator({"$defs": SCHEMA["$defs"], "$ref": "#/$defs/" + kind}) for kind in ("definition", "document")}


def require(condition, reason):
    if not condition:
        raise ApplicationError("DOCUMENT_INVALID", reason)


def shape(value, kind):
    error = next(VALIDATORS[kind].iter_errors(value), None)
    if error:
        path = ".".join(map(str, error.absolute_path)) or "$"
        raise ApplicationError("STRUCTURE_INVALID" if kind == "definition" else "DOCUMENT_INVALID", "Недопустимая форма: " + path)


def validate_definition(definition):
    shape(definition, "definition")
    require(len(canonical(definition).encode()) <= 256 * 1024, "definition_size")
    types, sections = definition["types"], definition["sections"]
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
    shape(document, "document")
    require(len(canonical(document).encode()) <= 2 * 1024 * 1024, "document_size")
    require(document["structure_revision_id"] == definition["revision_id"], "revision_mismatch")
    entities = {e["id"]: e for e in document["entities"]}
    require(len(entities) == len(document["entities"]), "duplicate_entity_id")
    sources = {s["id"] for s in document["sources"]}
    require(len(sources) == len(document["sources"]), "duplicate_source_id")
    sections = {s["key"]: s for s in definition["sections"]}
    require(set(document["sections"]) == set(sections), "section_keys")
    owners, children = {e: 0 for e in entities}, {e: [] for e in entities}
    roots, count = [], 0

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
            value, kind = entity["values"][key], field["type"]
            count += len(value) if isinstance(value, list) else 1
            require(value is not None, "null_value")
            require(not field["required"] or (value != "" and value != []), "required_empty")
            if kind in ("children", "reference"):
                links(value, field["target_type"], entity["id"] if kind == "children" else None)
            elif kind == "text_list":
                require(isinstance(value, list), "text_list_type")
                require(all(isinstance(v, str) and len(v) <= field.get("max_length", 20000) for v in value), "text_list_values")
            elif kind == "integer":
                require(type(value) is int, "integer_type")
            elif kind == "number":
                require(type(value) in (int, float) and float("-inf") < value < float("inf"), "finite_number")
            elif kind == "boolean":
                require(type(value) is bool, "boolean_type")
            else:
                require(isinstance(value, str), "text_type")
                require(len(value) <= field.get("max_length", 20000), "text_length")
                try:
                    if kind == "date":
                        require(datetime.date.fromisoformat(value).isoformat() == value, "date")
                    if kind == "month" and value != "present":
                        require(len(value) == 7 and datetime.date.fromisoformat(value + "-01").strftime("%Y-%m") == value, "month")
                except ValueError:
                    require(False, "date")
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
