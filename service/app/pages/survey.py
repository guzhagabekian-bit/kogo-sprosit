"""Опрос на уроке: карточка ученика, ответы, у доски, итог."""
from datetime import date

from fastapi import APIRouter, Depends, Form, HTTPException, Request

from .. import rules
from ..common import current_teacher, go, own_survey, page
from ..db import Answer, AtBoard, Grade, Student, get_db

router = APIRouter()


# ---------- помощники ----------

def class_history(school_class):
    """Все ответы класса по порядку: {номер ученика: [ответ, ответ, ...]}."""
    history = {student.id: [] for student in school_class.students}
    for survey in sorted(school_class.surveys, key=lambda s: (s.date or date.today(), s.id)):
        for answer in survey.answers:
            history.setdefault(answer.student_id, []).append(answer)
    return history


def as_pairs(answers):
    """Ответы в том виде, в каком их понимают правила: [(уровень, отметка), ...]."""
    return [(a.task.level if a.task else 2, a.mark) for a in answers]


def queue_for(survey, student_ids):
    """Очередь на опрос: кого дольше не спрашивали, тот первый."""
    history = class_history(survey.school_class)
    last = {s: (history[s][-1].survey.date or date.today()) for s in student_ids if history.get(s)}
    queue = rules.make_queue(student_ids, last, {s: len(history.get(s, [])) for s in student_ids})
    if survey.kind == "control":                              # перед контрольной первыми идут те, кому эти уроки дались хуже
        topics = {task.topic for task in survey.tasks}
        bad = {s: sum(a.mark != "ok" for a in history.get(s, []) if a.task and a.task.topic in topics) for s in student_ids}
        queue.sort(key=lambda s: -bad[s])
    return queue


def get_queue(survey):
    return list((survey.state or {}).get("queue", []))


def seat_tasks(survey):
    return [t for t in survey.tasks if t.place == "seat"]


def board_tasks(survey):
    return [t for t in survey.tasks if t.place == "board"]


def used_tasks(survey):
    return {a.task_id for a in survey.answers} | {b.task_id for b in survey.at_board}


def set_grade(survey, student_id, value):
    """value: 2-5 ставит оценку, 0 убирает. Оценка у ученика за опрос одна. Если учитель выключил оценки, их нет."""
    if not survey.state.get("grades"):
        value = 0
    for grade in list(survey.grades):
        if grade.student_id == student_id:
            survey.grades.remove(grade)
    if value in (2, 3, 4, 5):
        survey.grades.append(Grade(student_id=student_id, value=value))


def grade_of(survey, student_id):
    return next((g.value for g in survey.grades if g.student_id == student_id), 0)


def finish(survey):
    """Заканчивает опрос и говорит, на какую страницу идти дальше."""
    if survey.at_board:                                       # у доски ещё кто-то стоит: сначала отметка ему
        return go(f"/surveys/{survey.id}/board/{survey.at_board[0].id}?ending=1")
    if not survey.answers:                                    # никого не спросили: опрос остаётся готовым
        survey.status = "draft"
        return go(f"/classes/{survey.class_id}" + ("?tab=control" if survey.kind == "control" else ""))
    survey.status = "check"
    survey.date = survey.date or date.today()
    return go(f"/surveys/{survey.id}/summary")


# ---------- карточка ученика ----------

@router.post("/surveys/{survey_id}/start")
def start(survey=Depends(own_survey), db=Depends(get_db)):
    if survey.status == "draft":
        if not seat_tasks(survey):
            return go(f"/surveys/{survey.id}/tasks?error=Возьмите хотя бы одно задание с места.")
        if survey.kind == "stations":
            return go(f"/surveys/{survey.id}/groups")
        survey.status = "going"
        survey.remember(queue=queue_for(survey, [s.id for s in survey.school_class.students]))
        db.commit()
    return go(f"/surveys/{survey.id}/card")


