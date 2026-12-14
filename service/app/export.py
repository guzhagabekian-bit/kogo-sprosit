"""Выгрузка в файлы. Документ описываем один раз списком строк, а потом печатаем его в PDF или в DOCX."""
import io
from pathlib import Path
from xml.sax.saxutils import escape

from docx import Document
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate

FONTS = [Path(__file__).parent / "fonts" / "DejaVuSans.ttf"]          # шрифт с русскими буквами лежит рядом с кодом
STYLES = {}


def styles():
    if not STYLES:
        path = next((f for f in FONTS if Path(f).exists()), None)
        if path is None:
            raise RuntimeError("Не найден шрифт с русскими буквами")
        pdfmetrics.registerFont(TTFont("Rus", str(path)))
        for name, size, before in (("h1", 18, 0), ("h2", 13, 12), ("p", 11, 5), ("small", 9, 2)):
            STYLES[name] = ParagraphStyle(name, fontName="Rus", fontSize=size, leading=size * 1.35, spaceBefore=before,
                                          textColor="#555555" if name == "small" else "#000000")
    return STYLES


def to_pdf(lines):
    """lines - список пар (вид строки, текст). Виды: h1, h2, p, small, break - новая страница."""
    out = io.BytesIO()
    parts = [PageBreak() if kind == "break" else Paragraph(escape(text), styles()[kind]) for kind, text in lines]
    SimpleDocTemplate(out, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=18 * mm).build(parts)
    return out.getvalue()


def to_docx(lines):
    doc = Document()
    for kind, text in lines:
        if kind == "break":
            doc.add_page_break()
        elif kind in ("h1", "h2"):
            doc.add_heading(text, level=1 if kind == "h1" else 2)
        else:
            doc.add_paragraph(text)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()
