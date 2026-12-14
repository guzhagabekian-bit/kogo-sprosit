"""Классы: список, состав класса, главный экран класса, архив."""
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sqlalchemy import delete, select

from ..common import current_teacher, go, own_class, page
from ..db import Answer, AtBoard, Grade, SchoolClass, Student, get_db
from .prepare import SAMPLE_TITLE

router = APIRouter()


def read_names(text):
    """Из вставленного списка делает учеников: одна строка - один ученик, «Фамилия Имя Отчество»."""
    students = []
    for line in text.splitlines():
        words = line.strip().split()
        if words and words[0].rstrip(".").isdigit():          # убираем номер в начале строки: «1. Павлов»
            words = words[1:]
        if words:
            students.append(Student(last=words[0], first=words[1] if len(words) > 1 else "", middle=" ".join(words[2:])))
    return students


@router.get("/")
def start_page(request: Request):
    return page(request, "start.html")


@router.get("/classes")
def classes_page(request: Request, teacher=Depends(current_teacher), db=Depends(get_db)):
    classes = db.scalars(select(SchoolClass).where(SchoolClass.teacher_id == teacher.id).order_by(SchoolClass.id)).all()
    return page(request, "classes.html", classes=classes)


@router.get("/classes/new")
def new_class_page(request: Request, teacher=Depends(current_teacher)):
    return page(request, "class_new.html")


@router.post("/classes/new")
def new_class(name: str = Form(), subject: str = Form(), names: str = Form(), teacher=Depends(current_teacher), db=Depends(get_db)):
    school_class = SchoolClass(teacher_id=teacher.id, name=name.strip(), subject=subject.strip(), students=read_names(names))
    db.add(school_class)
    db.commit()
    return go(f"/classes/{school_class.id}")


@router.get("/classes/{class_id}/edit")
def edit_class_page(request: Request, school_class=Depends(own_class)):
    return page(request, "class_edit.html", c=school_class)


@router.post("/classes/{class_id}/add")
def add_students(names: str = Form(), school_class=Depends(own_class), db=Depends(get_db)):
    school_class.students.extend(read_names(names))
    db.commit()
    return go(f"/classes/{school_class.id}/edit")


@router.post("/classes/{class_id}/remove/{student_id}")
def remove_student(student_id: int, school_class=Depends(own_class), db=Depends(get_db)):
    """Убранный ученик исчезает отовсюду: из списка, очередей, групп, архива и статистики."""
    student = db.get(Student, student_id)
    if student is None or student.class_id != school_class.id:
        raise HTTPException(404)
    for table in (Answer, Grade, AtBoard):
        db.execute(delete(table).where(table.student_id == student_id))
    for survey in school_class.surveys:
        state = survey.state or {}
        if "queue" in state:
            survey.remember(queue=[s for s in state["queue"] if s != student_id])
        if "groups" in state:
            survey.remember(groups=[[s for s in group if s != student_id] for group in state["groups"]])
    db.delete(student)
    db.commit()
    return go(f"/classes/{school_class.id}/edit")


@router.get("/classes/{class_id}")
def class_page(request: Request, tab: str = "lesson", school_class=Depends(own_class), db=Depends(get_db)):
    """Главный экран класса. Две вкладки: lesson - «Перед уроком», control - «Перед контрольной»."""
    kinds = ("control",) if tab == "control" else ("lesson", "stations")
    for survey in school_class.surveys:                       # итог посмотрели и ушли: опрос уходит в архив с датой из итога
        if survey.status == "check":
            survey.status = "archive"
    db.commit()
    ready = [s for s in school_class.surveys if s.kind in kinds and s.status != "archive"]   # черновики тоже: учитель вернётся к ним
    return page(request, "class.html", c=school_class, tab=tab, ready=ready[::-1], sample_title=SAMPLE_TITLE)


@router.get("/classes/{class_id}/archive")
def archive_page(request: Request, tab: str = "lesson", school_class=Depends(own_class)):
    surveys = [s for s in school_class.surveys if s.status == "archive" and (s.kind == "control") == (tab == "control")]
    return page(request, "archive.html", c=school_class, tab=tab, surveys=sorted(surveys, key=lambda s: (s.date, s.id), reverse=True),
                sample_title=SAMPLE_TITLE)
