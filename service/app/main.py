"""Вход в программу: собирает сервис из частей. Запуск описан в README.md."""
from pathlib import Path

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException
from starlette.middleware.sessions import SessionMiddleware

from . import config
from .common import templates
from .db import create_tables
from .pages import classes, prepare, reports, settings, stations, survey

YEAR = 365 * 24 * 3600


class Static(StaticFiles):
    """Стили и скрипты. В их адресе стоит номер версии (?v=...), поэтому телефон хранит их у себя
    и не спрашивает сервер на каждой странице. Вышла новая версия - адрес другой, файл берётся заново."""

    def file_response(self, full_path, stat_result, scope, status_code=200):
        response = super().file_response(full_path, stat_result, scope, status_code)
        if b"v=" in scope.get("query_string", b""):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


create_tables()
app = FastAPI(title=config.APP_NAME, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SessionMiddleware, secret_key=config.secret_key(), same_site="lax", max_age=YEAR)   # по этой cookie узнаём учителя
app.mount("/static", Static(directory=Path(__file__).parent / "static"), name="static")

for part in (classes, prepare, survey, stations, reports, settings):
    app.include_router(part.router)


@app.get("/manifest.json")
def manifest():
    """Карточка приложения для телефона: название, ярлык и открытие на весь экран, без адресной строки."""
    return {"id": "/", "name": config.APP_NAME, "short_name": config.APP_NAME, "lang": "ru", "start_url": "/", "scope": "/",
            "display": "standalone", "background_color": "#F3F5F9", "theme_color": "#ffffff",
            "icons": [{"src": f"/static/icons/icon-{size}.png", "sizes": f"{size}x{size}", "type": "image/png", "purpose": purpose}
                      for size in (192, 512) for purpose in ("any", "maskable")]}


# Если что-то пошло не так, учитель видит понятную страницу, а не технический текст

def oops(request, text, status):
    return templates.TemplateResponse(request, "oops.html", {"text": text}, status_code=status)


@app.exception_handler(HTTPException)
def not_found(request, error):
    return oops(request, "Такой страницы нет" if error.status_code == 404 else "Так сделать нельзя", error.status_code)


@app.exception_handler(RequestValidationError)
def bad_form(request, error):
    return oops(request, "Не все поля заполнены", 422)


@app.exception_handler(Exception)
def broken(request, error):
    return oops(request, "Что-то сломалось", 500)
