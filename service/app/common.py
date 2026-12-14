"""Общие помощники для всех страниц: кто вошёл, чей это класс, как показать страницу."""
import time
from datetime import date
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select

from . import config, rules
from .db import AiCall, SchoolClass, Survey, Teacher, get_db
from .demo import add_demo

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()


def long_date(day):
    return f"{day.day} {MONTHS[day.month - 1]} {day.year} года" if day else ""


def days_ago(day):
    n = (date.today() - day).days
    if n <= 0:
        return "сегодня"
    if n == 1:
        return "вчера"
    word = "дней" if n % 100 in range(11, 15) else {1: "день", 2: "дня", 3: "дня", 4: "дня"}.get(n % 10, "дней")
    return f"{n} {word} назад"


VERSION = int(time.time())          # меняется при каждом запуске: телефон видит новый адрес файла и не берёт старый из памяти
templates.env.globals.update(VERSION=VERSION, APP_NAME=config.APP_NAME, LEVELS=rules.LEVELS, PLACES=rules.PLACES, MARKS=rules.MARKS,
                             STATIONS=rules.STATIONS, long_date=long_date, days_ago=days_ago)


def page(request: Request, template: str, **values):
    """Показать страницу: берём шаблон и подставляем в него значения."""
    return templates.TemplateResponse(request, template, values)


def go(url: str):
    """Перейти на другую страницу после нажатия кнопки."""
    return RedirectResponse(url, status_code=303)


def current_teacher(request: Request, db=Depends(get_db)) -> Teacher:
    """Узнаём учителя по cookie. При первом открытии сами заводим ему рабочее место с учебными классами."""
    teacher = db.get(Teacher, request.session.get("teacher") or "")
    if teacher is None:
        teacher = Teacher()
        db.add(teacher)
        db.flush()
        add_demo(db, teacher)
        request.session["teacher"] = teacher.id
    return teacher


# Изоляция данных: чужой класс или опрос открыть нельзя, даже если угадать номер в адресе.

def own_class(class_id: int, teacher=Depends(current_teacher), db=Depends(get_db)) -> SchoolClass:
    school_class = db.get(SchoolClass, class_id)
    if school_class is None or school_class.teacher_id != teacher.id:
        raise HTTPException(404)
    return school_class


def own_survey(survey_id: int, teacher=Depends(current_teacher), db=Depends(get_db)) -> Survey:
    survey = db.get(Survey, survey_id)
    if survey is None or survey.school_class.teacher_id != teacher.id:
        raise HTTPException(404)
    return survey


def ai_left(db, teacher):
    """Сколько запросов к ИИ осталось у учителя на сегодня. Учитываем и общий лимит на всех учителей."""
    today = select(func.count()).select_from(AiCall).where(AiCall.day == date.today())
    everyone, mine = db.scalar(today), db.scalar(today.where(AiCall.teacher_id == teacher.id))
    return max(0, min(config.AI_DAILY_LIMIT - mine, config.AI_TOTAL_LIMIT - everyone))
