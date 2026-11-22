"""Эталонные документы каждого формата и ошибки извлечения."""

from io import BytesIO
from zipfile import ZipFile

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from foundary.common import ApplicationError
from foundary.resumes.application.extraction import validate_input
from foundary.resumes.infrastructure.extraction_worker import IsolatedResumeTextExtractor


def make_docx():
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
          <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
          </Types>""")
        archive.writestr("word/document.xml", """<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
          <w:body><w:p><w:r><w:t>Инженер</w:t></w:r></w:p>
          <w:tbl><w:tr><w:tc><w:p><w:r><w:t>Проект</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
          </w:body></w:document>""")
    return buffer.getvalue()


def make_pdf(*, text=True, pages=2):
    writer = PdfWriter()
    first = writer.add_blank_page(width=300, height=200)
    if text:
        first[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({
                NameObject("/F1"): DictionaryObject({
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }),
            }),
        })
        content = DecodedStreamObject()
        content.set_data(b"BT /F1 14 Tf 20 100 Td (Engineer) Tj ET")
        first[NameObject("/Contents")] = writer._add_object(content)
    for _ in range(pages - 1):
        writer.add_blank_page(width=300, height=200)
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


@pytest.mark.parametrize(("name", "mime", "content", "expected", "pages"), [
    ("cv.txt", "text/plain", "Инженер".encode("utf-8-sig"), "Инженер", ()),
    ("cv.md", "text/markdown", "# Инженер".encode(), "# Инженер", ()),
    ("cv.pdf", "application/pdf", make_pdf(), "Engineer", (2,)),
    ("cv.docx", "", make_docx(), "Инженер\nПроект", ()),
    ("cv.html", "text/html", b"<p>Engineer</p><script>ignore()</script><table><tr><td>Go</td><td>Python</td></tr></table>", "Engineer\nGo\tPython", ()),
])
def test_supported_extraction(name, mime, content, expected, pages):
    result = IsolatedResumeTextExtractor().extract(validate_input(name, mime, content), content)
    assert result.text == expected
    assert result.missing_pages == pages
    assert result.parser


@pytest.mark.parametrize(("file_format", "content", "code"), [
    ("txt", b" " * (200_000 + 1), "TEXT_TOO_LONG"),
    ("txt", b" \n", "TEXT_NOT_FOUND"),
    ("txt", b"\xff", "FILE_CONTENT_INVALID"),
    ("docx", b"PK\x03\x04unreadable", "FILE_CONTENT_INVALID"),
    ("pdf", b"%PDF-1.5\ncorrupt", "FILE_CONTENT_INVALID"),
    ("pdf", make_pdf(text=False), "TEXT_NOT_FOUND"),
    ("pdf", make_pdf(pages=101), "PDF_PAGE_LIMIT_EXCEEDED"),
])
def test_extraction_errors(file_format, content, code):
    with pytest.raises(ApplicationError) as error:
        IsolatedResumeTextExtractor().extract(file_format, content)
    assert error.value.code == code


def test_validate_file_limit_and_mime_type():
    with pytest.raises(ApplicationError) as too_large:
        validate_input("cv.pdf", "application/pdf", b" " * (10 * 1024**2 + 1))
    assert (too_large.value.code, too_large.value.status) == ("FILE_TOO_LARGE", 413)
    with pytest.raises(ApplicationError) as wrong_type:
        validate_input("cv.pdf", "text/html", b"file")
    assert wrong_type.value.code == "FILE_TYPE_MISMATCH"
