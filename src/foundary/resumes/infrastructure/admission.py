"""Проверка принятого основания перед созданием операции адаптации."""

from foundary.common import ApplicationError, checksum, require_uuid


def tracked_source(conn, version_id, resume_id):
    try:
        require_uuid(version_id)
    except ApplicationError:
        version_id = None
    return conn.execute("""
        SELECT 1 FROM resume_review_drafts WHERE draft_id=%s
        UNION ALL
        SELECT 1 FROM file_artifacts
        WHERE provenance->>'contract' = 'resume-source/1' AND provenance->>'kind' IN ('resume_upload','resume_pasted_text')
          AND provenance->>'resume_id'=%s
        LIMIT 1
        """, (version_id, resume_id)).fetchone()


def refuse_direct_source_acceptance(conn, version):
    if tracked_source(conn, version.version_id, version.resume_id):
        raise ApplicationError("SOURCE_REVIEW_BLOCKED", "Исходную версию нужно принять в рабочей области входной проверки.", 409)


def require_reviewed_source(conn, operation_type, snapshot_body):
    document = snapshot_body["source_document"]
    if operation_type != "adaptation" or not isinstance(document, dict):
        return
    version_id, resume_id = document.get("version_id"), document.get("resume_id")
    if not isinstance(version_id, str) or not isinstance(resume_id, str) or not tracked_source(conn, version_id, resume_id):
        return
    accepted = conn.execute("""
        SELECT v.checksum FROM accepted_resume_inputs a JOIN resume_versions v USING(version_id)
        WHERE v.version_id::text=%s
        """, (version_id,)).fetchone()
    if not accepted or accepted["checksum"] != checksum(document):
        raise ApplicationError("SOURCE_REVIEW_BLOCKED", "Для адаптации выберите принятую исходную версию с пройденной входной проверкой.", 409)
