"""План обновления резюме hh и решения оператора."""

import re

from foundary.common import ApplicationError, checksum

VISIBILITY = {"preserve": "Сохранить текущую видимость", "employers": "Видно всем работодателям"}
TARGET = re.compile(r"[a-f0-9]{24,80}", re.IGNORECASE)
ABOUT_LIMIT = 10_000
TITLE_LIMIT = 100


def target_id(value):
    if not TARGET.fullmatch(value):
        raise ApplicationError("HH_TARGET_INVALID", "Укажите идентификатор существующего резюме hh.")
    return value.lower()


def build_plan(version, definition, target, visibility, placement):
    if visibility not in VISIBILITY or placement not in {"review", "about"}:
        raise ApplicationError("HH_PLAN_INVALID", "Проверьте видимость и вариант размещения.")
    target = target_id(target)
    document = version["body"]
    structure = definition.get("structure", definition)
    plan = {"target": target, "version_id": str(version["version_id"]), "version_checksum": version["checksum"],
            "visibility": visibility, "placement": placement, "fields": {}, "mapping": [], "issues": []}
    if "hh" not in structure.get("presentations", []):
        plan["issues"].append("Редакция структуры не поддерживает представление hh.")
    entities = {entity["id"]: entity for entity in document["entities"]}
    summary = structure["bindings"].get("summary")
    about = []
    fields, mapping, issues = (plan[key] for key in ("fields", "mapping", "issues"))

    def section_entry(identity, fallback_lines):
        entity = entities[identity]
        entity_type = entity["type"]
        for field in structure["types"][entity_type]["fields"]:
            key = field["key"]
            if key not in entity["values"]:
                continue
            value = entity["values"][key]
            if value in ("", None, []):
                continue
            if field["type"] == "children":
                for child in value:
                    section_entry(child, fallback_lines)
                continue
            if field["type"] == "reference":
                value = [reference_label(entities[ref], structure) for ref in value]
            path = f"{entity_type}.{key}"
            label = field["label"]
            text = word(value)
            row = {"entity_id": identity, "field": key, "label": label, "value": text}
            if (key == "desired_title" or path == "person.role") and "title" not in fields:
                fields["title"] = text
                row["destination"] = "Желаемая должность"
            elif path in {summary, "about.motivation", "resume.about_motivation"}:
                about.append(text)
                row["destination"] = "О себе"
            elif key in {"full_name", "name"} and entity_type in {"resume", "person"}:
                row["destination"] = "Имя сохраняется из профиля hh"
            elif path in {"resume.resume_id", "resume.candidate_slug", "resume.version_label", "resume.schema_version",
                          "resume.source_format", "resume.parsed_at"}:
                row["destination"] = "Служебные сведения локальной версии"
            else:
                row["destination"] = "О себе" if placement == "about" else None
                row["limitation"] = "Отдельное поле недоступно в этом обновлении."
                if placement == "about":
                    fallback_lines.append(f"{label} — {text}")
            mapping.append(row)

    for section in structure["sections"]:
        entries = []
        for identity in document["sections"].get(section["key"], []):
            extra = []
            section_entry(identity, extra)
            if extra:
                entries.append("\n".join(extra))
        if entries:
            about.append(section["label"] + "\n" + "\n\n".join(entries))
    if any(row["destination"] is None for row in mapping):
        issues.append("Для полей без прямого отображения выберите перенос в «О себе» или отмените план.")
    if about:
        fields["about"] = "\n\n".join(about)
    if not fields:
        issues.append("В версии нет полей для обновления резюме hh.")
    if len(fields.get("title", "")) > TITLE_LIMIT or len(fields.get("about", "")) > ABOUT_LIMIT:
        issues.append("Текст превышает предел отображения. Подготовьте новую принятую версию с более короткими полями.")
    return plan


def reference_label(entity, structure):
    entity_type = structure["types"][entity["type"]]
    return next((entity["values"][field["key"]] for field in entity_type["fields"]
                 if field["type"] == "text" and isinstance(entity["values"].get(field["key"]), str)),
                entity_type.get("label", entity["type"]))


def word(value):
    if isinstance(value, bool):
        return "Да" if value else "Нет"
    if isinstance(value, list):
        return ", ".join(map(str, value))
    return str(value)


def approved(row, digest):
    if row["fingerprint"] != digest:
        raise ApplicationError("HH_PLAN_STALE", "План изменился. Откройте и подтвердите актуальный план.", 409)
    if row["status"] != "draft":
        raise ApplicationError("HH_PLAN_CLOSED", "План больше не доступен для отправки.", 409)
    if row["body"]["issues"]:
        raise ApplicationError("HH_PLAN_BLOCKED", "Сначала устраните ограничения в плане публикации.", 409)


def approval_hash(row, kind):
    return checksum({"kind": kind, "plan_id": str(row["plan_id"]), "fingerprint": row["fingerprint"]})


def assert_confirmed(row, digest):
    approved(row, digest)
    if any(row[f"{kind}_confirmation"] != approval_hash(row, kind) for kind in ("content", "visibility")):
        raise ApplicationError("HH_CONFIRMATION_REQUIRED", "Подтвердите отдельно содержимое и видимость.", 409)
