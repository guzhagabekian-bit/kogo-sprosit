"""Учебные классы с выдуманными учениками: новый учитель сразу видит, как всё работает."""
import json
from datetime import date, timedelta
from pathlib import Path

from .db import Answer, SchoolClass, Student, Survey, SurveyTask, Task

PLACE = {"o": "seat", "b": "board"}


def add_demo(db, teacher):
    for info in json.loads((Path(__file__).parent / "demo.json").read_text(encoding="utf-8")):
        school_class = SchoolClass(teacher_id=teacher.id, name=info["name"], subject=info["subject"])
        school_class.students = [Student(last=l, first=f, middle=m) for l, f, m in info["pupils"]]
        db.add(school_class)
        db.flush()                                  # база выдаёт номера новым записям
        students = list(school_class.students)
        events = []                                 # (сколько дней назад, опрос, ответы)
        tasks = {}                                  # название урока -> его задания
        for lesson in info["lessons"]:
            tasks[lesson["title"]] = [Task(class_id=school_class.id, topic=lesson["title"], text=t["text"], answer=t["answer"],
                                           typical_error=t["typical_error"], level=t["level"], place=PLACE[t["kind"]])
                                      for t in lesson["tasks"]]
            survey = Survey(kind="lesson", title=lesson["title"], status="archive")
            survey.links = [SurveyTask(task=t, taken=True) for t in tasks[lesson["title"]]]
            events.append((lesson["days_ago"], survey, [(s, lesson["title"], t, mark) for s, t, mark in lesson["answers"]]))
        for control in info["controls"]:
            survey = Survey(kind="control", title="Перед контрольной", status="archive")
            survey.links = [SurveyTask(task=t, taken=True) for title in control["lessons"] for t in tasks[title]]
            events.append((control["days_ago"], survey, control["answers"]))
        for days_ago, survey, answers in sorted(events, key=lambda e: -e[0]):     # от старых к новым
            survey.date = date.today() - timedelta(days=days_ago)
            school_class.surveys.append(survey)
            for s, title, t, mark in answers:
                task = tasks[title][t]
                survey.answers.append(Answer(student=students[s], task=task, mark=mark, at_board=task.place == "board"))
            db.flush()
    db.commit()