@router.post("/surveys/{survey_id}/grades")
def switch_grades(survey=Depends(own_survey), db=Depends(get_db)):
    """Ставить ли оценки в этом опросе. Решает учитель до начала."""
    if survey.status == "draft":
        survey.remember(grades=not survey.state.get("grades"))
        db.commit()
    return go(f"/classes/{survey.class_id}" + ("?tab=control" if survey.kind == "control" else ""))


@router.get("/surveys/{survey_id}/card")
def card_page(request: Request, task: int = 0, mark: str = "", survey=Depends(own_survey), teacher=Depends(current_teacher), db=Depends(get_db)):
    if survey.status != "going":
        return go(f"/surveys/{survey.id}/summary" if survey.status in ("check", "archive") else f"/classes/{survey.class_id}")
    stations = survey.kind == "stations"
    if stations and not survey.state.get("started"):
        return go(f"/surveys/{survey.id}/round")
    queue = get_queue(survey)
    student = db.get(Student, queue[0]) if queue else None
    last = survey.answers[-1] if survey.answers else None
    values = dict(s=survey, c=survey.school_class, student=student, last=last, seconds=None,
                  after=db.get(Student, queue[1]) if len(queue) > 1 else None)   # следующий: его карточка лежит под этой
    if stations:
        from .stations import seconds_left
        values.update(seconds=seconds_left(survey), round=survey.state["round"],
                      group_no=rules.group_at(0, survey.state["round"]) + 1, left=len(queue))   # «Группа 1: осталось спросить 4»
    if student is None:
        if not stations and not survey.at_board:              # спросили всех
            answer = finish(survey)
            db.commit()
            return answer
        return page(request, "card_end.html", **values)

    answers = class_history(survey.school_class)[student.id]
    used, seen = used_tasks(survey), {a.task_id for a in answers}
    tasks = {level: rules.sort_tasks([t for t in seat_tasks(survey) if t.level == level], used, seen) for level in (1, 2, 3)}
    tasks["board"] = [] if stations else rules.sort_tasks(board_tasks(survey), used, seen)
    advised = rules.nearest_level(rules.advise_level(as_pairs(answers)), [level for level in (1, 2, 3) if tasks[level]])
    for level, group in tasks.items():                        # это задание пришло от другого ученика или из «Отменить»
        for t in group:
            if t.id == task:
                group.remove(t)
                group.insert(0, t)
                advised = level
                break

    def score(chosen):
        return {"right": sum(a.mark == "ok" for a in chosen), "all": len(chosen)}
    stats = {level: score([a for a in answers if a.task and not a.at_board and a.task.level == level]) for level in (1, 2, 3)}
    stats["board"] = score([a for a in answers if a.at_board])
    tries = {}                                                # сколько учеников уже не справились с заданием в этом опросе
    for a in survey.answers:
        if a.mark != "ok" and a.task_id:                      # ответ у доски на своё задание учителя идёт без задания
            tries[a.task_id] = tries.get(a.task_id, 0) + 1
    data = {                                                  # всё, что нужно файлу card.js
        "tasks": {str(level): [{"id": t.id, "text": t.text, "answer": t.answer} for t in group] for level, group in tasks.items()},
        "level": str(advised or "board"), "mark": mark if mark in rules.MARKS else "",
        "grade": grade_of(survey, student.id), "tries": tries, "maxTries": teacher.max_tries, "student": student.id,
        "showUrl": f"/surveys/{survey.id}/show",
    }
    return page(request, "card.html", data=data, stats=stats, asked=answers[-1].survey if answers else None, **values)


