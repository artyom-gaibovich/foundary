"""Подготовка и привязка операции к реплике в одной транзакции PostgreSQL."""

from datetime import datetime, timezone

from foundary.common import ApplicationError, canonical, new_id
from foundary.resumes.domain.grammar import SCHEMA
from foundary.runs.domain.execution import StageDefinition, prepare_operation
from foundary.runs.domain.snapshot import create_snapshot
from foundary.settings.domain.design_proposal import (
    INTERVIEW_CONTRACT, OPERATION_KIND, STAGE_KIND, require_base, settings_layers,
)
from foundary.settings.domain.rules import DETECTORS, DIMENSIONS, GENERAL_RULES, IT_RULES, METHODS, SYSTEM_RULES
from foundary.settings.infrastructure.design_session import load_active, load_draft, load_messages, load_session
from foundary.settings.infrastructure.workspaces import SETTINGS_LOCK


def find_message(messages, value):
    for message in messages:
        if str(message["message_id"]) == value.message_id:
            return message
    raise ApplicationError("DESIGN_MESSAGE_NOT_FOUND", "Реплика не найдена в этой сессии.", 404)


def launched(message, value):
    if not message["operation_id"]:
        return False
    if (message["connection_id"], message["base_revision_id"], message["source_version_id"]) != (
        value.connection_id, value.expected_revision_id, value.source_version_id,
    ):
        raise ApplicationError("REQUEST_MISMATCH", "Реплика уже запущена с другим контекстом. Отправьте новую реплику.", 409)
    return True


class PostgresDesignRunReader:
    def __init__(self, db):
        self.db = db

    def launched(self, value):
        with self.db.connection() as conn:
            messages = load_messages(conn, value.session_id)
            return launched(find_message(messages, value), value)


class PostgresDesignRunWriter:
    def __init__(self, db, persist_operation, methodology):
        self.db = db
        self.persist_operation = persist_operation
        self.methodology = methodology

    def launch(self, value, executor, source, audit):
        with self.db.connection(write=True) as conn:
            session = load_session(conn, value.session_id, lock=True)
            messages = load_messages(conn, value.session_id)
            message = find_message(messages, value)
            if launched(message, value):
                return
            if any(entry["operation_id"] and entry["status"] not in {"succeeded", "cancelled"} for entry in messages):
                raise ApplicationError("DESIGN_OPERATION_PENDING", "Завершите, повторите или отмените предыдущую реплику.", 409)
            if messages[-1]["message_id"] != message["message_id"]:
                raise ApplicationError("DESIGN_MESSAGE_STALE", "Запустите последнюю сохранённую реплику.", 409)
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (SETTINGS_LOCK,))
            workspace = load_draft(conn, session["definition_id"])
            latest = workspace["latest"] if workspace else None
            require_base(value.expected_revision_id, str(latest["revision_id"]) if latest else None)
            body = latest["body"] if latest else None
            registry = load_active(conn)
            current_layers = settings_layers(body, str(session["definition_id"]), registry) if body else []
            inherited = [{"name": layer.source, "kind": layer.kind, "rules": layer.rules}
                         for layer in current_layers if layer.kind == "parent"]
            packs = [{"name": entry["body"]["label"], "kind": entry["body"]["placement"], "rules": entry["body"]["rules"]}
                     for entry in registry if entry["kind"] == "rule_pack"]
            conversation = []
            for entry in messages:
                conversation.append({"role": "operator", "text": entry["text"]})
                if entry["answer"]:
                    conversation.append({"role": "assistant", "text": entry["answer"], "decision": entry["decision"]})
            context = {
                "contract": INTERVIEW_CONTRACT,
                "session_title": session["title"],
                "definition_id": str(session["definition_id"]),
                "expected_revision_id": value.expected_revision_id,
                "conversation": conversation,
                "draft": body,
                "grammar": SCHEMA["$defs"],
                "scope_dimensions": DIMENSIONS,
                "check_methods": METHODS,
                "detectors": DETECTORS,
                "rule_layers": [
                    {"name": "Системные инварианты", "kind": "system", "rules": list(SYSTEM_RULES + IT_RULES)},
                    {"name": "Общий реестр", "kind": "general", "rules": list(GENERAL_RULES)},
                    *inherited, *packs,
                ],
                "parent_options": [{"definition_id": str(entry["definition_id"]), "label": entry["body"]["structure"]["label"]}
                                   for entry in registry if entry["kind"] == "profession" and entry["definition_id"] != session["definition_id"]],
                "methodology": self.methodology,
            }
            snapshot_id = new_id()
            snapshot_body = {
                "format_version": "1.0", "operation_kind": OPERATION_KIND,
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "source_document": source, "source_files": [],
                "definition": body["structure"] if body else None,
                "effective_rules": body["rules"] if body else [],
                "profile": None, "policy": None, "demand": None, "executor": executor,
                "response_schema_version": INTERVIEW_CONTRACT,
            }
            snapshot = create_snapshot(snapshot_id, value.message_id, snapshot_body, audit.actor, audit.reason,
                                       managed_executor=True)
            stages = (StageDefinition(STAGE_KIND, "Ответ помощника", canonical(context), "report"),)
            operation = prepare_operation(value.message_id, snapshot_id, snapshot.checksum, OPERATION_KIND,
                                          value.message_id, stages, audit)
            self.persist_operation(conn, snapshot, operation)
            conn.execute("""
                UPDATE profession_design_messages SET operation_id=%s WHERE message_id=%s
            """, (operation.operation_id, value.message_id))
