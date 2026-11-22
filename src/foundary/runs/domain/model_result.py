"""Версионируемый контракт полезной нагрузки модельных этапов."""

import json

from jsonschema import Draft202012Validator

from foundary.common import ApplicationError, canonical
from foundary.runs.domain.execution import MAX_RESULT_BYTES
from foundary.runs.domain.snapshot import safe_context
from foundary.settings.domain.design_proposal import INTERVIEW_SCHEMA, STAGE_KIND, check_interview_message

OBJECT = {"type": "object"}
ITEMS = {"type": "array", "items": {"type": "object"}}
REFERENCES = {"type": "array", "items": {"type": "string"}}
TEXT = {"type": "string", "minLength": 1}

PAYLOAD_FIELDS = {
    "profession_proposal": {"definition": OBJECT, "rules": ITEMS, "examples": ITEMS,
                            "expected_revision_id": {"type": ["string", "null"]}},
    "resume_parse": {"document": OBJECT, "sources": ITEMS, "questions": REFERENCES},
    "semantic_review": {"findings": ITEMS, "scores": ITEMS},
    "resume_proposal": {"document": OBJECT, "changes": ITEMS, "findings": ITEMS},
    "cover_letter": {"text": TEXT, "references": REFERENCES},
    "rejection_analysis": {"hypotheses": ITEMS, "quotes": REFERENCES},
}
SUPPORTED_KINDS = tuple(PAYLOAD_FIELDS)


def payload_schema(kind, *, interview=False):
    if kind not in PAYLOAD_FIELDS:
        raise ApplicationError("STAGE_UNSUPPORTED", "Модельный исполнитель не поддерживает этот вид этапа.")
    if interview and kind == STAGE_KIND:
        return INTERVIEW_SCHEMA
    fields = PAYLOAD_FIELDS[kind]
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def invalid_result():
    return ApplicationError("EXECUTOR_RESPONSE_INVALID", "Ответ исполнителя не соответствует контракту этапа.")


def validate_payload(kind, payload, *, interview=False):
    if not Draft202012Validator(payload_schema(kind, interview=interview)).is_valid(payload):
        raise invalid_result()
    if interview:
        try:
            check_interview_message(payload)
        except ApplicationError:
            raise invalid_result() from None
    safe_context(payload)
    try:
        canonical(payload)
    except (ValueError, RecursionError):
        raise invalid_result() from None
    return payload


def parse_payload(raw, kind, *, interview=False):
    if not isinstance(raw, str) or len(raw.encode()) > MAX_RESULT_BYTES:
        raise invalid_result()
    raw = raw.strip()
    if raw.startswith("```json\n") and raw.endswith("\n```"):
        raw = raw[8:-4]
    elif raw.startswith("```\n") and raw.endswith("\n```"):
        raw = raw[4:-4]
    try:
        payload = json.loads(raw)
        return validate_payload(kind, payload, interview=interview)
    except (ValueError, RecursionError):
        raise invalid_result() from None
