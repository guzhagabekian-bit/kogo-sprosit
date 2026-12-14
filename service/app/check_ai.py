"""Проверка связи с GigaChat: одно обращение по теме и одно по фото. Запуск: .venv/bin/python -m app.check_ai"""
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import ai, config, export


def attempt(name, **extra):
    print(f"\n{name}:")
    try:
        for task in ai.generate("математика", "5Б", ["Умножение дробей"], [(1, 1, "seat"), (1, 2, "board"), (1, 3, "seat")], **extra):
            print(f"  [{task['level']}, {task['place']}] {task['text']}\n     ответ: {task['answer']}\n     типичная ошибка: {task['typical_error']}")
    except ai.AiError as error:
        print("  Не получилось.", error)


if __name__ == "__main__":
    print("Ключ в .env есть" if config.GIGACHAT_KEY else "Ключа в .env нет", "| модель", config.GIGACHAT_MODEL)
    if config.GIGACHAT_KEY:
        attempt("Задания по теме")
        photo = Path(tempfile.mkdtemp()) / "page.png"
        font = ImageFont.truetype(str(export.FONTS[0]), 40)
        picture = Image.new("RGB", (900, 260), "white")
        ImageDraw.Draw(picture).text((40, 40), "Умножение дробей.\nЧтобы умножить дробь на дробь, умножают\nчислители и знаменатели: 2/3 · 4/5 = 8/15", fill="black", font=font, spacing=16)
        picture.save(photo)
        attempt("Задания по фото", image=photo)
