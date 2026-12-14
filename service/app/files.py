"""Чтение файлов учителя: достаём из них текст, чтобы отдать его ИИ."""
import io

from docx import Document
from pptx import Presentation
from pypdf import PdfReader

IMAGES = (".jpg", ".jpeg", ".png")
MAX_SIZE = 10 * 1024 * 1024          # 10 МБ: файл больше этого хостинг не пропускает
MAX_TEXT = 12000                     # больше текста в один запрос не отправляем


class FileError(Exception):
    """Текст ошибки показываем учителю."""


def is_image(name):
    return name.lower().endswith(IMAGES)


def read_txt(data):
    for encoding in ("utf-8-sig", "cp1251"):       # старые файлы Windows бывают в cp1251
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    raise FileError("Не получилось прочитать текст файла.")


def read_pdf(data):
    return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)


def read_docx(data):
    doc = Document(io.BytesIO(data))
    lines = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        lines += [" | ".join(cell.text for cell in row.cells) for row in table.rows]
    return "\n".join(lines)


def read_pptx(data):
    lines = []
    for slide in Presentation(io.BytesIO(data)).slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                lines.append(shape.text_frame.text)
            if getattr(shape, "has_table", False) and shape.has_table:
                lines += [" | ".join(cell.text for cell in row.cells) for row in shape.table.rows]
    return "\n".join(lines)


READERS = {".txt": read_txt, ".pdf": read_pdf, ".docx": read_docx, ".pptx": read_pptx}


def read_text(name, data):
    """Возвращает текст файла TXT, PDF, DOCX или PPTX."""
    ending = "." + name.lower().rsplit(".", 1)[-1]
    if ending not in READERS:
        raise FileError("Подойдут TXT, PDF, DOCX, PPTX или фото JPG, PNG.")
    try:
        text = READERS[ending](data).strip()
    except FileError:
        raise
    except Exception:                              # повреждённый файл не должен ронять сервис
        raise FileError("Файл не открылся. Возможно, он повреждён.")
    if not text:
        raise FileError("В файле нет текста. Если это скан, приложите фото страницы.")
    return text[:MAX_TEXT]
