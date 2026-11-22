"""Сохранение, извлечение и чтение материалов импорта резюме."""

from dataclasses import asdict, dataclass
from typing import Protocol

from foundary.common import ApplicationError, canonical, new_id, require_uuid
from foundary.files.domain.artifact import FileWriteRepository, create_file
from foundary.resumes.application.extraction import ResumeTextExtractor, checked_text, validate_input

RESUME_SOURCE_KINDS = {"resume_upload", "resume_pasted_text"}


class ResumeSources(Protocol):
    def get(self, artifact_id: str) -> dict: ...
    def list(self) -> list[dict]: ...


class ExtractionResults(Protocol):
    def record(self, artifact_id: str, result: dict) -> None: ...


class SourceContents(Protocol):
    def read(self, artifact_id: str) -> tuple[dict, bytes]: ...


@dataclass(frozen=True)
class ImportSourceInput:
    content: bytes
    name: str
    media_type: str
    candidate_label: str
    target: str
    candidate_id: str | None = None
    pasted_from: str | None = None
    pasted: bool = False


class ImportResumeSourceUseCase:
    def __init__(self, files: FileWriteRepository, sources: ResumeSources):
        self.files, self.sources = files, sources

    def execute(self, value: ImportSourceInput) -> str:
        file_format = validate_input(value.name, value.media_type, value.content)
        label, target = value.candidate_label.strip(), value.target.strip()
        candidate_id, resume_id = value.candidate_id or new_id(), new_id()
        if value.pasted:
            checked_text(value.content.decode("utf-8"))
        if value.pasted_from:
            if not value.pasted:
                raise ApplicationError("SOURCE_INVALID", "Связать с исходником можно только вставленный текст.")
            parent = self.sources.get(value.pasted_from)["provenance"]
            candidate_id, resume_id = parent["candidate_id"], parent["resume_id"]
            label, target = parent["candidate_label"], parent["target"]
        require_uuid(candidate_id)
        if not label or len(label) > 200 or len(target) > 200 or "\x00" in label + target:
            raise ApplicationError("CANDIDATE_INVALID", "Укажите имя кандидата и проверьте длину цели.")
        provenance = {
            "kind": "resume_pasted_text" if value.pasted else "resume_upload",
            "contract": "resume-source/1",
            "candidate_id": candidate_id, "resume_id": resume_id, "candidate_label": label,
            "target": target, "file_format": file_format, "pasted_from": value.pasted_from,
        }
        artifact = create_file(value.content, value.name, value.media_type, canonical(provenance))
        self.files.append(artifact, value.content)
        return artifact.artifact_id


class ExtractResumeSourceUseCase:
    def __init__(self, sources: ResumeSources, files: SourceContents, results: ExtractionResults,
                 extractor: ResumeTextExtractor):
        self.sources, self.files, self.results, self.extractor = sources, files, results, extractor

    def execute(self, artifact_id: str) -> dict:
        source = self.sources.get(artifact_id)
        if source["extraction"] is not None:
            return source
        _, content = self.files.read(artifact_id)
        try:
            output = self.extractor.extract(source["provenance"]["file_format"], content)
            result = {"status": "extracted", **asdict(output)}
        except ApplicationError as error:
            if error.status >= 500:
                raise
            result = {"status": "error", "code": error.code, "message": error.message}
        self.results.record(artifact_id, result)
        return self.sources.get(artifact_id)
