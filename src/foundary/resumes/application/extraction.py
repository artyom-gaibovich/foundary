"""Контракт извлечения текста из исходного материала резюме."""

from dataclasses import dataclass
from typing import Protocol

from foundary.common import ApplicationError

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_TEXT_LENGTH = 200_000
FORMATS = {
    "txt": ("text/plain",),
    "md": ("text/markdown", "text/plain", "text/x-markdown"),
    "html": ("text/html",),
    "pdf": ("application/pdf",),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document",),
}


@dataclass(frozen=True)
class ExtractedResumeText:
    text: str
    parser: str
    missing_pages: tuple[int, ...] = ()


class ResumeTextExtractor(Protocol):
    def extract(self, file_format: str, content: bytes) -> ExtractedResumeText: ...


def validate_input(name: str, media_type: str, content: bytes) -> str:
    if len(content) > MAX_FILE_BYTES:
        raise ApplicationError("FILE_TOO_LARGE", "Размер файла превышает 10 MiB.", 413)
    if "\x00" in name + media_type:
        raise ApplicationError("FILE_TYPE_MISMATCH", "Проверьте имя и тип исходного файла.")
    file_format = name.rpartition(".")[2].lower()
    if "." not in name or file_format not in FORMATS:
        raise ApplicationError("FILE_FORMAT_UNSUPPORTED", "Выберите файл TXT, MD, PDF, DOCX или HTML.")
    media_type = media_type.split(";", 1)[0].strip().lower()
    if media_type and media_type not in (*FORMATS[file_format], "application/octet-stream"):
        raise ApplicationError("FILE_TYPE_MISMATCH", "Тип файла не совпадает с его расширением.")
    return file_format


def checked_text(text: str) -> str:
    if len(text) > MAX_TEXT_LENGTH:
        raise ApplicationError("TEXT_TOO_LONG", "Текст превышает 200 000 символов.")
    if "\x00" in text:
        raise ApplicationError("FILE_CONTENT_INVALID", "Текст содержит недопустимые двоичные данные.")
    text = text.strip()
    if not text:
        raise ApplicationError("TEXT_NOT_FOUND", "Извлекаемый текст отсутствует. Вставьте распознанный текст или выберите другой файл.")
    return text
