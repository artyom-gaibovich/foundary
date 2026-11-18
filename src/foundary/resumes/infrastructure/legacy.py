"""Обратимое отображение строк старого резюме в профессиональный документ."""

from uuid import uuid4
from psycopg.types.json import Jsonb
from foundary.common import checksum, canonical
from foundary.resumes.domain.validation import validate_document
from foundary.storage.legacy import CATALOG, source_key

TABLES = [t for t in CATALOG if t.startswith("resume.") and t != "resume.candidate"]
OWNED = {"resume.project": ("resume.experience", "experience_id", "projects"), "resume.project_achievement": ("resume.project", "project_id", "achievements"), "resume.project_technology": ("resume.project", "project_id", "technologies")}


def field_type(ch_type):
    kind = ch_type.removeprefix("Nullable(").rstrip(")")
    if kind == "Bool":
        return "boolean"
    if kind.startswith(("UInt", "Int")):
        return "integer"
    if kind.startswith("Float"):
        return "number"
    return "text"


def legacy_definition(definition_id, revision_id):
    types, sections = {}, []
    for table in TABLES:
        name = table.split(".")[1]
        fields = [{"key": k, "label": k, "type": field_type(v), "required": False} for k, v in CATALOG[table]["fields"].items()]
        for child, (parent, fk, field) in OWNED.items():
            if parent == table:
                fields.append({"key": field, "label": field, "type": "children", "required": False, "target_type": child.split(".")[1]})
        types[name] = {"fields": fields}
        if table not in OWNED:
            sections.append({"key": name, "label": name, "entity_type": name, "required": table == "resume.resume", "repeatable": table != "resume.resume"})
    return {"format_version": "1.0", "definition_id": definition_id, "revision_id": revision_id, "profession_key": "legacy_it", "label": "Перенесённое IT-резюме: исходные поля", "types": types, "sections": sections, "bindings": {"professional_skills": "skill.skill", "achievements": "project_achievement.text", "experience": "experience.projects", "summary": "resume.about_summary"}, "checks": [{"rule_id": "STRUCT-001", "method": "deterministic", "detector": "reference_integrity"}], "presentations": ["markdown", "pdf", "docx", "hh"]}


def resume_group(head):
    # Точное, явно документированное правило без догадок о синонимах целей.
    return canonical([head["candidate_slug"], head["variant"], head["target_role"]])


def build_document(head, data, mapping, definition, resume_id, *, document_id=None):
    rid = head["id"]
    chosen = {"resume.resume": [head]}
    for table in TABLES:
        if table == "resume.resume":
            continue
        if table not in OWNED:
            chosen[table] = [r for r in data[table] if r["resume_id"] == rid]
    chosen["resume.project"] = [r for r in data["resume.project"] if r["experience_id"] in {v["id"] for v in chosen["resume.experience"]}]
    project_ids = {v["id"] for v in chosen["resume.project"]}
    for table in ("resume.project_achievement", "resume.project_technology"):
        chosen[table] = [r for r in data[table] if r["project_id"] in project_ids]
    sections = {s["key"]: [] for s in definition["sections"]}
    entities, sources = [], []
    for table, rows in chosen.items():
        order = "ord" if "ord" in CATALOG[table]["fields"] else "position" if "position" in CATALOG[table]["fields"] else None
        for row in sorted(rows, key=lambda r: (r[order], source_key(table, r)) if order else source_key(table, r)):
            eid = mapping[table, source_key(table, row)]
            values = {k: v for k, v in row.items() if v is not None}
            for child, (parent, fk, field) in OWNED.items():
                if parent == table:
                    child_rows = sorted([r for r in chosen[child] if r[fk] == row["id"]], key=lambda r: r.get("ord", r.get("position", 0)))
                    values[field] = [mapping[child, source_key(child, r)] for r in child_rows]
            entities.append({"id": eid, "type": table.split(".")[1], "values": values, "source_refs": [eid]})
            sources.append({"id": eid, "kind": "legacy_clickhouse", "artifact_ref": eid, "locator": table + ":" + checksum(source_key(table, row))})
            if table not in OWNED:
                sections[table.split(".")[1]].append(eid)
    candidate_id = mapping["resume.candidate", source_key("resume.candidate", {"slug": head["candidate_slug"]})]
    version_id = mapping["resume.resume", source_key("resume.resume", head)]
    document = {"format_version": "1.0", "document_id": document_id or str(uuid4()), "resume_id": resume_id, "candidate_id": candidate_id, "version_id": version_id, "structure_revision_id": definition["revision_id"], "sections": sections, "entities": entities, "sources": sources}
    validate_document(definition, document)
    return document


