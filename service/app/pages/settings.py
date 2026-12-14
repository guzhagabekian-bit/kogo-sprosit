"""Настройки учителя."""
from fastapi import APIRouter, Depends, Form, Request

from ..common import current_teacher, go, page
from ..db import get_db

router = APIRouter()


@router.get("/settings")
def settings_page(request: Request, teacher=Depends(current_teacher), db=Depends(get_db)):
    return page(request, "settings.html", teacher=teacher)


@router.post("/settings")
def save_settings(per_level: int = Form(ge=1, le=4), max_tries: int = Form(ge=1, le=5), round_minutes: int = Form(ge=3, le=20),
                  teacher=Depends(current_teacher), db=Depends(get_db)):
    teacher.per_level, teacher.max_tries, teacher.round_minutes = per_level, max_tries, round_minutes
    db.commit()
    return go("/classes")
