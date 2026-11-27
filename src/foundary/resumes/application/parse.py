"""Запуск долговечной операции разбора с закреплённым источником и структурой."""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

from foundary.common import ApplicationError, Audit, canonical, new_id, require_uuid
from foundary.resumes.domain.intake import LOCAL_OPERATOR, PARSE_CONTRACT, PARSE_OPERATION
from foundary.runs.domain.execution import OperationDefinition, StageDefinition, prepare_operation
from foundary.runs.domain.snapshot import RunSnapshot, create_snapshot

PARSE_KIND = "resume_parse"
PARSE_INSTRUCTIONS = (
    "Разложи исходный текст по выбранной структуре. Используй только явные сведения кандидата. "
    "Не заполняй отсутствующие значения, включая обязательные поля. Сформулируй вопросы для пробелов. "
    "Верни document с полями sections (ключ раздела → массив локальных id) и entities "
    "(массив объектов с полями id, type, values). Связи внутри values задавай массивами локальных id. "
    "Для каждого указанного значения, кроме связей, верни точные цитаты из текста в sources "
    "(массив объектов с полями entity_id, field, quote). Для списка допустимо несколько цитат. "
    "Копируй формулировки из текста. Для многострочного значения можно цитировать соседние абзацы отдельными записями. "
    "Для чисел и дат сохраняй исходный смысл и тип поля. "
    "Questions — массив коротких вопросов оператору на русском языке."
)
MARKDOWN_PARSE_INSTRUCTIONS = (
    " Исходник содержит Markdown. Копируй для quote короткий непрерывный фрагмент, подтверждающий именно это поле. "
    "Сохраняй в цитате обратную косую черту перед экранированной пунктуацией, например position\\:. "
    "В values указывай читаемое значение без служебного экранирования Markdown."
)
REPARSE_INSTRUCTIONS = (
    " В source_document.review замечания к предыдущему разбору. Проверь спорные поля по исходному тексту. "
    "Если подтверждение есть, верни значение и точную цитату. Если сведений нет, оставь вопрос оператору. "
    "Если замечание касается навыков, убери только повторные записи об одном и том же навыке. "
    "Сохрани остальные подтверждённые сведения."
)


class ReviewSettings(Protocol):
    def definition_and_rules(self, profession_id: str, structure_revision_id: str, target: str) -> tuple[dict, list[dict]]: ...


class ImportExecutor(Protocol):
    def freeze(self, connection_id: str, kind: str) -> dict: ...


class ImportOperations(Protocol):
    def launch(self, artifact_id: str | None, draft_id: str | None, snapshot: RunSnapshot,
               operation: OperationDefinition) -> str: ...


class SourceDetails(Protocol):
    def get(self, artifact_id: str) -> dict: ...


class ReviewDrafts(Protocol):
    def draft(self, draft_id: str) -> dict: ...


def import_operation(operation_id, operation_kind, contract, executor, stage, definition, rules, document, files, reason):
    require_uuid(operation_id)
    snapshot_id = new_id()
    snapshot_body = {
        "format_version": "1.0", "operation_kind": operation_kind,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_document": document, "source_files": files, "definition": definition, "effective_rules": rules,
        "profile": None, "policy": None, "demand": None, "executor": executor,
        "response_schema_version": contract,
    }
    snapshot = create_snapshot(snapshot_id, operation_id, snapshot_body, LOCAL_OPERATOR, reason, managed_executor=True)
    operation = prepare_operation(operation_id, snapshot_id, snapshot.checksum, operation_kind, operation_id,
                                  (stage,), Audit(LOCAL_OPERATOR, reason))
    return snapshot, operation


@dataclass(frozen=True)
class ParseResumeInput:
    source_id: str
    profession_id: str
    structure_revision_id: str
    connection_id: str
    request_id: str
    review_draft_id: str | None = None


class ParseResumeUseCase:
    def __init__(self, sources: SourceDetails, settings: ReviewSettings, executor: ImportExecutor,
                 operations: ImportOperations, drafts: ReviewDrafts):
        self.sources, self.settings, self.executor, self.operations = sources, settings, executor, operations
        self.drafts = drafts

    def execute(self, value: ParseResumeInput) -> str:
        source = self.sources.get(value.source_id)
        extraction = source["extraction"]
        if not extraction or extraction["status"] != "extracted":
            raise ApplicationError("TEXT_NOT_FOUND", "Для разбора нужен извлечённый текст. Выберите файл или вставьте текст.")
        provenance = source["provenance"]
        definition, rules = self.settings.definition_and_rules(value.profession_id, value.structure_revision_id,
                                                               provenance["target"])
        document = {"text": extraction["text"]}
        instructions = PARSE_INSTRUCTIONS
        if provenance.get("file_format") == "md":
            instructions += MARKDOWN_PARSE_INSTRUCTIONS
        if value.review_draft_id:
            draft = self.drafts.draft(value.review_draft_id)
            if (str(draft["source_artifact_id"]) != value.source_id
                    or draft["definition"]["revision_id"] != value.structure_revision_id):
                raise ApplicationError("RESUME_REVIEW_MISMATCH", "Черновик относится к другому исходнику или редакции структуры.", 409)
            entities = {item["id"]: item for item in draft["document"]["entities"]}
            findings = []
            for entry in draft["reports"]["deterministic"]["body"]["findings"]:
                if entry["severity"] not in {"fail", "weak"}:
                    continue
                record = entities.get(entry["entity_id"], {})
                record_values = record.get("values", {})
                label = next((record_values[key][:200] for key in ("name", "title", "company", "position")
                              if isinstance(record_values.get(key), str) and record_values[key]), None)
                findings.append({"note": entry["message"], "path": entry["path"],
                                 "record_type": record.get("type"), "record_label": label})
                if len(findings) == 25:
                    break
            document["review"] = {"draft_id": value.review_draft_id, "findings": findings}
            instructions += REPARSE_INSTRUCTIONS
        executor = self.executor.freeze(value.connection_id, PARSE_KIND)
        files = [{**{key: source[key] for key in ("original_name", "media_type", "byte_size", "checksum", "provenance")},
                  "artifact_id": value.source_id, "parser": extraction["parser"], "missing_pages": extraction["missing_pages"]}]
        stage = StageDefinition(PARSE_KIND, "Семантический разбор резюме",
                                canonical({"contract": PARSE_CONTRACT, "instructions": instructions}), "report")
        snapshot, operation = import_operation(
            value.request_id, PARSE_OPERATION, PARSE_CONTRACT, executor, stage, definition, rules,
            document, files, "Повторный разбор по замечаниям" if value.review_draft_id else "Разбор исходного резюме",
        )
        return self.operations.launch(value.source_id, None, snapshot, operation)
