"""Проход по сервису, как его проходит учитель: от регистрации до выгрузки в файл."""
import io
from pathlib import Path
import re
import unittest
from unittest import mock

from docx import Document
from fastapi.testclient import TestClient
from pptx import Presentation
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import ai, config, export
from app.db import AiCall, Answer, Grade, SchoolClass, Survey, Task, engine
from app.main import app
from app.pages.reports import to_repeat


def sample_files():
    """По одному маленькому файлу каждого вида."""
    doc, out_doc = Document(), io.BytesIO()
    doc.add_paragraph("Умножение дробей"); doc.save(out_doc)
    show, out_show = Presentation(), io.BytesIO()
    slide = show.slides.add_slide(show.slide_layouts[5]); slide.shapes.title.text = "Умножение дробей"; show.save(out_show)
    pdf = export.to_pdf([("h1", "Умножение дробей")])
    return {"a.txt": "Умножение дробей".encode(), "a.pdf": pdf, "a.docx": out_doc.getvalue(), "a.pptx": out_show.getvalue()}


class Teacher:
    """Один учитель в своём браузере."""

    def __init__(self):
        self.http = TestClient(app)
        self.page = self.http.get("/classes")                        # никакой регистрации: классы открываются сразу
        self.class_id = int(re.search(r"/classes/(\d+)\"", self.page.text).group(1))

    def get(self, url):
        self.page = self.http.get(url)
        return self.page

    def post(self, url, **data):
        self.page = self.http.post(url, data=data)
        return self.page

    def survey_id(self):
        return int(re.search(r"/surveys/(\d+)", str(self.page.url)).group(1))

    def prepared(self, title="Умножение дробей", kind="lesson"):
        """Готовит опрос и берёт все задания."""
        self.post(f"/classes/{self.class_id}/prepare/{kind}", title=title)
        number = self.survey_id()
        self.post(f"/surveys/{number}/take-all", step=0)
        return number

    def card(self, number):
        """Открывает карточку и возвращает ученика, который на ней."""
        self.get(f"/surveys/{number}/card")
        found = re.search(r'name="student_id" value="(\d+)"', self.page.text)
        return int(found.group(1)) if found else None


def in_db(question):
    with Session(engine) as db:
        return db.scalars(question).all()


