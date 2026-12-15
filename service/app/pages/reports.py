"""Ученики, статистика класса и выгрузка в файлы."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from .. import export, rules
from ..common import long_date, own_class, own_survey, page
from .prepare import SAMPLE_TITLE
from .survey import class_history

router = APIRouter()
FILE_TYPES = {"pdf": ("application/pdf", export.to_pdf),
              "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", export.to_docx)}


def send_file(name, ending, lines):
    if ending not in FILE_TYPES:
        raise HTTPException(404)
    mime, build = FILE_TYPES[ending]
    return Response(build(lines), media_type=mime, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}.{ending}"})


def to_repeat(history):
    """Что повторить: три урока, с которыми не справилось больше всего учеников.
    Считаем учеников, а не ответы: у каждого смотрим его последний ответ по этому уроку."""
    lessons = {}                                             # урок -> {ученик: последняя отметка}
    for student_id, answers in history.items():
        for title, got in by_topic(answers).items():
            lessons.setdefault(title, {})[student_id] = got[-1].mark
    counts = [(title, {mark: list(last.values()).count(mark) for mark in rules.MARKS}) for title, last in lessons.items()]
    counts = [x for x in counts if x[1]["part"] or x[1]["no"]]        # с чем справились все, повторять не надо
    # сначала по числу не справившихся, а не по доле: пробный опрос с одним ответом не встаёт первым; при равном числе - по доле
    return sorted(counts, key=lambda x: (-(x[1]["part"] + x[1]["no"]), x[1]["ok"] / sum(x[1].values())))[:3]


def not_solved(answers):
    """Задания, на которые последний ответ ученика не был верным."""
    last = {}
    for a in answers:
        if a.task:
            last[a.task] = a.mark
    return [task for task, mark in last.items() if mark != "ok"]


def by_topic(answers):
    topics = {}
    for a in answers:
        if a.task and a.task.topic != SAMPLE_TITLE:          # задания по образцу контрольной ни к какому уроку не относятся
            topics.setdefault(a.task.topic, []).append(a)
    return topics


@router.get("/classes/{class_id}/students")
def students_page(request: Request, school_class=Depends(own_class)):
    return page(request, "students.html", c=school_class)


@router.get("/classes/{class_id}/students/{student_id}")
def student_page(request: Request, student_id: int, school_class=Depends(own_class)):
    student = next((s for s in school_class.students if s.id == student_id), None)
    if student is None:
        raise HTTPException(404)
    answers = class_history(school_class)[student.id]
    levels = {name: [a for a in answers if a.task and a.task.level == level] for level, name in rules.LEVELS.items()}
    return page(request, "student.html", c=school_class, student=student, answers=answers[::-1],
                levels={name: (sum(a.mark == "ok" for a in got), len(got)) for name, got in levels.items()})


@router.get("/classes/{class_id}/stats")
def stats_page(request: Request, school_class=Depends(own_class)):
    history = class_history(school_class)
    surveys = sorted((s for s in school_class.surveys if s.status == "archive"), key=lambda s: (s.date, s.id))[-12:]
    cells = {(a.student_id, s.id): a.mark for s in surveys for a in s.answers}      # последняя отметка ученика в опросе
    return page(request, "stats.html", c=school_class, surveys=surveys[::-1], cells=cells,   # свежие уроки слева
                repeat=to_repeat(history))


# ---------- файлы ----------

def task_lines(survey):
    lines = [("h1", survey.title), ("small", f"{survey.school_class.name} · {survey.school_class.subject}")]
    for i, t in enumerate(survey.tasks, 1):
        lines += [("h2", f"Задание {i}. {rules.LEVELS[t.level].capitalize()}, {rules.PLACES[t.place]}"), ("p", t.text)]
        lines += [("small", "Ответ: " + t.answer)] if t.answer else []
    return lines


@router.get("/surveys/{survey_id}/export.{ending}")
def export_tasks(ending: str, survey=Depends(own_survey)):
    return send_file(survey.title, ending, task_lines(survey))


@router.get("/surveys/{survey_id}/summary.{ending}")
def export_summary(ending: str, survey=Depends(own_survey)):
    grades = {g.student_id: g.value for g in survey.grades}
    lines = [("h1", survey.title), ("small", f"{survey.school_class.name} · {survey.school_class.subject} · {long_date(survey.date)}")]
    shown = set()
    for a in survey.answers:
        if a.student_id not in shown:
            shown.add(a.student_id)
            lines.append(("h2", a.student.full + (f": оценка {grades[a.student_id]}" if a.student_id in grades else "")))
            for x in (x for x in survey.answers if x.student_id == a.student_id):
                lines.append(("p", f"{rules.MARKS[x.mark]}. {x.task.text if x.task else 'Задание учителя'}"))
    return send_file("Итог. " + survey.title, ending, lines)


@router.get("/surveys/{survey_id}/stations.{ending}")
def export_stations(ending: str, survey=Depends(own_survey)):
    """«Распечатать всё к уроку»: четыре листа. Два на столы (без ответов), группы на доску и ответы для учителя.
    Ученики пишут в тетради, поэтому листы остаются на столе для следующей группы."""
    paper = sorted((t for t in survey.tasks if t.place == "paper"), key=lambda t: t.level)    # последнее - самое сложное
    group = [t for t in survey.tasks if t.place == "group"]
    groups = (survey.state or {}).get("groups") or []
    seats = max((len(g) for g in groups), default=max(1, -(-len(survey.school_class.students) // 3)))   # мест за столом
    lines = [("small", f"Копий: {seats}"), ("h1", "Станция «Самостоятельно»"), ("p", survey.title),
             ("small", "Решайте в тетради по порядку. Последнее задание самое сложное.")]
    lines += [("p", f"{i}. {t.text}") for i, t in enumerate(paper, 1)]
    lines += [("break", ""), ("small", f"Копий: {-(-seats // 3)}"), ("h1", "Станция «В группе»"), ("p", survey.title),
              ("small", "Решайте втроём. Объясните друг другу каждый шаг.")]
    lines += [("p", t.text) for t in group]
    if groups:
        students = {st.id: st for st in survey.school_class.students}
        lines += [("break", ""), ("small", "Копий: 1, на доску"), ("h1", "Группы"), ("p", survey.title)]
        for i, g in enumerate(groups, 1):
            lines += [("h2", f"Группа {i}"), ("p", ", ".join(sorted(students[x].short for x in g if x in students)))]
        lines.append(("h2", "Кто где сидит"))
        for r in range(rules.ROUNDS):
            places = ", ".join(f"«{name}»: Группа {rules.group_at(i, r) + 1}" for i, name in enumerate(rules.STATIONS))
            lines.append(("p", f"Круг {r + 1}. {places}"))
    lines += [("break", ""), ("small", "Копий: 1, для учителя"), ("h1", "Ответы к листам"), ("p", survey.title),
              ("h2", "Станция «Самостоятельно»")]
    lines += [("p", f"{i}. {t.text} Ответ: {t.answer or 'нет'}") for i, t in enumerate(paper, 1)]
    lines.append(("h2", "Станция «В группе»"))
    lines += [("p", f"{t.text} Ответ: {t.answer or 'нет'}") for t in group]
    return send_file("Всё к уроку", ending, lines)


@router.get("/classes/{class_id}/report.{ending}")
def export_class(ending: str, school_class=Depends(own_class)):
    history = class_history(school_class)
    lines = [("h1", f"{school_class.name} · {school_class.subject}"), ("h2", "Верные ответы учеников")]
    for s in school_class.students:
        got = history[s.id]
        lines.append(("p", f"{s.full}: " + (f"{sum(a.mark == 'ok' for a in got)} из {len(got)}" if got else "ещё не отвечал(а)")))
    lines.append(("h2", "Что повторить перед контрольной"))
    for title, n in to_repeat(history):
        lines.append(("p", f"{title}. Учеников справились: {n['ok']}, частично: {n['part']}, не справились: {n['no']}"))
    return send_file(f"Отчёт {school_class.name}", ending, lines)


@router.get("/classes/{class_id}/sheets.{ending}")
def export_sheets(ending: str, school_class=Depends(own_class)):
    """Листы подготовки: каждому ученику страница с заданиями, которые у него пока не получились."""
    history = class_history(school_class)
    lines = []
    for s in school_class.students:
        tasks = not_solved(history[s.id])
        if not tasks:
            continue
        lines += [("break", "")] if lines else []
        lines += [("h1", s.full), ("small", f"{school_class.subject.capitalize()}. Реши эти задания перед контрольной")]
        lines += [("p", f"{i}. {t.text}") for i, t in enumerate(tasks, 1)]
    return send_file("Листы подготовки", ending, lines or [("h1", "Все справились")])