def verify_projection(head, data, mapping, definition, document, resume_id):
    """Независимая сверка исходных полей; обе сохранённые копии не служат эталоном."""
    issues = []
    try:
        validate_document(definition, document)
    except Exception:
        return [{"code": "projection_document_invalid"}]
    actual = {e["id"]: e for e in document["entities"]}
    expected = build_document(head, data, mapping, definition, resume_id, document_id=document["document_id"])
    if expected != document:
        issues.append({"code": "projection_order_or_identity_mismatch"})
    # Покрытие проверяется отдельно от build_document: каждый исходный скаляр,
    # включая пустую строку/ноль/false, обязан присутствовать в принятом документе.
    rid = head["id"]
    experience = {r["id"] for r in data["resume.experience"] if r["resume_id"] == rid}
    projects = {r["id"] for r in data["resume.project"] if r["experience_id"] in experience}
    covered = set()
    for table in TABLES:
        for row in data[table]:
            belongs = (table == "resume.resume" and row["id"] == rid) or (row.get("resume_id") == rid) or (table == "resume.project" and row["experience_id"] in experience) or (table in {"resume.project_achievement", "resume.project_technology"} and row["project_id"] in projects)
            if not belongs:
                continue
            eid = mapping[table, source_key(table, row)]
            covered.add(eid)
            entity = actual.get(eid)
            if not entity:
                issues.append({"code": "projection_row_missing", "table": table})
                continue
            for field, value in row.items():
                # NULL отсутствует в профессиональном документе и сохраняется
                # точно в source_body; verify дополнительно сравнивает source_body.
                if (value is None and field in entity["values"]) or (value is not None and (field not in entity["values"] or entity["values"][field] != value)):
                    issues.append({"code": "projection_field_mismatch", "table": table, "field": field})
    if covered != set(actual):
        issues.append({"code": "projection_entity_set_mismatch"})
    return issues


def materialize_documents(db, data):
    with db.connection(write=True, cutover=False) as conn:
        mapped = conn.execute("SELECT source_table,source_key,target_id FROM legacy_rows").fetchall()
        mapping = {(r["source_table"], r["source_key"]): str(r["target_id"]) for r in mapped}
        existing = conn.execute("SELECT * FROM settings_revisions WHERE kind='legacy_structure' ORDER BY created_at LIMIT 1").fetchone()
        definition = existing["body"] if existing else legacy_definition(str(uuid4()), str(uuid4()))
        if not existing:
            conn.execute("INSERT INTO settings_revisions(revision_id,definition_id,kind,body,checksum,actor,reason) VALUES (%s,%s,'legacy_structure',%s,%s,'migration','Перенос полного набора исходных полей')", (definition["revision_id"], definition["definition_id"], Jsonb(definition), checksum(definition)))
        for head in data["resume.resume"]:
            key = source_key("resume.resume", head)
            if conn.execute("SELECT 1 FROM legacy_documents WHERE source_table='resume.resume' AND source_key=%s", (key,)).fetchone():
                continue
            group = resume_group(head)
            conn.execute("INSERT INTO legacy_resume_groups(source_group,resume_id) VALUES (%s,%s) ON CONFLICT DO NOTHING", (group, str(uuid4())))
            resume_id = str(conn.execute("SELECT resume_id FROM legacy_resume_groups WHERE source_group=%s", (group,)).fetchone()["resume_id"])
            document = build_document(head, data, mapping, definition, resume_id)
            conn.execute("INSERT INTO resume_versions(version_id,resume_id,candidate_id,structure_revision_id,body,checksum,actor,reason) VALUES (%s,%s,%s,%s,%s,%s,'migration','Перенос без изменения исходного содержания')", (document["version_id"], document["resume_id"], document["candidate_id"], document["structure_revision_id"], Jsonb(document), checksum(document)))
            conn.execute("INSERT INTO legacy_documents(source_table,source_key,version_id,canonical_body) VALUES ('resume.resume',%s,%s,%s)", (key, document["version_id"], Jsonb(document)))
    return len(data["resume.resume"])
