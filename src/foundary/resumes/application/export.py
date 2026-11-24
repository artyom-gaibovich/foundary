"""Предпросмотр и выпуск файлов из неизменяемой принятой версии."""

from dataclasses import asdict
import logging

from foundary.common import ApplicationError
from foundary.resumes.domain.presentation import build_presentation


FORMATS = {
    "markdown": ("md", "text/markdown"),
    "pdf": ("pdf", "application/pdf"),
    "docx": ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
}
logger = logging.getLogger(__name__)


class ResumeExport:
    def __init__(self, versions, settings, formats, artifacts):
        self.versions = versions
        self.settings = settings
        self.formats = formats
        self.artifacts = artifacts

    def _blocks(self, version_id):
        version = self.versions.get(version_id)
        definition = self.settings.get(str(version["structure_revision_id"]))["body"]
        return definition, build_presentation(definition, version["body"])

    def _check(self, definition, name, blocks):
        if name not in FORMATS or name not in definition["presentations"]:
            raise ApplicationError("EXPORT_FORMAT_UNSUPPORTED", "Для редакции направления этот формат не предусмотрен.")
        return self._render_action(self.formats.check, name, blocks)

    @staticmethod
    def _render_action(action, name, blocks):
        try:
            return action(name, blocks)
        except ApplicationError:
            raise
        except Exception as error:
            logger.warning("Сбой рендера %s (%s)", name, type(error).__name__)
            raise ApplicationError("EXPORT_RENDER_FAILED", "Не удалось сформировать файл. Проверьте доступность рендера и шрифта.", 503) from None

    def preview(self, version_id):
        definition, blocks = self._blocks(version_id)
        formats = {}
        for name in FORMATS:
            try:
                notice = self._check(definition, name, blocks)
                formats[name] = {"available": True, "message": notice}
            except ApplicationError as error:
                formats[name] = {"available": False, "code": error.code, "message": error.message}
        return {"version_id": version_id, "blocks": [asdict(block) for block in blocks], "formats": formats}

    def render(self, version_id, name):
        definition, blocks = self._blocks(version_id)
        self._check(definition, name, blocks)
        return self._render_action(self.formats.render, name, blocks)

    def issue(self, version_id, name):
        content = self.render(version_id, name)
        extension, media_type = FORMATS[name]
        return self.artifacts.append(version_id, name, f"resume-{version_id}.{extension}", media_type, content)

    def list(self, version_id):
        self.versions.get(version_id)
        return self.artifacts.list(version_id)

    def download(self, version_id, artifact_id):
        return self.artifacts.read(version_id, artifact_id)
