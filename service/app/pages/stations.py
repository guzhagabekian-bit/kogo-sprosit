"""Урок «Ротация станций»: инструкция, группы, круги и экран для класса."""
from datetime import datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sqlalchemy import select

from .. import rules
from ..common import current_teacher, go, own_class, own_survey, page
from ..db import Student, Survey, Task, get_db
from .survey import as_pairs, class_history, finish, queue_for, seat_tasks

router = APIRouter()


def seconds_left(survey):
    """Сколько секунд осталось до конца круга (меньше нуля - время вышло)."""
    started = survey.state.get("started")
    if not started:
        return None
    return int(survey.state["minutes"] * 60 - (datetime.now() - datetime.fromisoformat(started)).total_seconds())


def split(survey, mode):
    history = class_history(survey.school_class)
    ids = sorted((s.id for s in survey.school_class.students), key=lambda s: -rules.power(as_pairs(history[s])))
    survey.remember(groups=rules.split_groups(ids, mode), mode=mode)


def check_groups(survey):
    """Новый ученик мог прийти в класс после деления: добавляем его в самую маленькую группу."""
    groups = [list(g) for g in survey.state.get("groups", [])]
    placed = {s for g in groups for s in g}
    for student in survey.school_class.students:
        if student.id not in placed:
            min(groups, key=len).append(student.id)
    survey.remember(groups=groups)


@router.get("/classes/{class_id}/stations/help")
def help_page(request: Request, school_class=Depends(own_class), teacher=Depends(current_teacher)):
    return page(request, "stations_help.html", c=school_class, minutes=teacher.round_minutes)


@router.get("/surveys/{survey_id}/groups")
def groups_page(request: Request, survey=Depends(own_survey), db=Depends(get_db)):
    if survey.kind != "stations" or survey.status != "draft":
        return go(f"/classes/{survey.class_id}")
    if not (survey.state or {}).get("groups"):
        split(survey, "mixed")
    check_groups(survey)
    db.commit()
    students = {s.id: s for s in survey.school_class.students}
    groups = [sorted((students[i] for i in g), key=lambda s: s.full) for g in survey.state["groups"]]
    return page(request, "groups.html", s=survey, c=survey.school_class, groups=groups, mode=survey.state["mode"])


@router.post("/surveys/{survey_id}/groups")
def change_groups(mode: str = Form(""), student: int = Form(0), to: int = Form(0, ge=0, le=2), survey=Depends(own_survey), db=Depends(get_db)):
    if survey.status != "draft":
        raise HTTPException(403)
    if mode in ("similar", "mixed"):
        split(survey, mode)
    elif any(student in g for g in survey.state["groups"]):   # учитель пересадил ученика в другую группу
        groups = [[s for s in g if s != student] for g in survey.state["groups"]]
        groups[to].append(student)
        survey.remember(groups=groups)
    db.commit()
    return go(f"/surveys/{survey.id}/groups")


@router.post("/surveys/{survey_id}/stations/start")
def start_lesson(survey=Depends(own_survey), teacher=Depends(current_teacher), db=Depends(get_db)):
    if survey.status == "draft":
        if not seat_tasks(survey):
            return go(f"/surveys/{survey.id}/tasks?error=Возьмите хотя бы одно задание с места.")
        if not survey.state.get("groups"):
            split(survey, "mixed")
        check_groups(survey)
        survey.status = "going"
        survey.remember(round=0, started=None, queue=[], minutes=teacher.round_minutes)
        db.commit()
    return go(f"/surveys/{survey.id}/round")


@router.get("/surveys/{survey_id}/round")
def round_page(request: Request, survey=Depends(own_survey)):
    if survey.status != "going" or survey.state.get("started"):
        return go(f"/surveys/{survey.id}/card")
    places = [(name, rules.group_at(i, survey.state["round"]) + 1) for i, name in enumerate(rules.STATIONS)]
    return page(request, "round.html", s=survey, places=places, round=survey.state["round"])


@router.post("/surveys/{survey_id}/round/{action}")
def change_round(action: str, survey=Depends(own_survey), db=Depends(get_db)):
    answer = go(f"/surveys/{survey.id}/card")
    if survey.status == "going" and action == "start" and not survey.state.get("started"):
        group = survey.state["groups"][rules.group_at(0, survey.state["round"])]
        survey.remember(started=datetime.now().isoformat(), queue=queue_for(survey, group))
    elif survey.status == "going" and action == "next" and survey.state.get("started"):
        survey.remember(started=None, queue=[], round=survey.state["round"] + 1)
        answer = finish(survey) if survey.state["round"] >= rules.ROUNDS else go(f"/surveys/{survey.id}/round")
    db.commit()
    return answer


@router.get("/screen/{token}")
def screen_page(request: Request, token: str, db=Depends(get_db)):
    """Экран для класса. Вход не нужен: его открывают по личной ссылке. Уровней, ответов и отметок здесь нет."""
    survey = db.scalar(select(Survey).where(Survey.token == token))
    if survey is None:
        raise HTTPException(404)
    state = survey.state or {}
    values = {"s": survey, "going": survey.status == "going"}
    if values["going"] and survey.kind == "stations":
        students = {s.id: s for s in survey.school_class.students}
        left = seconds_left(survey) if state.get("started") else None
        values["columns"] = [(name, rules.group_at(i, state["round"]) + 1,
                              [students[x] for x in state["groups"][rules.group_at(i, state["round"])] if x in students])
                             for i, name in enumerate(rules.STATIONS)]
        values.update(round=state["round"], seconds=left, total=state["minutes"] * 60,
                      paper=[t for t in survey.tasks if t.place == "paper"], group=[t for t in survey.tasks if t.place == "group"])
    elif values["going"]:
        shown = state.get("screen", {})
        student, task = db.get(Student, shown.get("student", 0)), db.get(Task, shown.get("task", 0))
        if student and student.class_id == survey.class_id:
            values["student"] = student
        if task and task.class_id == survey.class_id:
            values["task"] = task
    return page(request, "screen.html", **values)
