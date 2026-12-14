"""Подготовка опроса: тема и файл, задания от ИИ, свои задания, опрос перед контрольной."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile

from sqlalchemy import func, select

from .. import ai, files, rules
from ..common import ai_left, current_teacher, go, own_class, own_survey, page
from ..config import UPLOADS
from ..db import AiCall, Survey, SurveyTask, Task, TaskVersion, get_db

router = APIRouter()
SAMPLE_TITLE = "Опрос по образцу контрольной"
LESSONS_TITLE = "Опрос по пройденным урокам"


# ---------- помощники ----------

def attach_file(survey, upload):
    """Текст из файла кладём в базу, фото сохраняем в папку data/uploads."""
    if upload is None or not upload.filename:
        return
    data = upload.file.read(files.MAX_SIZE + 1)
    if len(data) > files.MAX_SIZE:
        raise files.FileError("Файл больше 15 МБ.")
    if files.is_image(upload.filename):
        survey.image = f"{survey.token}.{'png' if upload.filename.lower().endswith('png') else 'jpg'}"
        (UPLOADS / survey.image).write_bytes(data)
    else:
        survey.material = files.read_text(upload.filename, data)


def ask_ai(db, teacher, survey, topics, need, taken=False):
    """Просит у ИИ задания и добавляет их в опрос. Возвращает текст ошибки или пустую строку."""
    if ai_left(db, teacher) == 0:
        return "На сегодня запросы к ИИ закончились. Можно добавить свои задания."
    school_class = survey.school_class
    image = UPLOADS / survey.image if survey.image else None
    avoid = [link.task.text for link in survey.links if link.task.topic in topics]
    db.add(AiCall(teacher_id=teacher.id))
    db.commit()                                              # запрос считаем, даже если ИИ ответит ошибкой
    try:
        found = ai.generate(school_class.subject, school_class.name, topics, need, survey.material, image,
                            like_sample=survey.title == SAMPLE_TITLE, avoid=avoid)
    except ai.AiError as error:
        return str(error)
    for item in found:
        survey.links.append(SurveyTask(task=Task(class_id=school_class.id, **item), taken=taken))
    db.commit()
    return ""


def usual_need(teacher):
    """Что просим для опроса: поровну трёх уровней с места и по одному каждого уровня для доски."""
    return [(teacher.per_level, level, "seat") for level in (1, 2, 3)] + [(1, level, "board") for level in (1, 2, 3)]


def stations_need(teacher):
    return [(teacher.per_level, level, "seat") for level in (1, 2, 3)] + [(2, 1, "paper"), (2, 2, "paper"), (1, 3, "paper"), (1, 2, "group")]


def need_for(survey, teacher):
    return stations_need(teacher) if survey.kind == "stations" else usual_need(teacher)


def steps_of(survey):
    """Уроки, по которым собираем опрос перед контрольной."""
    return (survey.state or {}).get("steps", [])


def own_link(survey, link_id):
    for link in survey.links:
        if link.id == link_id:
            return link
    raise HTTPException(404)


def tasks_url(survey, step=0, error=""):
    return f"/surveys/{survey.id}/tasks?step={step}" + (f"&error={quote(error)}" if error else "")


# ---------- новый опрос по уроку и урок «Ротация станций» ----------

@router.get("/classes/{class_id}/prepare/{kind}")
def prepare_page(request: Request, kind: str, school_class=Depends(own_class), teacher=Depends(current_teacher), db=Depends(get_db)):
    if kind not in ("lesson", "stations", "sample"):
        raise HTTPException(404)
    return page(request, "prepare.html", c=school_class, kind=kind, left=ai_left(db, teacher))


@router.post("/classes/{class_id}/prepare/{kind}")
def prepare(request: Request, kind: str, title: str = Form(""), upload: UploadFile | None = File(None),
            school_class=Depends(own_class), teacher=Depends(current_teacher), db=Depends(get_db)):
    if kind not in ("lesson", "stations", "sample"):
        raise HTTPException(404)
    title = SAMPLE_TITLE if kind == "sample" else title.strip()
    has_file = upload is not None and bool(upload.filename)
    if not title or (kind == "sample" and not has_file):
        return page(request, "prepare.html", c=school_class, kind=kind, title=title,
                    error="Приложите образец контрольной." if kind == "sample" else "Напишите тему урока.")
    survey = Survey(class_id=school_class.id, kind="control" if kind == "sample" else kind, title=title)
    db.add(survey)
    db.flush()
    try:
        attach_file(survey, upload)
    except files.FileError as error:
        db.rollback()
        return page(request, "prepare.html", c=school_class, kind=kind, title=title, error=str(error))
    db.commit()
    error = ask_ai(db, teacher, survey, [title], need_for(survey, teacher))
    return go(tasks_url(survey, error=error))


# ---------- опрос перед контрольной ----------

@router.get("/classes/{class_id}/control")
def control_page(request: Request, school_class=Depends(own_class)):
    return page(request, "control.html", c=school_class)


@router.get("/classes/{class_id}/control/lessons")
def control_lessons_page(request: Request, error: str = "", school_class=Depends(own_class)):
    lessons = [s for s in school_class.surveys if s.kind != "control" and s.status == "archive"]
    return page(request, "control_lessons.html", c=school_class, lessons=lessons[::-1], error=error)


@router.post("/classes/{class_id}/control/lessons")
def control_lessons(lesson: list[str] = Form([]), school_class=Depends(own_class), db=Depends(get_db)):
    known = {s.title for s in school_class.surveys if s.status == "archive" and s.kind != "control"}
    steps = [title for title in dict.fromkeys(lesson) if title in known]
    if not steps:
        return go(f"/classes/{school_class.id}/control/lessons?error=1")
    survey = Survey(class_id=school_class.id, kind="control", title=LESSONS_TITLE, state={"steps": steps})
    db.add(survey)
    db.commit()
    return go(tasks_url(survey))


@router.post("/surveys/{survey_id}/smart")
def smart(survey=Depends(own_survey), teacher=Depends(current_teacher), db=Depends(get_db)):
    """«Набрать за меня»: ИИ сразу берёт по три задания к каждому уроку и одно для доски."""
    error = ask_ai(db, teacher, survey, steps_of(survey), [(1, 1, "seat"), (1, 2, "seat"), (1, 3, "seat"), (1, 2, "board")], taken=True)
    return go(tasks_url(survey, error=error))


# ---------- экран заданий ----------

@router.get("/surveys/{survey_id}/tasks")
def tasks_page(request: Request, step: int = 0, error: str = "", survey=Depends(own_survey)):
    if survey.status != "draft":
        return go(f"/classes/{survey.class_id}")
    steps = steps_of(survey)
    step = max(0, min(step, len(steps) - 1))
    links = [link for link in survey.links if not steps or link.task.topic == steps[step]]
    return page(request, "tasks.html", s=survey, c=survey.school_class, links=links, steps=steps, step=step, error=error,
                topic=steps[step] if steps else survey.title)


@router.post("/surveys/{survey_id}/generate")
def generate(step: int = Form(0), survey=Depends(own_survey), teacher=Depends(current_teacher), db=Depends(get_db)):
    steps = steps_of(survey)
    topic = steps[min(step, len(steps) - 1)] if steps else survey.title
    return go(tasks_url(survey, step, ask_ai(db, teacher, survey, [topic], need_for(survey, teacher))))


@router.post("/surveys/{survey_id}/links/{link_id}/{action}")
def take_or_drop(action: str, link_id: int, step: int = Form(0), survey=Depends(own_survey), db=Depends(get_db)):
    link = own_link(survey, link_id)
    if action == "take":
        link.taken = True
    else:
        survey.links.remove(link)
    db.commit()
    return go(tasks_url(survey, step))


@router.post("/surveys/{survey_id}/take-all")
def take_all(step: int = Form(0), survey=Depends(own_survey), db=Depends(get_db)):
    steps = steps_of(survey)
    for link in survey.links:
        if not steps or link.task.topic == steps[min(step, len(steps) - 1)]:
            link.taken = True
    db.commit()
    return go(tasks_url(survey, step))


@router.post("/surveys/{survey_id}/delete")
def delete_survey(survey=Depends(own_survey), db=Depends(get_db)):
    class_id = survey.class_id
    if survey.status == "draft":                             # проведённый опрос удалить нельзя: в нём ответы учеников
        db.delete(survey)
        db.commit()
    return go(f"/classes/{class_id}")


# ---------- своё задание и правка задания: одна и та же форма ----------

@router.get("/surveys/{survey_id}/task")
def own_task_page(request: Request, step: int = 0, place: str = "seat", survey=Depends(own_survey)):
    return page(request, "task_edit.html", s=survey, step=step, link=None,
                task=Task(text="", answer="", level=2, place=place if place in rules.PLACES else "seat"))


@router.get("/surveys/{survey_id}/task/{link_id}")
def edit_task_page(request: Request, link_id: int, step: int = 0, survey=Depends(own_survey)):
    link = own_link(survey, link_id)
    return page(request, "task_edit.html", s=survey, step=step, link=link, task=link.task)


@router.post("/surveys/{survey_id}/task")
def save_task(text: str = Form(), answer: str = Form(""), level: int = Form(2, ge=1, le=3), place: str = Form("seat"),
              step: int = Form(0), link_id: int = Form(0), survey=Depends(own_survey), db=Depends(get_db)):
    if place not in rules.PLACES:
        raise HTTPException(400)
    new = dict(text=text.strip(), answer=answer.strip(), level=level, place=place)
    if link_id:
        link = own_link(survey, link_id)
        task = link.task
        old = dict(text=task.text, answer=task.answer, level=task.level, place=task.place)
        if old != new and db.scalar(select(func.count()).select_from(SurveyTask).where(SurveyTask.task_id == task.id)) > 1:
            task = Task(class_id=task.class_id, topic=task.topic, typical_error=task.typical_error, **old)
            link.task = task                                  # задание уже было в другом опросе: правим копию, чтобы не изменить архив
        if old != new:
            task.versions.append(TaskVersion(**old))          # прежний вид задания не теряется
            for name, value in new.items():
                setattr(task, name, value)
        link.taken = True
    else:
        steps = steps_of(survey)
        topic = steps[min(step, len(steps) - 1)] if steps else survey.title
        survey.links.append(SurveyTask(task=Task(class_id=survey.class_id, topic=topic, **new), taken=True))
    db.commit()
    return go(tasks_url(survey, step))


# ---------- задания из прошлых уроков ----------

@router.get("/surveys/{survey_id}/past")
def past_page(request: Request, survey=Depends(own_survey)):
    here = {link.task_id for link in survey.links}
    lessons = [s for s in survey.school_class.surveys if s.kind != "control" and s.status == "archive"]
    return page(request, "past.html", s=survey, lessons=lessons[::-1], here=here)


@router.post("/surveys/{survey_id}/past")
def add_past(task: list[int] = Form([]), survey=Depends(own_survey), db=Depends(get_db)):
    here = {link.task_id for link in survey.links}
    for task_id in task:
        found = db.get(Task, task_id)
        if found and found.class_id == survey.class_id and task_id not in here:
            survey.links.append(SurveyTask(task=found, taken=True))
    db.commit()
    return go(tasks_url(survey))
