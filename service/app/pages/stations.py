"""Урок «Ротация станций»: инструкция, группы, круги и экран для класса."""
from datetime import datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sqlalchemy import select

from .. import rules
from ..common import current_teacher, go, own_class, own_survey, page
from ..db import Student, Survey, Task, get_db
from .survey import as_pairs, class_history, finish, queue_for, seat_tasks

router = APIRouter()

NO_SEAT_TASKS = "Возьмите хотя бы одно задание для станции «С учителем»."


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
    """Новый ученик мог прийти в класс после деления: добавляем его в самую маленькую группу.
    Тех, кого учитель отметил «Нет на уроке», в группы не возвращаем."""
    groups = [list(g) for g in survey.state.get("groups", [])]
    placed = {s for g in groups for s in g} | set(survey.state.get("absent", []))
    for student in survey.school_class.students:
        if student.id not in placed:
            min(groups, key=len).append(student.id)
    survey.remember(groups=groups)


def named_groups(survey):
    """Группы с учениками по алфавиту: [[ученик, ...], [...], [...]]."""
    students = {s.id: s for s in survey.school_class.students}
    return [sorted((students[i] for i in g if i in students), key=lambda s: s.full) for g in survey.state["groups"]]


def move(survey, student, to):
    """Переводит ученика в группу to (0, 1, 2)."""
    groups = [[s for s in g if s != student] for g in survey.state["groups"]]
    groups[to].append(student)
    survey.remember(groups=groups)


# ---------- подготовка ----------

@router.get("/classes/{class_id}/stations/help")
def help_page(request: Request, school_class=Depends(own_class), teacher=Depends(current_teacher)):
    """Первый шаг подготовки: как проходит урок и сколько длится круг."""
    return page(request, "stations_help.html", c=school_class, minutes=teacher.round_minutes)


@router.post("/classes/{class_id}/stations/help")
def help_done(minutes: int = Form(ge=3, le=20), school_class=Depends(own_class), teacher=Depends(current_teacher), db=Depends(get_db)):
    teacher.round_minutes = minutes                           # то же число, что в настройках
    db.commit()
    return go(f"/classes/{school_class.id}/prepare/stations")


@router.post("/surveys/{survey_id}/to-groups")
def to_groups(survey=Depends(own_survey)):
    """«Дальше: группы». Без заданий для станции «С учителем» урок не начнётся, поэтому говорим об этом сразу."""
    if not seat_tasks(survey):
        return go(f"/surveys/{survey.id}/tasks?error={quote(NO_SEAT_TASKS)}")
    return go(f"/surveys/{survey.id}/groups")


@router.get("/surveys/{survey_id}/groups")
def groups_page(request: Request, survey=Depends(own_survey), db=Depends(get_db)):
    if survey.kind != "stations" or survey.status != "draft":
        return go(f"/classes/{survey.class_id}")
    if not (survey.state or {}).get("groups"):
        split(survey, "mixed")
    check_groups(survey)
    db.commit()
    return page(request, "groups.html", s=survey, c=survey.school_class, groups=named_groups(survey), mode=survey.state["mode"])


@router.post("/surveys/{survey_id}/groups")
def change_groups(mode: str = Form(""), student: int = Form(0), to: int = Form(0, ge=0, le=2), survey=Depends(own_survey), db=Depends(get_db)):
    if survey.status != "draft":
        raise HTTPException(403)
    if mode in ("similar", "mixed"):
        split(survey, mode)
    elif any(student in g for g in survey.state["groups"]):   # учитель перевёл ученика в другую группу
        move(survey, student, to)
    db.commit()
    return go(f"/surveys/{survey.id}/groups")


# ---------- урок ----------

@router.post("/surveys/{survey_id}/stations/start")
def start_lesson(survey=Depends(own_survey), teacher=Depends(current_teacher), db=Depends(get_db)):
    if survey.status == "draft":
        if not seat_tasks(survey):
            return go(f"/surveys/{survey.id}/tasks?error={quote(NO_SEAT_TASKS)}")
        if not survey.state.get("groups"):
            split(survey, "mixed")
        survey.remember(absent=[])                            # кого нет, учитель отмечает в день урока
        check_groups(survey)
        survey.status = "going"
        survey.remember(round=0, started=None, queue=[], not_asked=[], minutes=teacher.round_minutes)
        db.commit()
    return go(f"/surveys/{survey.id}/round")


@router.get("/surveys/{survey_id}/round")
def round_page(request: Request, survey=Depends(own_survey), db=Depends(get_db)):
    """Перед кругом: кто за каким столом. Перед первым кругом учитель может перевести ученика или отметить, что его нет."""
    if survey.status != "going" or survey.state.get("started"):
        return go(f"/surveys/{survey.id}/card")
    r = survey.state["round"]
    groups = named_groups(survey)
    places = [(name, rules.group_at(i, r), groups[rules.group_at(i, r)]) for i, name in enumerate(rules.STATIONS)]
    students = {s.id: s for s in survey.school_class.students}
    return page(request, "round.html", s=survey, places=places, round=r,
                absent=[students[i] for i in survey.state.get("absent", []) if i in students],
                not_asked=[students[i] for i in survey.state.get("not_asked", []) if i in students])


@router.post("/surveys/{survey_id}/round/move")
def move_on_lesson_day(student: int = Form(), to: str = Form(), survey=Depends(own_survey), db=Depends(get_db)):
    """До начала первого круга: to = 0, 1, 2 - другая группа, absent - нет на уроке, back - вернуть отсутствующего."""
    if survey.status != "going" or survey.state.get("round") or survey.state.get("started"):
        raise HTTPException(403)
    absent = list(survey.state.get("absent", []))
    if student not in {s.id for s in survey.school_class.students}:
        raise HTTPException(404)
    if to == "absent":
        survey.remember(groups=[[s for s in g if s != student] for g in survey.state["groups"]], absent=absent + [student])
    elif to == "back" and student in absent:
        absent.remove(student)
        survey.remember(absent=absent)
        check_groups(survey)                                  # вернулся в самую маленькую группу
    elif to in ("0", "1", "2") and student not in absent:
        move(survey, student, int(to))
    db.commit()
    return go(f"/surveys/{survey.id}/round")


@router.post("/surveys/{survey_id}/round/{action}")
def change_round(action: str, survey=Depends(own_survey), db=Depends(get_db)):
    answer = go(f"/surveys/{survey.id}/card")
    if survey.status == "going" and action == "start" and not survey.state.get("started"):
        group = survey.state["groups"][rules.group_at(0, survey.state["round"])]
        survey.remember(started=datetime.now().isoformat(), queue=queue_for(survey, group))
    elif survey.status == "going" and action == "next" and survey.state.get("started"):
        group = survey.state["groups"][rules.group_at(0, survey.state["round"])]
        answered = {a.student_id for a in survey.answers}
        survey.remember(started=None, queue=[], round=survey.state["round"] + 1,
                        not_asked=[s for s in group if s not in answered])   # покажем на экране следующего круга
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
