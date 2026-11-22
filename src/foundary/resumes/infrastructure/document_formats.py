"""Извлечение локального текста из форматов резюме без сетевых обращений."""

from html.parser import HTMLParser
from io import BytesIO
from pathlib import PurePosixPath
import re
import stat
import xml.etree.ElementTree as ET
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from foundary.common import ApplicationError
from foundary.resumes.application.extraction import ExtractedResumeText, MAX_TEXT_LENGTH, checked_text

WORD_NAMESPACES = {
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "http://purl.oclc.org/ooxml/wordprocessingml/main",
}
WORD_DOCUMENT = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
HTML_BLOCKS = frozenset("address article aside blockquote br dd div dl dt footer h1 h2 h3 h4 h5 h6 header hr li main ol p pre section table tr ul".split())
HTML_HIDDEN = frozenset({"script", "style", "form", "template", "iframe", "object", "head", "noscript"})
XML_DECLARATIONS = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
HTML_CHARSET = re.compile(rb"<meta\s[^>]*?charset\s*=\s*['\"]?([\w-]+)", re.IGNORECASE)
HTML_ENCODINGS = {"utf-8", "utf8", "windows-1251", "windows-1252", "iso-8859-1", "iso-8859-5", "koi8-r"}


def invalid_file(message="Файл повреждён или его содержание не соответствует формату."):
    return ApplicationError("FILE_CONTENT_INVALID", message)


def utf8(content):
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise invalid_file("Сохраните текстовый файл в кодировке UTF-8.") from None


class ResumeHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = []
        self.has_markup = False

    def handle_decl(self, decl):
        self.has_markup |= decl.lower() == "doctype html"

    def handle_starttag(self, tag, attrs):
        self.has_markup = True
        if tag in HTML_HIDDEN:
            self.hidden.append(tag)
        elif not self.hidden and tag in HTML_BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
        elif tag in HTML_BLOCKS:
            self.parts.append("\n")
        elif tag in {"td", "th"}:
            self.parts.append("\t")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(re.sub(r"\s+", " ", data))


def html_text(content):
    parser = ResumeHTMLParser()
    charset = HTML_CHARSET.search(content[:4096])
    encoding = charset[1].decode("ascii").lower() if charset else "utf-8"
    if encoding not in HTML_ENCODINGS:
        raise invalid_file("Сохраните HTML в кодировке UTF-8.")
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    elif encoding in {"utf-8", "utf8"} or content.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-sig"
    parser.feed(content.decode(encoding))
    parser.close()
    if not parser.has_markup:
        raise invalid_file("В файле отсутствует разметка HTML.")
    return "\n".join(line.strip() for line in "".join(parser.parts).splitlines() if line.strip())


def safe_xml(archive, name):
    data = archive.read(name)
    if XML_DECLARATIONS.search(data.replace(b"\x00", b"")):
        raise invalid_file("XML документа содержит неподдерживаемое объявление.")
    return ET.fromstring(data)


def validate_docx_entries(archive):
    entries = archive.infolist()
    total_size = sum(item.file_size for item in entries)
    if len(entries) > 1000 or total_size > 50 * 1024 * 1024:
        raise ApplicationError("DOCX_LIMIT_EXCEEDED", "DOCX превышает 1 000 записей или 50 MiB после распаковки.")
    names = set()
    for item in entries:
        name = item.filename
        path = PurePosixPath(name)
        if (name in names or path.is_absolute() or ".." in name.split("/") or "\\" in name
                or ":" in name or name != item.orig_filename
                or stat.S_ISLNK(item.external_attr >> 16) or item.flag_bits & 1
                or item.compress_type not in (ZIP_STORED, ZIP_DEFLATED)):
            raise invalid_file("DOCX содержит неподдерживаемую запись архива.")
        if "vbaproject" in name.lower() or "vbadata" in name.lower():
            raise invalid_file("DOCX с макросами не поддерживается.")
        names.add(name)


def docx_text(content):
    if not content.startswith(b"PK\x03\x04"):
        raise invalid_file()
    with ZipFile(BytesIO(content)) as archive:
        validate_docx_entries(archive)
        types = safe_xml(archive, "[Content_Types].xml")
        if not any(item.get("PartName") == "/word/document.xml" and item.get("ContentType") == WORD_DOCUMENT
                   for item in types) or any("macroenabled" in item.get("ContentType", "").lower() for item in types):
            raise invalid_file("Ожидается документ DOCX без макросов.")
        root = safe_xml(archive, "word/document.xml")
    namespace, _, tag = root.tag.partition("}")
    if namespace[1:] not in WORD_NAMESPACES or tag != "document":
        raise invalid_file()
    word = namespace + "}"
    body = root.find(word + "body")
    if body is None:
        raise invalid_file()
    parts = []
    length = 0
    word_content = {word + "t": "", word + "tab": "\t", word + "br": "\n"}
    for paragraph in body.iter(word + "p"):
        line = "".join((node.text or "") if node.tag == word + "t" else word_content[node.tag]
                       for node in paragraph.iter() if node.tag in word_content)
        length += len(line) + bool(parts)
        if length > MAX_TEXT_LENGTH:
            raise ApplicationError("TEXT_TOO_LONG", "Текст превышает 200 000 символов.")
        parts.append(line)
    return "\n".join(parts)


def pdf_text(content):
    from pypdf import PdfReader, __version__

    if not content.startswith(b"%PDF-"):
        raise invalid_file()
    with PdfReader(BytesIO(content), strict=True) as reader:
        if reader.is_encrypted:
            raise invalid_file("Зашифрованный PDF не поддерживается.")
        if len(reader.pages) > 100:
            raise ApplicationError("PDF_PAGE_LIMIT_EXCEEDED", "PDF содержит больше 100 страниц.")
        missing = []
        parts = []
        length = 0
        for number, page in enumerate(reader.pages, 1):
            text = page.extract_text().strip()
            if not text:
                missing.append(number)
                continue
            length += len(text) + 2 * bool(parts)
            if length > MAX_TEXT_LENGTH:
                raise ApplicationError("TEXT_TOO_LONG", "Текст превышает 200 000 символов.")
            parts.append(text)
    return ExtractedResumeText(checked_text("\n\n".join(parts)), "pypdf/" + __version__, tuple(missing))


def extract(file_format, content):
    if file_format == "pdf":
        return pdf_text(content)
    parsers = {"txt": utf8, "md": utf8, "html": html_text, "docx": docx_text}
    if content.startswith((b"%PDF-", b"PK\x03\x04", b"\x7fELF", b"MZ\x90\x00")) and file_format != "docx":
        raise invalid_file()
    return ExtractedResumeText(checked_text(parsers[file_format](content)), f"foundary-{file_format}/1")
