"""Отдельный read-only перенос ClickHouse: анализ, копия, сверка и переключение."""

from datetime import date, datetime
import json
from pathlib import Path
from uuid import uuid4
from psycopg.types.json import Jsonb
from foundary.common import ApplicationError, canonical, checksum
from foundary.storage.postgres import WRITE_LOCK

CATALOG = json.loads(Path(__file__).with_name("legacy_catalog.json").read_text())
PARENTS = {
    "resume_id": ("resume.resume", "id"), "experience_id": ("resume.experience", "id"),
    "project_id": ("resume.project", "id"), "candidate_slug": ("resume.candidate", "slug"),
    "category_id": ("rules.category", "id"), "rule_id": ("rules.rule", "id"),
    "role_id": ("rules.role", "id"), "pack_id": ("rules.role_pack", "id"),
    "review_id": ("analysis.resume_review", "id"), "plan_id": ("analysis.adapt_plan", "id"),
    "reject_id": ("analysis.reject_analysis", "id"), "publication_id": ("analysis.publication", "id"),
}


def normalize(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: normalize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [normalize(v) for v in value]
    return value


def source_key(table, row):
    return canonical([row[k] for k in CATALOG[table]["keys"]])


class ClickHouseSource:
    """Поверхность источника содержит только SELECT с readonly=1."""

    def __init__(self, client):
        self.client = client

    def read(self):
        actual = {r["database"] + "." + r["name"] for r in self.client.query("SELECT database,name FROM system.tables WHERE database IN ('resume','rules','analysis') AND is_temporary=0").named_results()}
        if actual != set(CATALOG):
            raise ApplicationError("SOURCE_SCHEMA_MISMATCH", "Состав прикладных таблиц отличается от проверенного каталога.")
        data = {}
        for table in sorted(CATALOG):
            columns = {r["name"] for r in self.client.query("SELECT name FROM system.columns WHERE database={db:String} AND table={table:String}", parameters={"db": table.split(".")[0], "table": table.split(".")[1]}).named_results()}
            if columns != set(CATALOG[table]["fields"]):
                raise ApplicationError("SOURCE_SCHEMA_MISMATCH", "Неподдержанный набор полей таблицы " + table)
            data[table] = [normalize(dict(r)) for r in self.client.query("SELECT * FROM " + table).named_results()]
        return data


def analyze(data, manifest=None):
    if set(data) != set(CATALOG):
        raise ApplicationError("SOURCE_SCHEMA_MISMATCH", "Нужны все прикладные таблицы источника.")
    index, issues, links = {}, [], []
    for table, rows in data.items():
        for row in rows:
            if set(row) != set(CATALOG[table]["fields"]):
                issues.append({"table": table, "code": "unsupported_fields"})
                continue
            key = source_key(table, row)
            if (table, key) in index:
                issues.append({"table": table, "code": "duplicate_source_key", "key_hash": checksum(key)})
            index[table, key] = row
    for (table, key), row in index.items():
        for field, (target_table, target_field) in PARENTS.items():
            if field not in row or row[field] is None:
                continue
            # В resume.resume resume_id отсутствует; поля имён в других доменах
            # трактуются только по явной схеме, не по эвристике текста.
            if field == "candidate_slug" and not table.startswith(("resume.", "analysis.")):
                continue
            matches = [(t, k) for (t, k), target in index.items() if t == target_table and target[target_field] == row[field]]
            if len(matches) != 1:
                issues.append({"table": table, "code": "broken_or_ambiguous_link", "field": field, "key_hash": checksum(key)})
            else:
                links.append((table, key, field, matches[0][0], matches[0][1]))
        if table.startswith("analysis."):
            for field in ("resume_version", "result_version"):
                if not row.get(field):
                    continue
                matches = [(t, k) for (t, k), target in index.items() if t == "resume.resume" and target["version_label"] == row[field] and target["candidate_slug"] == row.get("candidate_slug")]
                if len(matches) != 1:
                    issues.append({"table": table, "code": "broken_or_ambiguous_version", "field": field, "key_hash": checksum(key)})
                else:
                    links.append((table, key, field, matches[0][0], matches[0][1]))
    tables = {}
    for table in sorted(data):
        rows = sorted(data[table], key=canonical)
        tables[table] = {"count": len(rows), "checksum": checksum(rows), "null_values": sum(v is None for r in rows for v in r.values())}
    groups = {canonical([r["candidate_slug"], r["variant"], r["target_role"]]) for r in data["resume.resume"]}
    report = {"format_version": "1.0", "tables": tables, "rows": len(index), "links": len(links), "issues": issues, "source_hash": checksum(tables), "resume_groups": len(groups), "grouping_policy": "exact_candidate_slug_variant_target_role; null_and_empty_distinct; no_semantic_merging"}
    from foundary.storage.approval import resolve_unavailable
    resolve_unavailable(report, index, manifest)
    report["issues"] = sorted(report["issues"], key=canonical)
    return report, index, links


def copy_rows(db, data, *, stop_after=None, manifest=None):
    report, index, links = analyze(data, manifest)
    if report["issues"]:
        raise ApplicationError("TRANSFER_ANALYSIS_FAILED", "Анализ выявил несопоставленные поля, ключи или связи.")
    copied = 0
    for (table, key), row in sorted(index.items()):
        digest = checksum(row)
        with db.connection(write=True, cutover=False) as conn:
            existing = conn.execute("SELECT checksum FROM legacy_rows WHERE source_table=%s AND source_key=%s", (table, key)).fetchone()
            if existing and existing["checksum"] != digest:
                raise ApplicationError("SOURCE_CHANGED", "Содержание уже перенесённой строки изменилось: " + table, 409)
            conn.execute("INSERT INTO legacy_rows(source_table,source_key,target_id,source_body,checksum) VALUES (%s,%s,%s,%s,%s) ON CONFLICT (source_table,source_key) DO NOTHING", (table, key, str(uuid4()), Jsonb(row), digest))
        copied += 1
        if stop_after and copied >= stop_after:
            raise ApplicationError("TRANSFER_INTERRUPTED", "Проверочное прерывание после зафиксированной порции.", 409)
    with db.connection(write=True, cutover=False) as conn:
        for link in links:
            conn.execute("INSERT INTO legacy_links(source_table,source_key,field,target_table,target_key) VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING", link)
        for item in report["unavailable_references"]:
            key = next(k for t, k in index if t == item["table"] and checksum(k) == item["key_hash"])
            conn.execute("INSERT INTO legacy_unavailable_references(source_table,source_key,field,source_version_label,status,reason,source_hash,approval_hash) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING", (item["table"], key, item["field"], item["source_version_label"], item["status"], item["reason"], report["source_hash"], report["approval_hash"]))
    return report


def verify(db, data, manifest=None):
    from foundary.storage.legacy_resume import verify_projection, resume_group
    report, index, links = analyze(data, manifest)
    issues = list(report["issues"])
    with db.connection() as conn:
        stored = conn.execute("SELECT source_table,source_key,target_id,source_body,checksum FROM legacy_rows").fetchall()
        stored_links = conn.execute("SELECT source_table,source_key,field,target_table,target_key FROM legacy_links").fetchall()
        documents = conn.execute("SELECT source_table,source_key,version_id,canonical_body FROM legacy_documents").fetchall()
        versions = {str(r["version_id"]): r for r in conn.execute("SELECT version_id,body,checksum FROM resume_versions").fetchall()}
        definitions = {str(r["revision_id"]): r["body"] for r in conn.execute("SELECT revision_id,body FROM settings_revisions").fetchall()}
        groups = {r["source_group"]: str(r["resume_id"]) for r in conn.execute("SELECT source_group,resume_id FROM legacy_resume_groups").fetchall()}
        unavailable = conn.execute("SELECT * FROM legacy_unavailable_references ORDER BY source_table,source_key,field").fetchall()
    stored_index = {(r["source_table"], r["source_key"]): r for r in stored}
    if set(stored_index) != set(index):
        issues.append({"code": "row_set_mismatch"})
    for key, row in index.items():
        target = stored_index.get(key)
        if not target or target["source_body"] != row or target["checksum"] != checksum(row):
            issues.append({"code": "content_mismatch", "table": key[0], "key_hash": checksum(key[1])})
    if {tuple(r.values()) for r in stored_links} != set(links):
        issues.append({"code": "link_set_mismatch"})
    actual_unavailable = [{"table": r["source_table"], "key_hash": checksum(r["source_key"]), "field": r["field"], "source_version_label": r["source_version_label"], "status": r["status"], "reason": r["reason"]} for r in unavailable]
    if sorted(actual_unavailable, key=canonical) != sorted(report["unavailable_references"], key=canonical) or any(r["source_hash"] != report["source_hash"] or r["approval_hash"] != report.get("approval_hash") for r in unavailable):
        issues.append({"code": "unavailable_reference_copy_mismatch"})
    mapped = {(r["source_table"], r["source_key"]): r for r in documents}
    expected_docs = {k for k in index if k[0] == "resume.resume"}
    if set(mapped) != expected_docs:
        issues.append({"code": "document_mapping_mismatch"})
    for key, mapping in mapped.items():
        version = versions.get(str(mapping["version_id"]))
        if not version or version["checksum"] != checksum(version["body"]):
            issues.append({"code": "document_checksum_mismatch", "key_hash": checksum(key[1])})
        elif mapping["canonical_body"] != version["body"]:
            issues.append({"code": "document_content_mismatch", "key_hash": checksum(key[1])})
        else:
            body = version["body"]
            definition = definitions.get(body["structure_revision_id"])
            head = index.get(key)
            target_ids = {k: str(r["target_id"]) for k, r in stored_index.items()}
            if not definition or not head or resume_group(head) not in groups:
                issues.append({"code": "projection_context_missing", "key_hash": checksum(key[1])})
            else:
                issues.extend(verify_projection(head, data, target_ids, definition, body, groups[resume_group(head)]))
    report.update(issues=sorted(issues, key=canonical), verified=not issues, mapped_documents=len(mapped), mapped_identifiers=len(stored))
    report["report_hash"] = checksum(report)
    return report


def cutover(db, source, expected_report_hash, *, source_quiesced=False, manifest=None):
    if not source_quiesced:
        raise ApplicationError("SOURCE_NOT_QUIESCED", "Подтвердите остановку старых прикладных записей перед переключением.", 409)
    with db.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (WRITE_LOCK,))
        report = verify(db, source.read(), manifest)
        if not report["verified"] or report["report_hash"] != expected_report_hash:
            raise ApplicationError("CUTOVER_BLOCKED", "Сверка не пройдена либо источник изменился после отчёта.", 409)
        second = analyze(source.read(), manifest)[0]
        if second["source_hash"] != report["source_hash"] or second["issues"]:
            raise ApplicationError("SOURCE_CHANGED", "Источник изменился во время окончательной сверки.", 409)
        conn.execute("UPDATE admin_runtime SET backend='postgres',report_hash=%s,switched_at=now() WHERE singleton", (report["report_hash"],))
    return report
