"""Событие явного принятия результата для другого предметного модуля."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ResumeResultAccepted:
    operation_id: str
    decision_id: str
    request_hash: str
    payload_json: str
