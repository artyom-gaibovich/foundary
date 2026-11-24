"""Единый поток блоков принятого резюме для предпросмотра и выпуска."""

from dataclasses import dataclass
import re
from typing import Literal

from foundary.common import ApplicationError
from foundary.resumes.domain.validation import validate_document


BlockKind = Literal["heading", "paragraph", "bullet_list", "key_value", "link"]
LEGACY_METADATA = frozenset({
    "id", "resume_id", "experience_id", "project_id", "ord", "version_label",
    "candidate_slug", "schema_version", "source_format", "parsed_at",
})


@dataclass(frozen=True)
class Block:
    kind: BlockKind
    text: str
    level: int
    entity_id: str | None = None
    field: str | None = None
    label: str = ""

    @property
    def content(self):
        return f"{self.label}: {self.text}" if self.label else self.text


def scalar(value):
    if isinstance(value, bool):
        return "Да" if value else "Нет"
    return str(value).replace("\r\n", "\n").replace("\r", "\n")


def build_presentation(definition, document):
    validate_document(definition, document)
    entities = {entry["id"]: entry for entry in document["entities"]}
    fields_by_type = definition["types"]
    list_fields = {definition["bindings"].get(role) for role in ("achievements", "professional_skills")}
    legacy = definition["profession_key"] == "legacy_it"
    blocks: list[Block] = []

    def visible_fields(entity):
        return [field for field in fields_by_type[entity["type"]]["fields"]
                if not (legacy and (field["key"] in LEGACY_METADATA
                                    or field["key"] == "position" and field["type"] == "integer"))]

    def title_field(entity, fields, *, for_reference=False):
        return next((field for field in fields if field["type"] == "text"
                     and (field["required"] or for_reference)
                     and entity["values"].get(field["key"], "").strip()), None)

    def reference_label(entity_id):
        entity = entities[entity_id]
        fields = visible_fields(entity)
        field = title_field(entity, fields) or title_field(entity, fields, for_reference=True)
        if field:
            return scalar(entity["values"][field["key"]])
        raise ApplicationError("EXPORT_UNREPRESENTABLE", "В связанной записи нет текстовой подписи.",
                               details=({"entity_id": entity_id},))

    def add_entry(entity_id, depth):
        entity = entities[entity_id]
        fields = visible_fields(entity)
        title = title_field(entity, fields)
        before = len(blocks)
        for field in fields:
            key, kind, label = field["key"], field["type"], field["label"]
            value = entity["values"].get(key)
            if value is None or value == "" or value == []:
                continue
            bound_list = f"{entity['type']}.{key}" in list_fields
            if kind == "children":
                blocks.append(Block("heading", label, depth + 1, entity_id, key))
                for child_id in value:
                    add_entry(child_id, depth + 2)
            elif kind == "reference":
                for target_id in value:
                    blocks.append(Block("link", reference_label(target_id), depth, entity_id, key, label))
            elif kind == "text_list" or bound_list:
                items = value if kind == "text_list" else [value]
                if kind == "text_list":
                    blocks.append(Block("heading", label, depth + 1, entity_id, key))
                for item in items:
                    blocks.append(Block("bullet_list", scalar(item), depth, entity_id, key))
            elif field is title:
                blocks.append(Block("heading", scalar(value), depth, entity_id, key))
            else:
                blocks.append(Block("key_value", scalar(value), depth, entity_id, key, label))
        if before == len(blocks):
            raise ApplicationError("EXPORT_UNREPRESENTABLE", "У записи нет отображаемого содержания.",
                                   details=({"entity_id": entity_id},))

    for section in definition["sections"]:
        entries = document["sections"][section["key"]]
        if entries:
            blocks.append(Block("heading", section["label"], 1))
            for entity_id in entries:
                add_entry(entity_id, 2)
    if not blocks:
        raise ApplicationError("EXPORT_UNREPRESENTABLE", "В принятой версии нет содержания для выпуска.")
    for block in blocks:
        if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]", block.content):
            raise ApplicationError("EXPORT_UNREPRESENTABLE", "Текст содержит неподдерживаемые управляющие символы.",
                                   details=({"entity_id": block.entity_id, "field": block.field},))
    return tuple(blocks)
