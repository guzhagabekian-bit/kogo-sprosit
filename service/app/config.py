"""Настройки сервиса. Секреты читаются из файла .env, в код они не попадают."""
import os
import secrets
from pathlib import Path

APP_NAME = "Кого спросить"          # название сервиса меняется только здесь

ROOT = Path(__file__).resolve().parent.parent


def read_env_file(path):
    """Читает строки вида ИМЯ=значение. Строки с # пропускает."""
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                name, value = line.split("=", 1)
                values[name.strip()] = value.strip().strip('"')
    return values


_file = read_env_file(ROOT / ".env")


def setting(name, default=""):
    return os.environ.get(name) or _file.get(name) or default


# База и загруженные фото. На хостинге Amvera всё, кроме папки /data, стирается при перезапуске
DATA = Path(setting("DATA_DIR") or ("/data" if setting("AMVERA") else ROOT / "data"))
UPLOADS = DATA / "uploads"
UPLOADS.mkdir(parents=True, exist_ok=True)

GIGACHAT_KEY = setting("GIGACHAT_KEY")
GIGACHAT_SCOPE = setting("GIGACHAT_SCOPE", "GIGACHAT_API_PERS")      # вид доступа: PERS - для частных лиц
GIGACHAT_MODEL = setting("GIGACHAT_MODEL", "GigaChat-3-Ultra")
AI_DAILY_LIMIT = int(setting("AI_DAILY_LIMIT", "40"))        # запросов к ИИ в день на одного учителя
AI_TOTAL_LIMIT = int(setting("AI_TOTAL_LIMIT", "300"))       # и на всех вместе: ссылку может открыть кто угодно
AI_FAKE = setting("AI_FAKE") == "1"          # учебный режим без ИИ: нужен для тестов
DATABASE_URL = setting("DATABASE_URL", f"sqlite:///{DATA / 'opros.db'}")


def secret_key():
    """Ключ для подписи cookie. Создаётся один раз и лежит рядом с базой."""
    path = DATA / "secret.key"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
        path.chmod(0o600)
    return path.read_text()
