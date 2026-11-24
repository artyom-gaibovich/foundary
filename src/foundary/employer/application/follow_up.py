"""Подготовка модельной операции и сохранение решения по письму."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from foundary.common import ApplicationError, Audit, canonical, checksum, new_id, require_uuid
from foundary.employer.domain.follow_up import CONTRACT, COVER, INSTRUCTIONS, MAX_LETTER, MAX_MESSAGE, OPERATION, REJECTION, TITLES
from foundary.runs.domain.execution import StageDefinition, assert_request_hash, prepare_operation
from foundary.runs.domain.snapshot import create_snapshot

ACTOR = "local_operator"


@dataclass(frozen=True)
class FollowUpInput:
    request_id: str
    version_id: str
    demand_id: str
    vacancy_key: str
    connection_id: str
    kind: str
    message: str | None = None


class StartFollowUpUseCase:
    def __init__(self, versions, settings, demand, executor, reader, writer):
        self.versions, self.settings, self.demand = versions, settings, demand
        self.executor, self.reader, self.writer = executor, reader, writer

    def execute(self, value: FollowUpInput):
        require_uuid(value.request_id)
        if value.kind not in TITLES or (
            value.kind == REJECTION and (not value.message or not value.message.strip()
                                         or len(value.message) > MAX_MESSAGE or "\x00" in value.message)
        ) or (value.kind == COVER and value.message is not None):
            raise ApplicationError("FOLLOW_UP_INVALID", "Проверьте вид операции и исходное сообщение.")
        digest = checksum(asdict(value))
        existing = self.reader.request(value.request_id)
        if existing:
            assert_request_hash(existing["request_hash"], digest)
            return value.request_id
        version = self.versions.get(value.version_id)
        demand = self.demand.snapshot(value.demand_id)
        vacancy = next((item for item in demand["body"]["vacancies"] if item["key"] == value.vacancy_key), None)
        if vacancy is None:
            raise ApplicationError("VACANCY_NOT_FOUND", "Вакансия отсутствует в сохранённой выборке.", 404)
        definition = self.settings.get(version["structure_revision_id"])["body"]
        executor = self.executor.freeze(value.connection_id, value.kind)
        title = TITLES[value.kind]
        body = {
            "format_version": "1.0", "operation_kind": OPERATION,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source_document": version["body"], "source_files": [], "definition": definition,
            "effective_rules": [], "profile": None, "policy": None,
            "demand": {"snapshot_id": value.demand_id, "checksum": demand["checksum"], "vacancy": vacancy},
            "executor": executor, "response_schema_version": CONTRACT,
        }
        stage_input = {"contract": CONTRACT, "instructions": INSTRUCTIONS[value.kind]}
        if value.kind == REJECTION:
            stage_input["message"] = value.message
        stage = StageDefinition(value.kind, title, canonical(stage_input), "report")
        snapshot = create_snapshot(new_id(), value.request_id, body, ACTOR, title, managed_executor=True)
        operation = prepare_operation(value.request_id, snapshot.snapshot_id, snapshot.checksum,
                                      OPERATION, value.request_id, (stage,), Audit(ACTOR, title))
        return self.writer.launch(value, digest, snapshot, operation)


@dataclass(frozen=True)
class LetterInput:
    operation_id: str
    result_id: str
    expected_revision: int
    text: str


class SaveLetterUseCase:
    def __init__(self, writer):
        self.writer = writer

    def execute(self, value: LetterInput):
        text = value.text
        if not text.strip() or len(text) > MAX_LETTER or "\x00" in text:
            raise ApplicationError("LETTER_INVALID", "Введите текст сопроводительного письма.")
        return self.writer.save_letter(value, text)
