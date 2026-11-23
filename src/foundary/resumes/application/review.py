"""Операции уточнения, проверки и принятия конкретной редакции исходного резюме."""

from dataclasses import dataclass
from typing import Protocol

from foundary.common import ApplicationError, Audit, canonical, checksum, require_uuid
from foundary.resumes.application.parse import ImportExecutor, ImportOperations, import_operation
from foundary.resumes.domain.input_review import review_gate, semantic_review, semantic_rules
from foundary.resumes.domain.intake import LOCAL_OPERATOR, REVIEW_CONTRACT, REVIEW_OPERATION
from foundary.resumes.domain.revision import revise_resume
from foundary.resumes.domain.version import AcceptedVersion, create_version
from foundary.runs.domain.execution import StageDefinition

REVIEW_KIND = "semantic_review"
REVIEW_INSTRUCTIONS = (
    "Оцени исходную редакцию по каждому правилу из effective_rules. "
    "Детерминированные проверки выполняет приложение. Не переписывай документ и не присваивай ему новые факты. "
    "Scores содержит rule_id и status (pass, weak, fail) для каждого правила ровно один раз. "
    "Findings содержит rule_id и объяснение message на русском языке. При необходимости укажи "
    "entity_id из документа и field из values. Для каждой оценки weak и fail нужно объяснение."
)


class IntakeDrafts(Protocol):
    def draft(self, draft_id: str) -> dict: ...


class ReviewWrites(Protocol):
    def revise(self, previous_id: str, document: dict, questions: tuple[str, ...]) -> str: ...
    def record_human(self, draft_id: str, report_id: str, report: dict, audit: Audit) -> None: ...
    def accept(self, version: AcceptedVersion, decision_id: str, review_hash: str, acknowledge_weak: bool) -> str: ...


def reports_hash(document, reports):
    return checksum({
        "document": checksum(document),
        "reports": {method: {"report_id": str(report["report_id"]), "status": report["body"]["status"]}
                    for method, report in reports.items()},
    })


def acceptance_gate(draft, supplied_hash, acknowledge_weak):
    reports = draft["reports"]
    if reports_hash(draft["document"], reports) != supplied_hash:
        raise ApplicationError("REVIEW_STALE", "Проверки редакции изменились. Перечитайте отчёты.", 409)
    status = review_gate(draft["rules"], reports)
    if status not in {"pass", "weak"}:
        raise ApplicationError("SOURCE_REVIEW_BLOCKED", "Для принятия нужны завершённые проверки без блокирующих замечаний.", 409)
    if status == "weak" and not acknowledge_weak:
        raise ApplicationError("SOURCE_LIMITS_UNCONFIRMED", "Ознакомьтесь с ограничениями перед принятием.", 409)
    return status


@dataclass(frozen=True)
class ReviseResumeInput:
    draft_id: str
    sections: dict
    entities: tuple[dict, ...]
    clarified_questions: tuple[str, ...] = ()
    candidate_confirmation: str | None = None


class ReviseResumeUseCase:
    def __init__(self, reader: IntakeDrafts, writer: ReviewWrites):
        self.reader, self.writer = reader, writer

    def execute(self, value: ReviseResumeInput) -> str:
        draft = self.reader.draft(value.draft_id)
        confirmation = value.candidate_confirmation
        if confirmation is not None and (not confirmation.strip() or len(confirmation) > 2000 or "\x00" in confirmation):
            raise ApplicationError("CONFIRMATION_INVALID", "Укажите ответ кандидата длиной до 2000 символов.")
        document = revise_resume(draft["document"], draft["definition"], value.sections, value.entities, confirmation)
        if not set(value.clarified_questions) <= set(draft["questions"]):
            raise ApplicationError("SOURCE_QUESTIONS_INVALID", "Выберите вопросы из текущего черновика.")
        questions = tuple(question for question in draft["questions"] if question not in value.clarified_questions)
        return self.writer.revise(value.draft_id, document, questions)


@dataclass(frozen=True)
class ReviewResumeInput:
    draft_id: str
    connection_id: str
    request_id: str


class ReviewResumeUseCase:
    def __init__(self, drafts: IntakeDrafts, executor: ImportExecutor, operations: ImportOperations):
        self.drafts, self.executor, self.operations = drafts, executor, operations

    def execute(self, value: ReviewResumeInput) -> str:
        draft = self.drafts.draft(value.draft_id)
        rules = semantic_rules(draft["rules"], "llm")
        if not rules:
            raise ApplicationError("SEMANTIC_REVIEW_INVALID", "Для выбранной структуры предусмотрена ручная проверка.")
        executor = self.executor.freeze(value.connection_id, REVIEW_KIND)
        stage = StageDefinition(REVIEW_KIND, "Смысловая проверка резюме",
                                canonical({"contract": REVIEW_CONTRACT, "instructions": REVIEW_INSTRUCTIONS}), "report")
        snapshot, operation = import_operation(
            value.request_id, REVIEW_OPERATION, REVIEW_CONTRACT, executor, stage, draft["definition"], rules,
            draft["document"], [], "Смысловая проверка исходной редакции",
        )
        artifact_id = str(draft["source_artifact_id"]) if draft["source_artifact_id"] else None
        return self.operations.launch(artifact_id, value.draft_id, snapshot, operation)


@dataclass(frozen=True)
class RecordHumanReviewInput:
    draft_id: str
    report_id: str
    scores: tuple[dict, ...]
    findings: tuple[dict, ...]


class RecordHumanReviewUseCase:
    def __init__(self, drafts: IntakeDrafts, writer: ReviewWrites):
        self.drafts, self.writer = drafts, writer

    def execute(self, value: RecordHumanReviewInput) -> str:
        require_uuid(value.report_id)
        draft = self.drafts.draft(value.draft_id)
        report = semantic_review(draft["document"], draft["rules"],
                                 {"scores": value.scores, "findings": value.findings}, "human")
        self.writer.record_human(value.draft_id, value.report_id, report, Audit(LOCAL_OPERATOR, "Ручная входная проверка"))
        return value.report_id


@dataclass(frozen=True)
class AcceptResumeInput:
    draft_id: str
    decision_id: str
    review_hash: str
    acknowledge_weak: bool
    reason: str


class AcceptResumeUseCase:
    def __init__(self, drafts: IntakeDrafts, writer: ReviewWrites):
        self.drafts, self.writer = drafts, writer

    def execute(self, value: AcceptResumeInput) -> str:
        require_uuid(value.decision_id)
        draft = self.drafts.draft(value.draft_id)
        acceptance_gate(draft, value.review_hash, value.acknowledge_weak)
        parent = draft["parent_version_id"]
        doc = draft["document"]
        version = create_version(doc, draft["definition"], Audit(LOCAL_OPERATOR, value.reason),
                                 str(parent) if parent else None, (doc["resume_id"], doc["candidate_id"]) if parent else None)
        return self.writer.accept(version, value.decision_id, value.review_hash, value.acknowledge_weak)
