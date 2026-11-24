"""Проверка содержания, форматов и хранения выпусков принятого резюме."""

from io import BytesIO
import re

from docx import Document
from pypdf import PdfReader
import pytest

from foundary.common import Audit, canonical, checksum, new_id
from foundary.resumes.domain.presentation import build_presentation
from foundary.resumes.domain.version import create_version
from foundary.resumes.infrastructure.export_formats import ExportFormats, render_markdown
from foundary.resumes.infrastructure.postgres import PostgresVersionWriter
from foundary.settings.domain.revision import SettingsRevision
from foundary.settings.infrastructure.postgres import PostgresSettingsWriter

from test_resume_import import client_for


AUDIT = Audit("test", "Синтетическая версия для выпуска")


def accept_fixture(db, definition, document):
    revision = SettingsRevision(definition["revision_id"], definition["definition_id"], "profession",
                                canonical(definition), checksum(definition), AUDIT)
    PostgresSettingsWriter(db).append(revision)
    PostgresVersionWriter(db).append(create_version(document, definition, AUDIT))
    return f"/api/versions/{document['version_id']}/exports"


def normalized(text):
    return re.sub(r"\s+", "", text)


def test_markdown_and_presentation_follow_profession_order(contracts):
    for definition, document in contracts:
        blocks = build_presentation(definition, document)
        assert [block.text for block in blocks if block.kind == "heading" and block.level == 1] == [
            section["label"] for section in definition["sections"] if document["sections"][section["key"]]
        ]
        markdown = render_markdown(blocks).decode()
        assert all(f"{entity['id']}" not in markdown for entity in document["entities"])
        assert any(block.kind == "bullet_list" for block in blocks)
    assert any(block.kind == "link" for block in blocks)


def test_preview_and_retained_exports_share_selected_version(db, tmp_path, contracts):
    definition, document = contracts[1]
    for entity in document["entities"]:
        if entity["type"] == "course":
            entity["values"]["audience"] = "Начало раздела " + "Учебная методика для занятий. " * 340 + "Конец раздела"
            break
    else:
        pytest.fail("В синтетическом резюме требуется профессиональный раздел преподавателя.")
    base = accept_fixture(db, definition, document)
    with client_for(db, tmp_path) as client:
        preview = client.get(base + "/preview")
        assert preview.status_code == 200, preview.text
        assert preview.json()["version_id"] == document["version_id"]
        assert all(item["available"] for item in preview.json()["formats"].values()), preview.text[:600]
        assert client.post(f"/api/versions/{new_id()}/exports/pdf").status_code == 404
        pdf_preview = client.get(base + "/preview/pdf")
        assert pdf_preview.status_code == 200
        assert not client.get(base).json()["exports"]
        artifacts = {}
        for name in ("markdown", "pdf", "docx"):
            result = client.post(f"{base}/{name}")
            assert result.status_code == 201, result.text
            artifacts[name] = result.json()["artifact_id"]

    with client_for(db, tmp_path) as restarted:
        listing = restarted.get(base).json()["exports"]
        assert {row["artifact_id"] for row in listing} == set(artifacts.values())
        files = {name: restarted.get(f"{base}/{artifact}/download").content for name, artifact in artifacts.items()}
        assert restarted.get(f"/api/versions/{new_id()}/exports/{artifacts['pdf']}/download").status_code == 404

    expected = normalized("".join(block.content for block in build_presentation(definition, document)))
    pdf = PdfReader(BytesIO(files["pdf"]))
    assert len(pdf.pages) >= 2
    pdf_text = "".join(page.extract_text() for page in pdf.pages)
    assert normalized(pdf_text.replace("Продолжение\n", "").replace("•", "")) == expected
    preview_pdf = PdfReader(BytesIO(pdf_preview.content))
    assert [page.extract_text() for page in preview_pdf.pages] == [page.extract_text() for page in pdf.pages]
    word = Document(BytesIO(files["docx"]))
    assert normalized("".join(paragraph.text for paragraph in word.paragraphs)) == expected
    assert {paragraph.style.name for paragraph in word.paragraphs} >= {"Heading 1", "Heading 2", "List Bullet", "Normal"}
    markdown = files["markdown"].decode()
    markdown_text = re.sub(r"(?m)^#{1,6} |^- ", "", markdown)
    markdown_text = re.sub(r"\\([^\w\s])", r"\1", markdown_text)
    assert normalized(markdown_text) == expected


def test_render_failure_and_unsupported_format_leave_artifacts_intact(db, tmp_path, contracts, monkeypatch):
    definition, document = contracts[0]
    definition["presentations"].remove("docx")
    base = accept_fixture(db, definition, document)
    with client_for(db, tmp_path) as client:
        assert client.post(base + "/markdown").status_code == 201
        assert not client.get(base + "/preview").json()["formats"]["docx"]["available"]
        assert client.post(base + "/docx").json()["code"] == "EXPORT_FORMAT_UNSUPPORTED"
        previous = client.get(base).json()

        def broken(self, name, blocks):
            raise OSError("Сбой рендера")

        monkeypatch.setattr(ExportFormats, "render", broken)
        failure = client.post(base + "/pdf")
        assert failure.status_code == 503
        assert failure.json()["code"] == "EXPORT_RENDER_FAILED"
        assert client.get(base).json() == previous
        version = client.get(f"/api/versions/{document['version_id']}").json()
        assert version["body"] == document
