"""Рендеры Markdown, PDF и DOCX из общего потока блоков."""

from functools import lru_cache
from io import BytesIO
import os
from pathlib import Path
import re
from threading import Lock

from foundary.common import ApplicationError


NOTO = "Noto Sans"
FONT_DIRECTORY = "/usr/share/fonts/truetype/noto"
PDF_LOCK = Lock()


def markdown_heading(text, level):
    return "#" * min(level, 6) + " " + text


def markdown_bullet(text):
    return "- " + text.replace("\n", "\n  ")


def render_markdown(blocks):
    lines = []
    previous = None
    for block in blocks:
        text = re.sub(r"([!\"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~])", r"\\\1", block.content)
        if block.kind == "heading":
            text = markdown_heading(text.replace("\n", " "), block.level)
        if block.kind == "bullet_list":
            text = markdown_bullet(text)
        if lines and (block.kind != "bullet_list" or previous != "bullet_list"):
            lines.append("")
        lines.append(text)
        previous = block.kind
    return ("\n".join(lines) + "\n").encode()


@lru_cache(maxsize=4)
def pdf_fonts(directory):
    from reportlab.pdfbase.pdfmetrics import registerFont
    from reportlab.pdfbase.ttfonts import TTFont

    fonts = tuple(TTFont(f"{NOTO}-{style}", str(Path(directory) / f"NotoSans-{style}.ttf"))
                  for style in ("Regular", "Bold"))
    for font in fonts:
        registerFont(font)
    return fonts


def checked_fonts(blocks):
    directory = os.environ.get("FOUNDARY_EXPORT_FONT_DIR", FONT_DIRECTORY)
    regular, bold = pdf_fonts(directory)
    for block in blocks:
        font = bold if block.kind == "heading" else regular
        unsupported = next((char for char in block.content if char not in "\n\t"
                            and ord(char) not in font.face.charToGlyph), None)
        if unsupported:
            raise ApplicationError("EXPORT_UNREPRESENTABLE", f"Шрифт PDF не поддерживает символ U+{ord(unsupported):04X}.",
                                   details=({"entity_id": block.entity_id, "field": block.field},))
    return regular, bold


def wrap_line(text, widths, size, max_width):
    """Переносит по пробелам и разбивает токен, если он шире строки."""
    start = cursor = 0
    last_break = None
    length = 0.0
    while cursor < len(text):
        char = text[cursor]
        advance = widths.get(ord(char), 0) * size / 1000
        if length + advance > max_width and cursor > start:
            end = last_break if last_break is not None else cursor
            yield text[start:end].rstrip()
            start = cursor = end
            last_break, length = None, 0.0
            while cursor < len(text) and text[cursor] == " ":
                start = cursor = cursor + 1
            continue
        if char == " " and cursor > start:
            last_break = cursor + 1
        length += advance
        cursor += 1
    yield text[start:]


def render_pdf(blocks):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen.canvas import Canvas

    with PDF_LOCK:
        regular, bold = checked_fonts(blocks)
        output = BytesIO()
        pdf = Canvas(output, pagesize=A4, pageCompression=1)
        pdf.setTitle("Резюме")
        width, height = A4
        margin = 18 * mm
        top, y = height - margin, height - margin
        layouts = []
        for block in blocks:
            heading = block.kind == "heading"
            font = bold if heading else regular
            size = 14 if heading and block.level == 1 else 12 if heading else 10.5
            x = margin + min(block.level - (1 if heading else 2), 6) * 9
            x = max(x, margin)
            bullet = block.kind == "bullet_list"
            indent = 10 if bullet else 0
            lines = [line for paragraph in block.content.expandtabs(4).split("\n")
                     for line in wrap_line(paragraph, font.face.charWidths, size, width - margin - x - indent)]
            layouts.append((block, font.fontName, size, x, indent, lines))

        for index, (block, font, size, x, indent, lines) in enumerate(layouts):
            leading = size + 4
            if block.kind == "heading":
                required = leading * min(2, len(lines)) + 5
                for following, _, next_size, _, _, next_lines in layouts[index + 1:index + 11]:
                    required += next_size + 4
                    if following.kind != "heading" or len(next_lines) > 1:
                        break
                if y - required < margin and y < top:
                    pdf.showPage()
                    y = top
            for line_no, line in enumerate(lines):
                if y - leading < margin:
                    pdf.showPage()
                    y = top
                    if line_no:
                        pdf.setFont(regular.fontName, 10.5)
                        pdf.drawString(x + indent, y - 10.5, "Продолжение")
                        y -= 14.5
                pdf.setFont(font, size)
                if indent and line_no == 0:
                    pdf.drawString(x, y - size, "•")
                pdf.drawString(x + indent, y - size, line)
                y -= leading
            y -= 5 if block.kind != "bullet_list" else 2
        pdf.save()
        return output.getvalue()


def render_docx(blocks):
    from docx import Document
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt, RGBColor

    document = Document()
    section = document.sections[0]
    section.page_width, section.page_height = Mm(210), Mm(297)
    section.top_margin = section.bottom_margin = section.left_margin = section.right_margin = Mm(18)
    for name, size in (("Normal", 10.5), ("Heading 1", 14), ("Heading 2", 12), ("List Bullet", 10.5)):
        style = document.styles[name]
        style.font.name, style.font.size = NOTO, Pt(size)
        fonts = style.element.rPr.rFonts
        for key in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
            fonts.attrib.pop(qn(f"w:{key}"), None)
        fonts.set(qn("w:eastAsia"), NOTO)
        fonts.set(qn("w:cs"), NOTO)
        style.font.color.rgb = RGBColor(0x18, 0x18, 0x18)
        style.paragraph_format.space_after = Pt(5)
        style.paragraph_format.keep_together = False
        style.paragraph_format.keep_with_next = name.startswith("Heading")
    for block in blocks:
        style = "Normal"
        if block.kind == "heading":
            style = "Heading 1" if block.level == 1 else "Heading 2"
        elif block.kind == "bullet_list":
            style = "List Bullet"
        paragraph = document.add_paragraph(block.content, style=style)
        depth = min(max(block.level - (1 if block.kind == "heading" else 2), 0), 6)
        if depth:
            paragraph.paragraph_format.left_indent = Mm(depth * 3 + (6 if style == "List Bullet" else 0))
    output = BytesIO()
    document.save(output)
    return output.getvalue()


class ExportFormats:
    def check(self, name, blocks):
        if name == "pdf":
            with PDF_LOCK:
                checked_fonts(blocks)
        elif name == "docx":
            import docx

            return "Разбиение на страницы DOCX зависит от установленного шрифта и редактора."
        return None

    def render(self, name, blocks):
        return {"markdown": render_markdown, "pdf": render_pdf, "docx": render_docx}[name](blocks)