class Scenario(unittest.TestCase):
    def setUp(self):
        self.t = Teacher()

    def answer(self, number, student, **data):
        task = in_db(select(Task).where(Task.topic == "Умножение дробей", Task.place == "seat").order_by(Task.id.desc()))[0]
        return self.t.post(f"/surveys/{number}/answer", student_id=student, task_id=data.pop("task_id", task.id), **data)

    def test_whole_lesson(self):
        t = self.t
        number = t.prepared()
        t.post(f"/surveys/{number}/start")
        first = t.card(number)
        self.answer(number, first, mark="ok", grade=5)
        second = t.card(number)
        self.assertNotEqual(first, second)
        self.answer(number, second)                                   # смахнули без отметки: записи нет
        self.assertEqual(len(in_db(select(Answer).where(Answer.survey_id == number))), 1)
        third = t.card(number)
        self.assertNotIn(third, (first, second))
        self.answer(number, third, mark="no", action="again")         # ещё одно задание тому же
        self.assertEqual(t.card(number), third)
        self.answer(number, third, mark="ok", grade=4)
        t.post(f"/surveys/{number}/finish")
        self.assertIn("/summary", str(t.page.url))
        self.assertEqual(t.page.text.count('class="person"'), 2)
        t.post(f"/surveys/{number}/close", day="2026-12-01")
        survey = in_db(select(Survey).where(Survey.id == number))[0]
        self.assertEqual((survey.status, str(survey.date)), ("archive", "2026-12-01"))
        answer = in_db(select(Answer).where(Answer.survey_id == number))[0]
        self.assertEqual(t.post(f"/surveys/{number}/fix/{answer.id}", mark="no").status_code, 403)      # архив не меняется
        self.assertEqual(t.post(f"/surveys/{number}/grade/{first}", grade=2).status_code, 403)

    def test_grades_only_when_teacher_wants(self):
        t = self.t
        number = t.prepared()
        t.post(f"/surveys/{number}/start")
        first = t.card(number)
        self.assertNotIn('data-choice="grade"', t.page.text)              # оценки выключены: на карточке их нет
        self.answer(number, first, mark="ok", grade=5)
        self.assertEqual(in_db(select(Grade).where(Grade.survey_id == number)), [])
        other = t.prepared()
        t.post(f"/surveys/{other}/grades")                                 # учитель включил оценки до начала
        t.post(f"/surveys/{other}/start")
        second = t.card(other)
        self.assertIn('data-choice="grade"', t.page.text)
        self.answer(other, second, mark="ok", grade=5)
        self.assertEqual([g.value for g in in_db(select(Grade).where(Grade.survey_id == other))], [5])

    def test_summary_leaves_class_screen(self):
        t = self.t
        number = t.prepared()
        t.post(f"/surveys/{number}/start")
        self.answer(number, t.card(number), mark="ok")
        t.post(f"/surveys/{number}/finish")
        self.assertIn("/summary", str(t.page.url))                        # итог учитель видит сразу
        survey = in_db(select(Survey).where(Survey.id == number))[0]
        t.get(f"/classes/{survey.class_id}")                               # ушёл с итога, не нажав «Сохранить»
        self.assertNotIn("Открыть итог", t.page.text)
        self.assertNotIn(f"/surveys/{number}/", t.page.text)
        self.assertEqual(in_db(select(Survey).where(Survey.id == number))[0].status, "archive")

    def test_undo_returns_card(self):
        t = self.t
        number = t.prepared()
        t.post(f"/surveys/{number}/start")
        first = t.card(number)
        self.answer(number, first, mark="part", grade=3)
        t.post(f"/surveys/{number}/undo")
        self.assertIn(f'name="student_id" value="{first}"', t.page.text)
        self.assertIn('"mark": "part"', t.page.text)
        self.assertEqual(in_db(select(Answer).where(Answer.survey_id == number)), [])

    def test_double_undo_removes_one_answer(self):
        """Два быстрых нажатия «Отменить» стирают один ответ, а не два."""
        t = self.t
        number = t.prepared()
        t.post(f"/surveys/{number}/start")
        self.answer(number, t.card(number), mark="ok")
        self.answer(number, t.card(number), mark="no")
        answer = re.search(r'name="answer" value="(\d+)"', t.get(f"/surveys/{number}/card").text).group(1)
        t.post(f"/surveys/{number}/undo", answer=answer)
        t.post(f"/surveys/{number}/undo", answer=answer)                   # второе нажатие ушло с той же страницы
        self.assertEqual(len(in_db(select(Answer).where(Answer.survey_id == number))), 1)

    def test_double_click_saves_once(self):
        t = self.t
        number = t.prepared()
        t.post(f"/surveys/{number}/start")
        first = t.card(number)
        self.answer(number, first, mark="ok")
        self.answer(number, first, mark="ok")
        self.assertEqual(len(in_db(select(Answer).where(Answer.survey_id == number))), 1)

    def test_board_and_second_task(self):
        t = self.t
        number = t.prepared()
        t.post(f"/surveys/{number}/start")
        first = t.card(number)
        self.answer(number, first, action="board")
        self.assertIn("У доски:", t.page.text)
        t.post(f"/surveys/{number}/finish")                            # закончить нельзя, пока у доски кто-то стоит
        place = str(t.page.url).split("?")[0]
        t.post(place, mark="ok", grade=5, action="more")
        t.post(place, mark="part", grade=4, action="done", ending=1)
        self.assertIn("/summary", str(t.page.url))
        answers = in_db(select(Answer).where(Answer.survey_id == number))
        self.assertEqual([(a.mark, a.at_board) for a in answers], [("ok", True), ("part", True)])
        self.assertNotEqual(answers[0].task_id, answers[1].task_id)

    def test_card_opens_after_board_answer_without_task(self):
        """Один ответил неверно, другой у доски без задания получил «нет»: карточка должна открыться, опрос не заперт."""
        t = self.t
        number = t.prepared()
        t.post(f"/surveys/{number}/start")
        self.answer(number, t.card(number), mark="no")
        self.answer(number, t.card(number), action="board", task_id=0)     # к доске со «своим заданием» учителя
        t.post(f"/surveys/{number}/finish")                            # пока у доски кто-то стоит, откроется его экран
        self.assertIn("/board/", str(t.page.url))
        t.post(str(t.page.url).split("?")[0], mark="no", action="done")
        self.assertEqual(in_db(select(Answer).where(Answer.survey_id == number, Answer.at_board))[0].task_id, None)
        self.assertEqual(t.get(f"/surveys/{number}/card").status_code, 200)
        self.assertIsNotNone(t.card(number))

    def test_button_works_again_if_network_hangs(self):
        """Второе нажатие не отправляется, но если ответа нет 6 секунд, кнопка снова работает. Запрос к ИИ не повторяется."""
        script = Path("app/static/app.js").read_text(encoding="utf-8")
        self.assertIn("if (form.dataset.sent) return event.preventDefault();", script)
        self.assertIn("if (!form.dataset.wait) setTimeout(() => delete form.dataset.sent, 6000);", script)

    def test_phone_keeps_styles_and_scripts(self):
        """Стили и скрипты с номером версии в адресе телефон хранит у себя. Методичку без номера версии - нет."""
        page = self.t.get("/classes").text
        for address in re.findall(r'"(/static/[^"]+\?v=\d+)"', page):
            self.assertIn("immutable", self.t.get(address).headers["cache-control"])
        self.assertIn("/static/style.css?v=", page)
        self.assertNotIn("cache-control", self.t.get("/static/metodichka.html").headers)

    def test_database_writes_through_journal(self):
        """База пишет через журнал: кнопка не ждёт, пока диск хостинга подтвердит каждую запись."""
        with engine.connect() as db:
            self.assertEqual(db.exec_driver_sql("PRAGMA journal_mode").scalar(), "wal")
            self.assertEqual(db.exec_driver_sql("PRAGMA synchronous").scalar(), 1)
            self.assertEqual(db.exec_driver_sql("PRAGMA foreign_keys").scalar(), 1)

    def test_own_board_task_and_versions(self):
        t = self.t
        number = t.prepared()
        t.post(f"/surveys/{number}/task", text="Решите у доски", answer="42", place="board", level=3)
        self.assertIn("Ответ: 42", t.page.text)
        link = re.findall(rf"/surveys/{number}/task/(\d+)", t.page.text)[-1]
        t.post(f"/surveys/{number}/task", text="Новый текст", answer="43", place="board", level=3, link_id=link)
        self.assertIn("Решите у доски", t.get(f"/surveys/{number}/task/{link}").text)

    def test_editing_past_task_does_not_change_archive(self):
        t = self.t
        number = t.prepared()
        page = t.get(f"/surveys/{number}/past").text
        task_id = int(re.search(r'name="task" value="(\d+)"', page).group(1))
        before = in_db(select(Task).where(Task.id == task_id))[0].text
        t.post(f"/surveys/{number}/past", task=task_id)
        link = re.findall(rf"/surveys/{number}/task/(\d+)", t.page.text)[-1]
        t.post(f"/surveys/{number}/task", text="Другое", answer="", place="seat", level=1, link_id=link)
        self.assertEqual(in_db(select(Task).where(Task.id == task_id))[0].text, before)

    def test_control_by_lessons(self):
        """Один экран: уроки и образец. Дальше задания с уроков с отметкой, новые - по кнопке в уроке."""
        t = self.t
        page = t.get(f"/classes/{t.class_id}/control").text
        self.assertIn("checked", page)                                   # слабые уроки отмечены сами
        titles = re.findall(r'name="lesson" value="([^"]+)"', page)[:2]
        calls = len(in_db(select(AiCall)))
        t.post(f"/classes/{t.class_id}/control", lesson=titles)
        number = t.survey_id()
        self.assertEqual(len(in_db(select(AiCall))), calls)               # ИИ сам ничего не придумывает
        self.assertIn("↺ было на уроке", t.page.text)
        self.assertNotIn("Урок 1 из", t.page.text)
        for title in titles:
            self.assertIn(title, t.page.text)
        with mock.patch.object(ai, "generate", wraps=ai.generate) as asked:
            t.post(f"/surveys/{number}/generate", step=1)
        self.assertEqual(asked.call_args.args[2], [titles[1]])           # запрос только по одному уроку
        made = in_db(select(Task).where(Task.text.like("Учебное%"), Task.class_id == t.class_id))
        self.assertEqual({x.topic for x in made}, {titles[1]})
        t.post(f"/surveys/{number}/take-all")
        t.post(f"/surveys/{number}/ready")
        self.assertIn("Начать опрос", t.get(f"/classes/{t.class_id}?tab=control").text)
        t.post(f"/surveys/{number}/start")
        self.assertIsNotNone(t.card(number))

    def test_control_by_sample(self):
        t = self.t
        t.post(f"/classes/{t.class_id}/control")
        self.assertIn("Отметьте урок или приложите образец", t.page.text)
        t.page = t.http.post(f"/classes/{t.class_id}/control", files={"upload": ("k.txt", "1) Сложите 1/2 и 1/3".encode())})
        number = t.survey_id()
        self.assertIn("Образец контрольной", t.page.text)
        with mock.patch.object(ai, "generate", wraps=ai.generate) as asked:
            t.post(f"/surveys/{number}/generate", step=0)
        self.assertTrue(asked.call_args.kwargs["like_sample"])
        self.assertIn("Сложите 1/2 и 1/3", asked.call_args.kwargs["sample"])
        self.assertIn("Учебное задание", t.page.text)

    def test_control_prompt_has_lesson_sample_and_mistakes(self):
        text = ai.build_prompt("математика", "5Б", ["Смешанные числа"], [(1, 2, "seat")], like_sample=True,
                               sample="1) 2 1/3 + 1 3/4", failed=["Вычислите 2 1/3 + 1 3/4."])
        self.assertIn("Урок: Смешанные числа.", text)
        self.assertIn("<образец>", text)
        self.assertIn("класс ошибался", text)
        self.assertNotIn("typical_error", text)

    def test_draft_until_ready(self):
        """Опрос готов только после «Готово». До этого он черновик на экране класса."""
        t = self.t
        number = t.prepared(title="Деление дробей")
        page = t.get(f"/classes/{t.class_id}").text
        self.assertIn("Черновик", page)
        self.assertNotIn(f"/surveys/{number}/start", page)
        t.post(f"/surveys/{number}/ready")
        page = t.get(f"/classes/{t.class_id}").text
        self.assertNotIn("Черновик", page)
        self.assertIn(f"/surveys/{number}/start", page)

    def test_four_file_formats(self):
        for name, data in sample_files().items():
            page = self.t.http.post(f"/classes/{self.t.class_id}/prepare/lesson", data={"title": "Урок " + name}, files={"upload": (name, data)})
            self.assertIn("/tasks", str(page.url), name)
            survey = in_db(select(Survey).where(Survey.title == "Урок " + name))[-1]
            self.assertIn("Умножение дробей", survey.material, name)

    def test_stations(self):
        t = self.t
        number = t.prepared(kind="stations")
        t.get(f"/surveys/{number}/groups")
        t.post(f"/surveys/{number}/stations/start")
        asked = set()
        for r in range(3):
            self.assertIn(f"Круг {r + 1} из 3", t.get(f"/surveys/{number}/round").text)
            t.post(f"/surveys/{number}/round/start")
            student = t.card(number)
            asked.add(student)
            self.answer(number, student, mark="ok")
            t.post(f"/surveys/{number}/round/next")
        self.assertIn("/summary", str(t.page.url))
        self.assertEqual(len(asked), 3)

    def test_no_class_screen_anywhere(self):
        """Экрана для класса больше нет: ни ссылки под карточкой, ни страницы, ни запроса при каждой карточке."""
        t = self.t
        number = t.prepared()
        t.post(f"/surveys/{number}/start")
        card = t.get(f"/surveys/{number}/card").text
        self.assertNotIn("Экран для класса", card)
        self.assertNotIn("/screen/", card)
        self.assertNotIn("showUrl", card)
        survey = in_db(select(Survey).where(Survey.id == number))[0]
        self.assertEqual(TestClient(app).get(f"/screen/{survey.token}").status_code, 404)
        self.assertEqual(t.post(f"/surveys/{number}/show", student=1, task=1).status_code, 404)
        self.assertNotIn("fetch(", Path("app/static/card.js").read_text(encoding="utf-8"))

    def test_strangers_see_nothing(self):
        number = self.t.prepared()
        other = Teacher()
        for url in (f"/classes/{self.t.class_id}", f"/classes/{self.t.class_id}/report.pdf", f"/surveys/{number}/tasks", f"/surveys/{number}/export.pdf"):
            self.assertEqual(other.get(url).status_code, 404, url)
        self.assertEqual(other.post(f"/surveys/{number}/delete").status_code, 404)
        self.assertEqual(TestClient(app).get(f"/classes/{self.t.class_id}").status_code, 404)      # и новичок без cookie тоже

    def test_comes_back_to_the_same_classes(self):
        page = self.t.get("/classes").text
        self.assertEqual(page.count('class="tile"'), 2)
        self.assertIn(f'/classes/{self.t.class_id}"', page)

    def test_mistakes_look_human(self):
        page = self.t.get("/nothing")
        self.assertEqual(page.status_code, 404)
        self.assertIn("Такой страницы нет", page.text)
        self.assertIn("Не все поля заполнены", self.t.post("/classes/new", name="6А").text)

    def test_ai_total_limit(self):
        """Новый посетитель без cookie не обходит общий лимит."""
        db = Session(engine)
        used = len(db.scalars(select(AiCall)).all())
        db.close()
        old, config.AI_TOTAL_LIMIT = config.AI_TOTAL_LIMIT, used + 1
        try:
            self.t.post(f"/classes/{self.t.class_id}/prepare/lesson", title="Тема")
            other = Teacher()
            other.post(f"/classes/{other.class_id}/prepare/lesson", title="Тема")
            page = other.page.text
            self.assertIn("запросы к ИИ закончились", page)
        finally:
            config.AI_TOTAL_LIMIT = old

    def test_ai_limit(self):
        old, config.AI_DAILY_LIMIT = config.AI_DAILY_LIMIT, 1
        try:
            number = self.t.prepared()
            self.t.post(f"/surveys/{number}/generate", step=0)
            self.assertIn("запросы к ИИ закончились", self.t.page.text)
        finally:
            config.AI_DAILY_LIMIT = old

    def test_without_key_teacher_can_work(self):
        old, config.AI_FAKE, config.GIGACHAT_KEY = config.AI_FAKE, False, ""
        try:
            self.t.post(f"/classes/{self.t.class_id}/prepare/lesson", title="Умножение дробей")
            self.assertIn("ИИ сейчас недоступен", self.t.page.text)
            self.assertNotIn(".env", self.t.page.text)        # учителю не говорим про файлы сервера
            number = self.t.survey_id()
            self.t.post(f"/surveys/{number}/task", text="Своё", answer="1", place="seat", level=1)
            self.t.post(f"/surveys/{number}/start")
            self.assertIsNotNone(self.t.card(number))
        finally:
            config.AI_FAKE = old

    def test_removed_student_disappears(self):
        t = self.t
        number = t.prepared()
        t.post(f"/surveys/{number}/start")
        student = t.card(number)
        t.post(f"/classes/{t.class_id}/remove/{student}")
        self.assertEqual(in_db(select(Answer).where(Answer.student_id == student)), [])
        self.assertNotEqual(t.card(number), student)

    def test_failed_ai_keeps_survey_and_limit(self):
        """ИИ не ответил: опрос виден на экране класса, а запрос не списан из лимита."""
        t = self.t
        old, config.AI_FAKE, config.GIGACHAT_KEY = config.AI_FAKE, False, ""
        try:
            calls = len(in_db(select(AiCall)))
            t.post(f"/classes/{t.class_id}/prepare/lesson", title="Сложение дробей")
            self.assertEqual(len(in_db(select(AiCall))), calls)
        finally:
            config.AI_FAKE = old
        number = t.survey_id()
        page = t.get(f"/classes/{t.class_id}").text
        self.assertIn("Сложение дробей", page)
        self.assertIn("Черновик", page)
        self.assertIn(f'href="/surveys/{number}/tasks">Продолжить подготовку', page)

    def test_offered_tasks_not_lost(self):
        """ИИ предложил задания, учитель ушёл, не взяв их: опрос остаётся на экране класса."""
        t = self.t
        t.post(f"/classes/{t.class_id}/prepare/lesson", title="Деление дробей")
        self.assertIn("Деление дробей", t.get(f"/classes/{t.class_id}").text)

    def test_stations_all_stations_open(self):
        t = self.t
        t.post(f"/classes/{t.class_id}/prepare/stations", title="Дроби")
        self.assertEqual(t.page.text.count("Станция «"), 3)              # все три раздела видны сразу, как перед контрольной
        self.assertNotIn('class="fold"', t.page.text)
        self.assertNotIn("с места", t.page.text)                          # место задания видно по разделу

    def test_stations_instruction_is_first_step(self):
        t = self.t
        page = t.get(f"/classes/{t.class_id}").text
        self.assertIn(f"/classes/{t.class_id}/stations/help", page)
        self.assertNotIn("Как проходит урок", page)                       # отдельной кнопки больше нет
        t.post(f"/classes/{t.class_id}/stations/help", minutes=12)
        self.assertTrue(str(t.page.url).endswith(f"/classes/{t.class_id}/prepare/stations"))
        self.assertIn('value="12"', t.get(f"/classes/{t.class_id}/stations/help").text)

    def test_stations_need_seat_task_before_groups(self):
        t = self.t
        t.post(f"/classes/{t.class_id}/prepare/stations", title="Дроби")
        number = t.survey_id()
        t.post(f"/surveys/{number}/to-groups")                            # ничего не взяли
        self.assertIn("Возьмите хотя бы одно задание для станции «С учителем».", t.page.text)
        t.post(f"/surveys/{number}/take-all", step=0)
        t.post(f"/surveys/{number}/to-groups")
        self.assertIn("/groups", str(t.page.url))

    def test_stations_ai_for_one_station(self):
        t = self.t
        t.post(f"/classes/{t.class_id}/prepare/stations", title="Дроби")
        number = t.survey_id()
        survey = in_db(select(Survey).where(Survey.id == number))[0]
        seat = len([x for x in in_db(select(Task).where(Task.topic == "Дроби", Task.place == "seat"))])
        self.assertGreaterEqual(seat, 9)                                   # для группы из 9 учеников
        t.post(f"/surveys/{number}/generate", place="paper")
        places = [x.place for x in in_db(select(Task).where(Task.topic == "Дроби"))]
        self.assertEqual(places.count("seat"), seat)                       # просили только задания станции «Самостоятельно»
        self.assertEqual(places.count("paper"), 10)

    def test_stations_absent_and_not_asked(self):
        t = self.t
        number = t.prepared(kind="stations")
        t.post(f"/surveys/{number}/stations/start")
        survey = in_db(select(Survey).where(Survey.id == number))[0]
        first_group = survey.state["groups"][0]
        absent, moved = first_group[0], first_group[1]
        t.post(f"/surveys/{number}/round/move", student=absent, to="absent")
        t.post(f"/surveys/{number}/round/move", student=moved, to="2")
        self.assertIn("Нет на уроке", t.page.text)
        survey = in_db(select(Survey).where(Survey.id == number))[0]
        self.assertNotIn(absent, [x for g in survey.state["groups"] for x in g])
        self.assertIn(moved, survey.state["groups"][2])
        t.post(f"/surveys/{number}/round/start")
        self.assertNotIn(absent, in_db(select(Survey).where(Survey.id == number))[0].state["queue"])
        self.assertIn("осталось спросить", t.get(f"/surveys/{number}/card").text)
        student = t.card(number)
        self.answer(number, student, mark="ok")
        t.post(f"/surveys/{number}/round/next")
        page = t.get(f"/surveys/{number}/round").text
        self.assertIn("Группы пересаживаются", page)
        self.assertIn("Скажите классу: меняемся столами. Ко мне идёт группа 2.", page)   # что сказать, а не список фамилий
        self.assertNotIn("Не успели спросить", page)
        self.assertEqual(t.post(f"/surveys/{number}/round/move", student=moved, to="0").status_code, 403)   # после начала урока группы не меняются

    def test_round_cannot_end_by_accident(self):
        """Пока время круга не вышло, «Следующий круг» спрашивает. «Закончить урок» спрашивает всегда."""
        t = self.t
        number = t.prepared(kind="stations")
        t.post(f"/surveys/{number}/stations/start")
        t.post(f"/surveys/{number}/round/start")
        early = 'data-confirm="Закончить круг раньше времени?"'
        self.assertIn(early, t.get(f"/surveys/{number}/card").text)
        with mock.patch("app.pages.stations.seconds_left", return_value=-5):          # время круга вышло
            page = t.get(f"/surveys/{number}/card").text
            self.assertNotIn("data-confirm", page.split("</header>")[0])
            self.assertIn("Следующий круг", page)
        for _ in range(2):
            t.post(f"/surveys/{number}/round/next")
            t.post(f"/surveys/{number}/round/start")
        self.assertIn('data-confirm="Закончить урок?"', t.get(f"/surveys/{number}/card").text)
        with mock.patch("app.pages.stations.seconds_left", return_value=-5):
            self.assertIn('data-confirm="Закончить урок?"', t.get(f"/surveys/{number}/card").text)

    def test_time_over_fits_the_header(self):
        """Когда время круга вышло, номер круга уступает место надписи «Время вышло»: она должна читаться целиком."""
        t = self.t
        number = t.prepared(kind="stations")
        t.post(f"/surveys/{number}/stations/start")
        t.post(f"/surveys/{number}/round/start")
        self.assertIn('<span class="round-no">Круг 1 · </span><span data-timer=', t.get(f"/surveys/{number}/card").text)
        self.assertIn("'Время вышло'", Path("app/static/app.js").read_text(encoding="utf-8"))
        self.assertIn(".time-over .round-no { display:none; }", Path("app/static/style.css").read_text(encoding="utf-8"))

    def test_stations_help_is_step_by_step(self):
        """Первый шаг ротации говорит по шагам, что делает учитель: печатает, раздаёт, опрашивает, меняет столы."""
        page = self.t.get(f"/classes/{self.t.class_id}/stations/help").text
        steps = ["<b>Печатаете</b> листы одной кнопкой: задания для двух столов, список групп и ответы.",
                 "<b>Раздаёте</b>: задания на столы «Самостоятельно» и «В группе», список групп на доску.",
                 "<b>Опрашиваете</b> группу за своим столом, как в обычном опросе.",
                 "<b>Меняете столы</b>, когда круг закончился. За три круга опросите весь класс."]
        for step in steps:
            self.assertIn(step, page)
        self.assertEqual(sorted(steps, key=page.index), steps)             # шаги идут по порядку урока
        self.assertIn('<ol class="say">', page)

    def test_ready_stations_lesson_reminds_to_print(self):
        """В день урока листы можно распечатать прямо с карточки урока. У обычного опроса такой ссылки нет."""
        t = self.t
        lesson = t.prepared(title="Опрос про дроби")
        stations = t.prepared(title="Ротация про дроби", kind="stations")
        t.post(f"/surveys/{stations}/to-groups")
        t.post(f"/surveys/{stations}/ready")
        page = t.get(f"/classes/{t.class_id}").text
        self.assertIn(f'href="/surveys/{stations}/stations.pdf">Распечатать всё к уроку</a>', page)
        self.assertNotIn(f"/surveys/{lesson}/stations.pdf", page)
        self.assertEqual(t.get(f"/surveys/{stations}/stations.pdf").status_code, 200)

    def test_guide_opens_from_the_service(self):
        """Методичка открывается из первого шага ротации и читается на телефоне. В ней те же слова, что на экранах."""
        t = self.t
        help_page = t.get(f"/classes/{t.class_id}/stations/help").text
        self.assertIn('href="/static/metodichka.html">Методичка</a>', help_page.split("</header>")[0])   # в шапке: видно сразу
        number = t.prepared(kind="stations")
        t.post(f"/surveys/{number}/stations/start")
        self.assertIn('href="/static/metodichka.html">Методичка</a>', t.get(f"/surveys/{number}/round").text.split("</header>")[0])
        guide = t.get("/static/metodichka.html")
        self.assertEqual(guide.status_code, 200)
        self.assertIn('name="viewport"', guide.text)
        self.assertIn("Урок «Ротация станций»", guide.text)
        for old_words in ("Не успели спросить", "трудное", "«время вышло»"):
            self.assertNotIn(old_words, guide.text)

    def test_class_page_ready_under_own_button(self):
        t = self.t
        t.prepared(title="Опрос про дроби")
        t.prepared(title="Ротация про дроби", kind="stations")
        page = t.get(f"/classes/{t.class_id}").text
        order = [page.index(x) for x in ("Подготовить опрос по уроку", "Опрос про дроби", "Подготовить урок «Ротация станций»",
                                         "Ротация про дроби", "Архив опросов")]
        self.assertEqual(order, sorted(order))

    def test_stations_print_everything(self):
        t = self.t
        number = t.prepared(kind="stations")
        t.get(f"/surveys/{number}/groups")
        text = "\n".join(x.text for x in Document(io.BytesIO(t.get(f"/surveys/{number}/stations.docx").content)).paragraphs)
        for part in ("Станция «Самостоятельно»", "Станция «В группе»", "Группа 1", "Кто где сидит", "Ответы к листам", "Копий: "):
            self.assertIn(part, text)

    def test_big_file_refused(self):
        t = self.t
        big = b"a" * (10 * 1024 * 1024 + 1)
        t.page = t.http.post(f"/classes/{t.class_id}/prepare/lesson", data={"title": "Урок"}, files={"upload": ("big.txt", big)})
        self.assertIn("Файл больше 10 МБ", t.page.text)

    def test_stations_pick_only_current_group(self):
        t = self.t
        number = t.prepared(kind="stations")
        t.post(f"/surveys/{number}/stations/start")
        t.post(f"/surveys/{number}/round/start")
        survey = in_db(select(Survey).where(Survey.id == number))[0]
        current = survey.state["groups"][survey.state["round"] % 3]
        stranger = next(x for g in survey.state["groups"] for x in g if x not in current)
        t.post(f"/surveys/{number}/pick", student=stranger)
        survey = in_db(select(Survey).where(Survey.id == number))[0]
        self.assertNotIn(stranger, survey.state["queue"])

    def test_take_all_is_at_hand(self):
        """Пока ничего не взято, «Взять все» стоит в нижней полосе экрана, а не под длинным списком."""
        t = self.t
        for kind, further in (("lesson", "Готово"), ("stations", "Дальше: группы")):
            t.post(f"/classes/{t.class_id}/prepare/{kind}", title="Деление дробей")
            number = t.survey_id()
            dock = t.page.text.split('class="dock"')[1]
            self.assertIn("Взять все", dock, kind)
            self.assertNotIn(further, dock, kind)
            self.assertEqual(t.page.text.count("Взять все"), 1, kind)            # кнопка одна, не две
            t.post(f"/surveys/{number}/take-all")
            self.assertIn(further, t.page.text.split('class="dock"')[1], kind)
            self.assertNotIn("Взять все", t.page.text, kind)

    def test_control_survey_returns_to_its_tab(self):
        """Из опроса перед контрольной стрелка «назад» ведёт на вкладку «Перед контрольной»: там стоит «Продолжить»."""
        t = self.t
        title = re.findall(r'name="lesson" value="([^"]+)"', t.get(f"/classes/{t.class_id}/control").text)[0]
        t.post(f"/classes/{t.class_id}/control", lesson=title)
        number = t.survey_id()
        t.post(f"/surveys/{number}/take-all")
        t.post(f"/surveys/{number}/ready")
        t.post(f"/surveys/{number}/start")
        back = f'href="/classes/{t.class_id}?tab=control"'
        self.assertIn(back, t.get(f"/surveys/{number}/card").text)
        self.assertIn("Продолжить", t.get(f"/classes/{t.class_id}?tab=control").text)
        t.post(f"/surveys/{number}/finish")                               # никого не спросили: опрос остаётся готовым
        self.assertTrue(str(t.page.url).endswith("?tab=control"), t.page.url)
        self.assertIn("Начать опрос", t.page.text)

    def test_start_says_what_it_is(self):
        """Стартовый экран одной строкой говорит, что это за сервис и что классы внутри учебные."""
        page = self.t.get("/").text
        self.assertIn("для устного опроса", page)
        self.assertIn("учебных класса", page)

    def test_one_word_for_one_thing(self):
        """Уровень задания везде «сложный», а про ученика везде «спрашивали»."""
        pages = "".join(f.read_text(encoding="utf-8") for f in Path("app").rglob("*") if f.suffix in (".html", ".py", ".js"))
        self.assertNotIn("самое трудное.", pages)
        self.assertNotIn("Уже отвечал", pages)

    def test_every_page_and_file_opens(self):
        t, c = self.t, self.t.class_id
        student = in_db(select(SchoolClass).where(SchoolClass.id == c))
        with Session(engine) as db:
            student = db.get(SchoolClass, c).students[0].id
            archived = db.scalars(select(Survey.id).where(Survey.class_id == c, Survey.status == "archive")).first()
        number = t.prepared()
        urls = ["/", "/classes", "/settings", "/classes/new", f"/classes/{c}", f"/classes/{c}?tab=control", f"/classes/{c}/edit", f"/classes/{c}/archive",
                f"/classes/{c}/archive?tab=control", f"/classes/{c}/students", f"/classes/{c}/students/{student}", f"/classes/{c}/stats",
                f"/classes/{c}/control", f"/classes/{c}/stations/help",
                f"/surveys/{archived}/summary", f"/surveys/{archived}/summary.pdf", f"/surveys/{archived}/summary.docx",
                f"/classes/{c}/report.pdf", f"/classes/{c}/report.docx", f"/classes/{c}/sheets.pdf", f"/surveys/{number}/export.pdf",
                f"/surveys/{number}/export.docx", f"/surveys/{number}/stations.pdf", f"/surveys/{number}/task"]
        for url in urls:
            self.assertEqual(t.get(url).status_code, 200, url)


class Statistics(unittest.TestCase):
    def test_counts_students_by_last_answer(self):
        def got(mark):
            return Answer(mark=mark, task=Task(topic="Дроби", text=""))
        easy = Answer(mark="ok", task=Task(topic="Сложение", text=""))
        history = {1: [got("no"), got("ok")], 2: [got("no"), easy], 3: [got("part")], 4: []}
        self.assertEqual(to_repeat(history), [("Дроби", {"ok": 1, "part": 1, "no": 1})])

    def test_one_trial_answer_does_not_push_real_lessons_out(self):
        """Пробный опрос с одним ответом не должен вытеснять уроки, где не справились многие."""
        def got(topic, mark):
            return Answer(mark=mark, task=Task(topic=topic, text=""))
        history = {n: [got("Сокращение", "no" if n < 6 else "ok"), got("Сложение", "no" if n < 4 else "ok"),
                       got("Знаменатель", "part" if n < 3 else "ok")] for n in range(10)}
        history[0].append(got("Пробный", "no"))
        self.assertEqual([title for title, _ in to_repeat(history)], ["Сокращение", "Сложение", "Знаменатель"])


if __name__ == "__main__":
    unittest.main()