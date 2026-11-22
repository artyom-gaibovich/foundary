"""Проверка и запись предложения в транзакции решения оператора."""

import json
from collections.abc import Callable
from dataclasses import dataclass

from psycopg.types.json import Jsonb

from foundary.common import ApplicationError, canonical
from foundary.settings.application.workspaces import EditSettingsInput, review_pairs
from foundary.settings.domain.design_proposal import check_design, read_proposal, require_base, require_checked
from foundary.settings.domain.workspace import prepare
from foundary.settings.infrastructure.design_session import load_active, load_draft, load_session, target_session
from foundary.settings.infrastructure.workspaces import SETTINGS_LOCK, load_entry


def store_design_result(conn, operation_id, stage_input, result_id, payload):
    target_session(conn, operation_id)
    if payload["proposal"] is None:
        return
    proposal = read_proposal(payload["proposal"])
    if proposal.expected_revision_id != stage_input["expected_revision_id"]:
        raise ApplicationError("EXECUTOR_RESPONSE_INVALID", "Предложение относится к другой базовой редакции.")
    conn.execute("""
        INSERT INTO profession_design_proposals(result_id,operation_id,expected_revision_id,changes)
        VALUES (%s,%s,%s,%s)
    """, (result_id, operation_id, proposal.expected_revision_id, Jsonb(json.loads(proposal.changes_json))))


def load_proposal(conn, operation_id):
    row = conn.execute("""
        SELECT expected_revision_id,changes FROM profession_design_proposals WHERE operation_id=%s
    """, (operation_id,)).fetchone()
    if not row:
        return None
    base = row["expected_revision_id"]
    return read_proposal({"expected_revision_id": str(base) if base else None, "changes": row["changes"]})


def checked_draft(conn, session, proposal, reviews, restored_from=None):
    definition_id = str(session["definition_id"])
    workspace = load_draft(conn, definition_id)
    latest = workspace["latest"] if workspace else None
    if proposal is not None:
        body = proposal.candidate(definition_id, latest)
    else:
        if not latest:
            raise ApplicationError("DESIGN_DRAFT_MISSING", "Сначала сохраните предложение в черновик.", 409)
        source = load_entry(conn, definition_id, restored_from) if restored_from else latest
        body, _ = prepare("profession", source["body"], definition_id, str(source["revision_id"]))
    return body, latest, check_design(body, definition_id, load_active(conn), reviews)


class PostgresDesignCheckReader:
    def __init__(self, db):
        self.db = db

    def check(self, session_id, operation_id, reviews, restored_from):
        with self.db.connection() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            session = load_session(conn, session_id)
            proposal = None
            if operation_id:
                if str(target_session(conn, operation_id)["session_id"]) != session_id:
                    raise ApplicationError("DESIGN_OPERATION_NOT_FOUND", "Операция принадлежит другой сессии.", 404)
                proposal = load_proposal(conn, operation_id)
                if proposal is None:
                    raise ApplicationError("DESIGN_PROPOSAL_MISSING", "У этого ответа нет предложения изменений.", 404)
            body, latest, report = checked_draft(conn, session, proposal, reviews, restored_from)
        return {**report, "before": latest["body"] if latest else None, "after": body}


@dataclass(frozen=True)
class PostgresDesignDecisions:
    db: object
    edit_workspace: Callable

    def accept(self, conn, operation_id, decision):
        selection = json.loads(decision.selection_json)
        if not isinstance(selection, dict) or set(selection) != {"profession_design", "semantic_reviews"} or selection["profession_design"] is not True:
            raise ApplicationError("DECISION_INVALID", "Подтвердите предложение на экране разработки направления.")
        reviews = review_pairs(canonical(selection["semantic_reviews"]))
        session = target_session(conn, operation_id)
        proposal = load_proposal(conn, operation_id)
        if proposal is None:
            return
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (SETTINGS_LOCK,))
        body, _, report = checked_draft(conn, session, proposal, reviews)
        require_checked(report)
        self.edit_workspace(conn, EditSettingsInput(str(session["definition_id"]), "profession", "draft",
                                                    proposal.expected_revision_id, canonical(body),
                                                    decision.audit.actor, decision.audit.reason))

    def approve(self, session_id, expected_revision_id, audit, reviews, restored_from):
        with self.db.connection(write=True) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (SETTINGS_LOCK,))
            session = load_session(conn, session_id)
            body, latest, report = checked_draft(conn, session, None, reviews, restored_from)
            require_base(expected_revision_id, str(latest["revision_id"]))
            if restored_from is None and latest["stage"] != "draft":
                raise ApplicationError("DESIGN_DRAFT_MISSING", "Для утверждения нужна редакция черновика.", 409)
            require_checked(report)
            return self.edit_workspace(conn, EditSettingsInput(
                str(session["definition_id"]), "profession", "active", expected_revision_id, canonical(body),
                audit.actor, audit.reason, restored_from,
            ))