@router.post("/surveys/{survey_id}/answer")
def save_answer(student_id: int = Form(), task_id: int = Form(0), mark: str = Form(""), grade: int = Form(0), action: str = Form("next"),
                survey=Depends(own_survey), db=Depends(get_db)):
    """Сюда приходит карточка после свайпа. action: next - дальше, again - ещё задание, pass - задание другому, board - к доске."""
    queue = get_queue(survey)
    card = f"/surveys/{survey.id}/card"
    if survey.status != "going" or student_id not in queue:   # например, кнопку нажали дважды
        return go(card)
    task_id = task_id if task_id in {t.id for t in survey.tasks} else None
    queue.remove(student_id)
    if action == "board":
        survey.at_board.append(AtBoard(student_id=student_id, task_id=task_id))
    elif mark in rules.MARKS:
        survey.answers.append(Answer(student_id=student_id, task_id=task_id, mark=mark))
        set_grade(survey, student_id, grade)
        if action == "again":
            queue.insert(0, student_id)
    else:
        queue.append(student_id)                              # отметки нет: ученик уходит в конец очереди
    survey.remember(queue=queue)
    db.commit()
    return go(f"{card}?task={task_id}" if action == "pass" and task_id else card)


@router.post("/surveys/{survey_id}/undo")
def undo(answer: int = Form(0), survey=Depends(own_survey), db=Depends(get_db)):
    """Отменяет последний ответ: карточка этого ученика возвращается."""
    if survey.status != "going" or not survey.answers:
        return go(f"/surveys/{survey.id}/card")
    last = survey.answers[-1]
    if answer and answer != last.id:                          # второе нажатие подряд: этот ответ уже отменён
        return go(f"/surveys/{survey.id}/card")
    survey.answers.remove(last)
    queue = [s for s in get_queue(survey) if s != last.student_id]
    survey.at_board[:] = [b for b in survey.at_board if b.student_id != last.student_id]
    if last.at_board:
        survey.at_board.append(AtBoard(student_id=last.student_id, task_id=last.task_id))
        url = f"/surveys/{survey.id}/card"
    else:
        queue.insert(0, last.student_id)
        url = f"/surveys/{survey.id}/card?task={last.task_id or 0}&mark={last.mark}"
    survey.remember(queue=queue)
    db.commit()
    return go(url)


@router.get("/surveys/{survey_id}/pick")
def pick_page(request: Request, survey=Depends(own_survey)):
    """«Выбрать самому»: ученики в том порядке, в каком их предложит сервис."""
    queue = get_queue(survey)
    students = {s.id: s for s in survey.school_class.students}
    if survey.kind == "stations":
        group = survey.state["groups"][rules.group_at(0, survey.state["round"])]
        students = {i: s for i, s in students.items() if i in group}
    order = [students[i] for i in queue if i in students] + [s for i, s in students.items() if i not in queue]
    return page(request, "pick.html", s=survey, students=order)


@router.post("/surveys/{survey_id}/pick")
def pick(student: list[int] = Form([]), survey=Depends(own_survey), db=Depends(get_db)):
    own = {s.id for s in survey.school_class.students}
    if survey.kind == "stations":                             # на станции «С учителем» сейчас только одна группа
        own &= set(survey.state["groups"][rules.group_at(0, survey.state["round"])])
    busy = {b.student_id for b in survey.at_board}            # кто у доски, того с места не спрашиваем
    chosen = [s for s in dict.fromkeys(student) if s in own - busy]
    survey.remember(queue=chosen + [s for s in get_queue(survey) if s not in chosen])
    db.commit()
    return go(f"/surveys/{survey.id}/card")


@router.post("/surveys/{survey_id}/show")
def show(student: int = Form(0), task: int = Form(0), survey=Depends(own_survey), db=Depends(get_db)):
    """Карточка сообщает, что сейчас показать на экране для класса."""
    survey.remember(screen={"student": student, "task": task})
    db.commit()
    return {"ok": True}


# ---------- у доски ----------

def own_place(survey, place_id):
    for place in survey.at_board:
        if place.id == place_id:
            return place
    raise HTTPException(404)


@router.get("/surveys/{survey_id}/board/{place_id}")
def board_page(request: Request, place_id: int, ending: int = 0, survey=Depends(own_survey)):
    place = own_place(survey, place_id)
    return page(request, "board.html", s=survey, place=place, ending=ending, grade=grade_of(survey, place.student_id))


