"""Проверка формы, типов, владения и ссылок профессионального документа 1.0."""

import datetime
from jsonschema import Draft202012Validator
from foundary.common import ApplicationError, canonical
from foundary.resumes.domain.grammar import SCHEMA

VALIDATORS = {kind: Draft202012Validator({"$defs": SCHEMA["$defs"], "$ref": "#/$defs/" + kind}) for kind in ("definition", "document")}


def require(condition, reason, path="$"):
    if not condition:
        raise ApplicationError("DOCUMENT_INVALID", "Проверьте структуру и обязательные значения.", details=({"path": path, "reason": reason},))


def shape(value, kind):
    error = next(VALIDATORS[kind].iter_errors(value), None)
    if error:
        path = ".".join(map(str, error.absolute_path)) or "$"
        raise ApplicationError("STRUCTURE_INVALID" if kind == "definition" else "DOCUMENT_INVALID", "Недопустимая форма.", details=({"path": path, "reason": error.validator},))


def validate_definition(definition):
    shape(definition, "definition")
    require(len(canonical(definition).encode()) <= 256 * 1024, "definition_size")
    types, sections = definition["types"], definition["sections"]
    require(len({s["key"] for s in sections}) == len(sections), "duplicate_section")
    for i, section in enumerate(sections):
        require(section["entity_type"] in types, "Неизвестный тип записи.", f"sections.{i}.entity_type")
    for type_key, entity_type in types.items():
        fields = entity_type["fields"]
        require(len({f["key"] for f in fields}) == len(fields), "duplicate_field")
        for i, field in enumerate(fields):
            path = f"types.{type_key}.fields.{i}"
            edge = field["type"] in ("children", "reference")
            require(edge == ("target_type" in field), "Укажите тип связанной записи только для связи.", path + ".target_type")
            if edge:
                require(field["target_type"] in types, "Неизвестный тип связанной записи.", path + ".target_type")
            require((field["type"] == "enum") == ("enum_values" in field), "Укажите варианты только для поля выбора.", path + ".enum_values")
            require(field.get("min_items", 0) <= field.get("max_items", 500), "Минимум превышает максимум.", path + ".min_items")
    for role, binding in definition["bindings"].items():
        type_key, field_key = binding.split(".")
        require(type_key in types, "Роль ссылается на неизвестный тип.", f"bindings.{role}")
        require(field_key in {f["key"] for f in types[type_key]["fields"]}, "Роль ссылается на неизвестное поле.", f"bindings.{role}")


def validate_document(definition, document, *, allow_missing=False):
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

    def links(ids, target_type, path, owner=None):
        require(isinstance(ids, list) and len(ids) <= 500, "Ожидается список до 500 ссылок.", path)
        require(all(isinstance(i, str) for i in ids), "Идентификатор ссылки должен быть строкой.", path)
        require(len(ids) == len(set(ids)), "Ссылка повторяется.", path)
        for index, eid in enumerate(ids):
            require(eid in entities, "Связанная запись отсутствует.", f"{path}.{index}")
            require(entities[eid]["type"] == target_type, "Связанная запись имеет другой тип.", f"{path}.{index}")
            if owner is not None:
                owners[eid] += 1
                children[owner].append(eid)

    for key, ids in document["sections"].items():
        section = sections[key]
        links(ids, section["entity_type"], f"sections.{key}")
        require(allow_missing or not section["required"] or len(ids) >= 1, "Добавьте запись в обязательный раздел.", f"sections.{key}")
        require(section["repeatable"] or len(ids) <= 1, "Раздел допускает только одну запись.", f"sections.{key}")
        for eid in ids:
            owners[eid] += 1
        roots.extend(ids)
    for index, entity in enumerate(document["entities"]):
        entity_path = f"entities.{index}"
        require(entity["type"] in definition["types"], "Неизвестный тип записи.", entity_path + ".type")
        fields = {f["key"]: f for f in definition["types"][entity["type"]]["fields"]}
        require(set(entity["values"]) <= set(fields), "Запись содержит неизвестное поле.", entity_path + ".values")
        require(set(entity["source_refs"]) <= sources, "Связанный источник отсутствует.", entity_path + ".source_refs")
        for key, field in fields.items():
            path = f"{entity_path}.values.{key}"
            if key not in entity["values"]:
                require(allow_missing or not field["required"], "Заполните обязательное поле.", path)
                continue
            value, kind = entity["values"][key], field["type"]
            count += len(value) if isinstance(value, list) else 1
            require(value is not None, "Не указывайте null.", path)
            require(allow_missing or not field["required"] or (value != "" and value != []), "Заполните обязательное поле.", path)
            if kind in ("children", "reference"):
                links(value, field["target_type"], path, entity["id"] if kind == "children" else None)
            elif kind == "text_list":
                require(isinstance(value, list), "Ожидается список строк.", path)
                require(all(isinstance(v, str) and "\x00" not in v and len(v) <= field.get("max_length", 20000) for v in value), "Проверьте тип и длину строк списка.", path)
            elif kind == "integer":
                require(type(value) is int, "Укажите целое число.", path)
            elif kind == "number":
                require(type(value) in (int, float) and float("-inf") < value < float("inf"), "Укажите конечное число.", path)
            elif kind == "boolean":
                require(type(value) is bool, "Выберите да или нет.", path)
            else:
                require(isinstance(value, str) and "\x00" not in value, "Укажите текст без управляющего нулевого символа.", path)
                require(len(value) <= field.get("max_length", 20000), "Текст превышает допустимую длину.", path)
                try:
                    if kind == "date":
                        require(datetime.date.fromisoformat(value).isoformat() == value, "Укажите дату в формате ГГГГ-ММ-ДД.", path)
                    if kind == "month" and value != "present":
                        require(len(value) == 7 and datetime.date.fromisoformat(value + "-01").strftime("%Y-%m") == value, "Укажите месяц в формате ГГГГ-ММ или present.", path)
                except ValueError:
                    require(False, "Укажите дату в формате ГГГГ-ММ-ДД.", path)
                if kind == "enum":
                    require(value in field["enum_values"], "Выберите значение из списка.", path)
            if isinstance(value, list):
                minimum = 0 if allow_missing else field.get("min_items", 0)
                require(minimum <= len(value) <= field.get("max_items", 500), "Количество значений за пределами настройки.", path)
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
