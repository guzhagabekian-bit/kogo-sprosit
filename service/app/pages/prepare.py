"""Подготовка опроса: тема и файл, задания от ИИ, свои задания, опрос перед контрольной."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile

from sqlalchemy import func, select

from .. import ai, files, rules
from ..common import ai_left, current_teacher, go, own_class, own_survey, page
from ..config import UPLOADS
from ..db import AiCall, Survey, SurveyTask, Task, TaskVersion, get_db

router = APIRouter()
SAMPLE_TITLE = "Опрос по образцу контрольной"     # так называется раздел, если учитель дал только образец
CONTROL_TITLE = "Перед контрольной"


# ---------- помощники ----------

def attach_file(survey, upload):
    """Текст из файла кладём в базу, фото сохраняем в папку data/uploads."""
    if upload is None or not upload.filename:
        return
    data = upload.file.read(files.MAX_SIZE + 1)
    if len(data) > files.MAX_SIZE:
        raise files.FileError("Файл больше 10 МБ. Выберите файл поменьше.")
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
    material, extra = survey.material, {}
    if survey.kind == "control":                             # у опроса перед контрольной в material лежит образец
        lessons = [s for s in past_lessons(school_class) if s.title in topics]
        material = next((s.material for s in lessons if s.material), "")
        bad = failed_ids(school_class)
        extra = dict(like_sample=bool(survey.material or survey.image), sample=survey.material,
                     failed=[t.text for t in failed_first(school_class, lessons) if t.id in bad],
                     only_sample=topics == [SAMPLE_TITLE])
    call = AiCall(teacher_id=teacher.id)
    db.add(call)
    db.commit()                                              # записываем сразу: два запроса подряд не обойдут лимит
    try:
        found = ai.generate(school_class.subject, school_class.name, topics, need, material, image, avoid=avoid, **extra)
    except ai.AiError as error:
        db.delete(call)                                      # ИИ не ответил: запрос из лимита не списываем
        db.commit()
        return str(error)
    for item in found:
        survey.links.append(SurveyTask(task=Task(class_id=school_class.id, **item), taken=taken))
    db.commit()
    return ""


def usual_need(teacher):
    """Что просим для опроса: поровну трёх уровней с места и по одному каждого уровня для доски."""
    return [(teacher.per_level, level, "seat") for level in (1, 2, 3)] + [(1, level, "board") for level in (1, 2, 3)]


def stations_need(teacher, place=""):
    """Для ротации: в группе у учителя около 9 учеников, поэтому заданий для опроса не меньше 3 каждого уровня.
    place - только для одной станции (кнопка «Придумать ещё» в её разделе)."""
    need = ([(max(teacher.per_level, 3), level, "seat") for level in (1, 2, 3)]
            + [(2, 1, "paper"), (2, 2, "paper"), (1, 3, "paper"), (1, 2, "group")])
    return [n for n in need if n[2] == place] if place in ("seat", "paper", "group") else need


def control_need():
    """Перед контрольной на одно нажатие: по заданию каждого уровня с места и одно для доски."""
    return [(1, 1, "seat"), (1, 2, "seat"), (1, 3, "seat"), (1, 2, "board")]


def need_for(survey, teacher):
    if survey.kind == "control":
        return control_need()
    return stations_need(teacher) if survey.kind == "stations" else usual_need(teacher)


def past_lessons(school_class):
    """Проведённые уроки класса: опросы по уроку и «Ротация станций» из архива, новые первыми."""
    lessons = [s for s in school_class.surveys if s.kind != "control" and s.status == "archive"]
    return sorted(lessons, key=lambda s: (s.date, s.id), reverse=True)


def failed_ids(school_class):
    """Задания, на которые последний ответ хоть одного ученика был неверным."""
    last = {}
    for survey in school_class.surveys:
        for a in survey.answers:
            if a.task_id:
                last[(a.task_id, a.student_id)] = a.mark
    return {task for (task, _), mark in last.items() if mark != "ok"}


def failed_first(school_class, lessons):
    """Задания с этих уроков для опроса: сначала те, на которых класс ошибался. Задания станций на бумаге не берём."""
    tasks = list({t.id: t for s in lessons for t in s.tasks if t.place in ("seat", "board")}.values())
    bad = failed_ids(school_class)
    return sorted(tasks, key=lambda t: t.id not in bad)


def steps_of(survey):
    """Разделы опроса перед контрольной: уроки или один раздел для образца."""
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
    if kind not in ("lesson", "stations"):
        raise HTTPException(404)
    return page(request, "prepare.html", c=school_class, kind=kind, left=ai_left(db, teacher))


@router.post("/classes/{class_id}/prepare/{kind}")
def prepare(request: Request, kind: str, title: str = Form(""), upload: UploadFile | None = File(None),
            school_class=Depends(own_class), teacher=Depends(current_teacher), db=Depends(get_db)):
    if kind not in ("lesson", "stations"):
        raise HTTPException(404)
    title = title.strip()
    if not title:
        return page(request, "prepare.html", c=school_class, kind=kind, title=title, error="Напишите тему урока.")
    survey = Survey(class_id=school_class.id, kind=kind, title=title)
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
def control_page(request: Request, error: str = "", school_class=Depends(own_class)):
    """Один экран: какие уроки повторяем и образец контрольной. Галочки стоят на уроках, которые класс усвоил хуже."""
    from .reports import to_repeat
    from .survey import class_history
    lessons = list({s.title: s for s in reversed(past_lessons(school_class))}.values())[::-1]   # один урок - одна строка
    weak = {title for title, _ in to_repeat(class_history(school_class))}
    return page(request, "control.html", c=school_class, lessons=lessons, weak=weak, error=error)


@router.post("/classes/{class_id}/control")
def control(lesson: list[str] = Form([]), upload: UploadFile | None = File(None), school_class=Depends(own_class), db=Depends(get_db)):
    lessons = [s for s in past_lessons(school_class) if s.title in lesson]
    steps = list(dict.fromkeys(s.title for s in lessons))
    if not steps and (upload is None or not upload.filename):
        return go(f"/classes/{school_class.id}/control?error=" + quote("Отметьте урок или приложите образец контрольной."))
    survey = Survey(class_id=school_class.id, kind="control", title=CONTROL_TITLE, state={"steps": steps or [SAMPLE_TITLE]})
    db.add(survey)
    db.flush()
    try:
        attach_file(survey, upload)
    except files.FileError as error:
        db.rollback()
        return go(f"/classes/{school_class.id}/control?error=" + quote(str(error)))
    for task in failed_first(school_class, lessons):          # задания, которые уже были на этих уроках
        survey.links.append(SurveyTask(task=task, taken=False))
    db.commit()
    return go(tasks_url(survey))


# ---------- экран заданий ----------

@router.get("/surveys/{survey_id}/tasks")
def tasks_page(request: Request, step: int = 0, error: str = "", survey=Depends(own_survey)):
    if survey.status != "draft":
        return go(f"/classes/{survey.class_id}")
    sections = [(i, topic, [link for link in survey.links if link.task.topic == topic]) for i, topic in enumerate(steps_of(survey))]
    was = {link.task_id for s in past_lessons(survey.school_class) for link in s.links}     # задания, которые уже были на уроках
    return page(request, "tasks.html", s=survey, c=survey.school_class, links=survey.links, sections=sections, step=step, error=error,
                was=was, sample_title=SAMPLE_TITLE)


@router.post("/surveys/{survey_id}/ready")
def ready(survey=Depends(own_survey), db=Depends(get_db)):
    """«Готово»: опрос сохранён и появляется на экране класса как готовый. До этого он черновик."""
    if survey.status == "draft" and survey.tasks:
        survey.remember(saved=True)
        db.commit()
    return go(f"/classes/{survey.class_id}" + ("?tab=control" if survey.kind == "control" else ""))


@router.post("/surveys/{survey_id}/generate")
def generate(step: int = Form(0), place: str = Form(""), survey=Depends(own_survey), teacher=Depends(current_teacher), db=Depends(get_db)):
    steps = steps_of(survey)
    topic = steps[min(step, len(steps) - 1)] if steps else survey.title
    need = stations_need(teacher, place) if survey.kind == "stations" else need_for(survey, teacher)
    return go(tasks_url(survey, step, ask_ai(db, teacher, survey, [topic], need)))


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
    for link in survey.links:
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