@router.post("/surveys/{survey_id}/board/{place_id}")
def check_board(place_id: int, mark: str = Form(""), grade: int = Form(0), action: str = Form("done"), ending: int = Form(0),
                survey=Depends(own_survey), db=Depends(get_db)):
    """action: done - готово, more - ещё одно задание у доски, back - вернуть на место без записи."""
    place = own_place(survey, place_id)
    student_id = place.student_id
    back_url = f"/surveys/{survey.id}/card"
    if action == "back":
        survey.at_board.remove(place)
        survey.remember(queue=[student_id] + [s for s in get_queue(survey) if s != student_id])
    elif mark not in rules.MARKS:
        return go(f"/surveys/{survey.id}/board/{place_id}?ending={ending}")
    else:
        survey.answers.append(Answer(student_id=student_id, task_id=place.task_id, mark=mark, at_board=True))
        set_grade(survey, student_id, grade)
        if action == "more":
            mine = {a.task_id for a in survey.answers if a.student_id == student_id}
            fresh = [t for t in board_tasks(survey) if t.id not in mine]
            place.task = rules.sort_tasks(fresh, used_tasks(survey), set())[0] if fresh else None   # None - учитель даёт своё
            back_url = f"/surveys/{survey.id}/board/{place_id}?ending={ending}"
        else:
            survey.at_board.remove(place)
    db.flush()
    answer = finish(survey) if ending and action != "more" else go(back_url)
    db.commit()
    return answer


# ---------- итог и архив ----------

@router.post("/surveys/{survey_id}/finish")
def finish_survey(survey=Depends(own_survey), db=Depends(get_db)):
    answer = finish(survey) if survey.status == "going" else go(f"/classes/{survey.class_id}")
    db.commit()
    return answer


@router.get("/surveys/{survey_id}/summary")
def summary_page(request: Request, unfold: int = 0, survey=Depends(own_survey)):
    if survey.status not in ("check", "archive"):
        return go(f"/classes/{survey.class_id}")
    rows = {}                                                 # ученик -> его ответы, в порядке опроса
    for answer in survey.answers:
        rows.setdefault(answer.student, []).append(answer)
    return page(request, "summary.html", s=survey, c=survey.school_class, rows=rows, unfold=unfold, open=survey.status == "check",
                grades={g.student_id: g.value for g in survey.grades})


def must_be_open(survey):
    """Архив только для просмотра: менять итог можно, пока он не сохранён."""
    if survey.status != "check":
        raise HTTPException(403)


@router.post("/surveys/{survey_id}/fix/{answer_id}")
def fix_mark(answer_id: int, mark: str = Form(), survey=Depends(own_survey), db=Depends(get_db)):
    must_be_open(survey)
    student_id = 0
    for answer in survey.answers:
        if answer.id == answer_id and mark in rules.MARKS:
            answer.mark = mark
            student_id = answer.student_id
    db.commit()
    return go(f"/surveys/{survey.id}/summary?unfold={student_id}")


@router.post("/surveys/{survey_id}/grade/{student_id}")
def fix_grade(student_id: int, grade: int = Form(), survey=Depends(own_survey), db=Depends(get_db)):
    must_be_open(survey)
    if student_id in {a.student_id for a in survey.answers}:
        set_grade(survey, student_id, 0 if grade == grade_of(survey, student_id) else grade)
    db.commit()
    return go(f"/surveys/{survey.id}/summary?unfold={student_id}")


@router.post("/surveys/{survey_id}/close")
def close(day: date = Form(), survey=Depends(own_survey), db=Depends(get_db)):
    must_be_open(survey)
    survey.date = min(day, date.today())
    survey.status = "archive"
    db.commit()
    return go(f"/classes/{survey.class_id}" + ("?tab=control" if survey.kind == "control" else ""))
