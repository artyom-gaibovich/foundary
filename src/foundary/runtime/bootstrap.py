"""Корень сборки приложения: конкретные адаптеры подставляются только здесь."""

from dataclasses import dataclass
from foundary.common import ApplicationError
from foundary.resumes.application.accept import AcceptVersionUseCase
from foundary.resumes.application.read import ReadVersionsUseCase
from foundary.resumes.infrastructure.postgres import PostgresVersionReader, PostgresVersionWriter
from foundary.resumes.domain.validation import validate_definition
from foundary.runs.domain.snapshot import safe_context
from foundary.settings.application.revisions import SaveSettingsUseCase, ReadSettingsUseCase
from foundary.settings.infrastructure.postgres import PostgresSettingsWriter, PostgresSettingsReader
from foundary.runs.application.context import SaveSnapshotUseCase, SaveArtifactUseCase, ReadContextUseCase, ReadUnavailableUseCase
from foundary.runs.infrastructure.postgres import PostgresSnapshotWriter, PostgresArtifactWriter, PostgresRunReader
from foundary.files.application.artifacts import SaveFileUseCase, ReadFileUseCase
from foundary.files.infrastructure.local import LocalFileWriter, LocalFileReader
from foundary.demand.application.vacancies import ReadVacanciesUseCase
from foundary.demand.infrastructure.clickhouse import ClickHouseVacancyReader


def validate_settings(kind, revision_id, definition_id, body):
    if kind not in {"structure", "rules", "profile", "profession"} or not isinstance(body, dict):
        raise ApplicationError("SETTINGS_KIND_UNSUPPORTED", "Неподдержанный вид профессиональных настроек.")
    safe_context(body)
    if kind == "structure":
        validate_definition(body)
        if body["revision_id"] != revision_id or body["definition_id"] != definition_id:
            raise ApplicationError("REVISION_CONFLICT", "Идентификаторы редакции не совпадают с содержимым.", 409)


@dataclass(frozen=True)
class Services:
    accept_version: AcceptVersionUseCase
    read_versions: ReadVersionsUseCase
    save_settings: SaveSettingsUseCase
    read_settings: ReadSettingsUseCase
    save_snapshot: SaveSnapshotUseCase
    save_artifact: SaveArtifactUseCase
    read_context: ReadContextUseCase
    save_file: SaveFileUseCase
    read_file: ReadFileUseCase
    read_vacancies: ReadVacanciesUseCase
    read_unavailable: ReadUnavailableUseCase


def build_services(db, files_root):
    settings = PostgresSettingsReader(db)
    reader = PostgresVersionReader(db)
    return Services(AcceptVersionUseCase(settings, PostgresVersionWriter(db), reader), ReadVersionsUseCase(reader), SaveSettingsUseCase(PostgresSettingsWriter(db), validate_settings), ReadSettingsUseCase(settings), SaveSnapshotUseCase(PostgresSnapshotWriter(db)), SaveArtifactUseCase(PostgresArtifactWriter(db)), ReadContextUseCase(PostgresRunReader(db)), SaveFileUseCase(LocalFileWriter(db, files_root)), ReadFileUseCase(LocalFileReader(db, files_root)), ReadVacanciesUseCase(ClickHouseVacancyReader()), ReadUnavailableUseCase(PostgresRunReader(db)))
