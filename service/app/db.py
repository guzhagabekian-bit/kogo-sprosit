"""База данных: какие таблицы есть и что в них лежит."""
import datetime as dt
import secrets

from sqlalchemy import JSON, ForeignKey, Text, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship

from .config import DATABASE_URL

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {})


@event.listens_for(engine, "connect")
def _check_links(connection, _):
    """SQLite по умолчанию не проверяет связи между таблицами. Включаем проверку.
    И пишем через журнал (WAL): иначе на диске хостинга каждая кнопка ждёт запись от 0,1 до 19 секунд."""
    if DATABASE_URL.startswith("sqlite"):
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")


class Base(DeclarativeBase):
    pass


class Teacher(Base):
    __tablename__ = "teachers"
    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: secrets.token_urlsafe(16))   # случайный, угадать нельзя
    per_level: Mapped[int] = mapped_column(default=2)       # сколько заданий каждого уровня просить у ИИ
    max_tries: Mapped[int] = mapped_column(default=3)       # сколько учеников могут попробовать одно задание
    round_minutes: Mapped[int] = mapped_column(default=10)  # длина круга в «Ротации станций»


class SchoolClass(Base):
    __tablename__ = "classes"
    id: Mapped[int] = mapped_column(primary_key=True)
    teacher_id: Mapped[str] = mapped_column(ForeignKey("teachers.id"))
    name: Mapped[str]
    subject: Mapped[str]
    students: Mapped[list["Student"]] = relationship(order_by="Student.last, Student.first", cascade="all, delete-orphan")
    surveys: Mapped[list["Survey"]] = relationship(order_by="Survey.id", cascade="all, delete-orphan", back_populates="school_class")


class Student(Base):
    __tablename__ = "students"
    id: Mapped[int] = mapped_column(primary_key=True)
    class_id: Mapped[int] = mapped_column(ForeignKey("classes.id"))
    last: Mapped[str]
    first: Mapped[str] = mapped_column(default="")
    middle: Mapped[str] = mapped_column(default="")

    @property
    def full(self):                                         # Павлов Григорий Андреевич
        return " ".join(x for x in (self.last, self.first, self.middle) if x)

    @property
    def short(self):                                        # Павлов Г. А.
        return " ".join([self.last] + [x[0] + "." for x in (self.first, self.middle) if x])


class Survey(Base):
    """Опрос. kind: lesson - по уроку, control - перед контрольной, stations - «Ротация станций».
    status: draft - готовится, going - идёт, check - смотрим итог, archive - в архиве."""
    __tablename__ = "surveys"
    id: Mapped[int] = mapped_column(primary_key=True)
    class_id: Mapped[int] = mapped_column(ForeignKey("classes.id"))
    kind: Mapped[str]
    title: Mapped[str]
    status: Mapped[str] = mapped_column(default="draft")
    date: Mapped[dt.date | None] = mapped_column(default=None)
    material: Mapped[str] = mapped_column(Text, default="")  # текст из файла учителя
    image: Mapped[str] = mapped_column(default="")           # имя файла с фото
    token: Mapped[str] = mapped_column(default=lambda: secrets.token_urlsafe(16))   # случайное имя для файла с фото страницы
    state: Mapped[dict] = mapped_column(JSON, default=dict)  # очередь учеников, группы, номер круга
    school_class: Mapped[SchoolClass] = relationship(back_populates="surveys")
    links: Mapped[list["SurveyTask"]] = relationship(order_by="SurveyTask.id", cascade="all, delete-orphan")
    answers: Mapped[list["Answer"]] = relationship(order_by="Answer.id", cascade="all, delete-orphan", back_populates="survey")
    grades: Mapped[list["Grade"]] = relationship(cascade="all, delete-orphan")
    at_board: Mapped[list["AtBoard"]] = relationship(order_by="AtBoard.id", cascade="all, delete-orphan")

    @property
    def tasks(self):                                        # только те задания, которые учитель взял
        return [link.task for link in self.links if link.taken]

    def remember(self, **values):
        """Меняет запись state. Словарь создаём заново, иначе база не заметит изменения."""
        self.state = {**(self.state or {}), **values}


class Task(Base):
    """Задание. place: seat - с места, board - у доски, paper - в тетради, group - для группы."""
    __tablename__ = "tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    class_id: Mapped[int] = mapped_column(ForeignKey("classes.id"))
    topic: Mapped[str]                                      # по какому уроку
    text: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text, default="")
    typical_error: Mapped[str] = mapped_column(Text, default="")   # больше не используется: поле осталось, чтобы не менять базу
    level: Mapped[int] = mapped_column(default=2)
    place: Mapped[str] = mapped_column(default="seat")
    versions: Mapped[list["TaskVersion"]] = relationship(order_by="TaskVersion.id.desc()", cascade="all, delete-orphan")


class TaskVersion(Base):
    """Прежний вид задания: сохраняется при каждой правке."""
    __tablename__ = "task_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"))
    text: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    level: Mapped[int]
    place: Mapped[str]
    saved_at: Mapped[dt.datetime] = mapped_column(default=dt.datetime.now)


class SurveyTask(Base):
    """Какие задания входят в опрос. taken=False: ИИ предложил, учитель ещё не взял."""
    __tablename__ = "survey_tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    survey_id: Mapped[int] = mapped_column(ForeignKey("surveys.id"))
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"))
    taken: Mapped[bool] = mapped_column(default=False)
    task: Mapped[Task] = relationship()


class Answer(Base):
    """Ответ ученика. mark: ok - верно, part - частично, no - нет ответа."""
    __tablename__ = "answers"
    id: Mapped[int] = mapped_column(primary_key=True)
    survey_id: Mapped[int] = mapped_column(ForeignKey("surveys.id"))
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"))
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id"))
    mark: Mapped[str]
    at_board: Mapped[bool] = mapped_column(default=False)
    survey: Mapped[Survey] = relationship(back_populates="answers")
    student: Mapped[Student] = relationship()
    task: Mapped[Task | None] = relationship()


class Grade(Base):
    """Школьная оценка за опрос: одна на ученика. Ставит её только учитель."""
    __tablename__ = "grades"
    id: Mapped[int] = mapped_column(primary_key=True)
    survey_id: Mapped[int] = mapped_column(ForeignKey("surveys.id"))
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"))
    value: Mapped[int]


class AtBoard(Base):
    """Кто сейчас стоит у доски и с каким заданием."""
    __tablename__ = "at_board"
    id: Mapped[int] = mapped_column(primary_key=True)
    survey_id: Mapped[int] = mapped_column(ForeignKey("surveys.id"))
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"))
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id"))
    student: Mapped[Student] = relationship()
    task: Mapped[Task | None] = relationship()


class AiCall(Base):
    """Счётчик запросов к ИИ: одна строка на один запрос."""
    __tablename__ = "ai_calls"
    id: Mapped[int] = mapped_column(primary_key=True)
    teacher_id: Mapped[str] = mapped_column(ForeignKey("teachers.id"))
    day: Mapped[dt.date] = mapped_column(default=dt.date.today)


def create_tables():
    Base.metadata.create_all(engine)


def get_db():
    with Session(engine) as db:
        yield db
