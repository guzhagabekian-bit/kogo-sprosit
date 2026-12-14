"""Правила сервиса: кого спросить, какое задание дать, как разделить класс на группы.

Здесь нет ни базы, ни страниц, только обычные функции. Поэтому их легко проверить тестами.
"""
import random
from datetime import date

LEVELS = {1: "лёгкий", 2: "средний", 3: "сложный"}
PLACES = {"seat": "с места", "board": "у доски", "paper": "в тетради", "group": "для группы"}
MARKS = {"ok": "Верно", "part": "Частично", "no": "Нет ответа"}
STATIONS = ("С учителем", "Самостоятельно", "В группе")
ROUNDS = 3


def make_queue(student_ids, last_asked, times_asked):
    """Очередь: первым идёт тот, кого дольше всех не спрашивали.
    Если таких несколько - тот, у кого меньше ответов, а дальше случайно."""
    return sorted(student_ids, key=lambda s: (last_asked.get(s, date.min), times_asked.get(s, 0), random.random()))


def advise_level(history):
    """Какой уровень дать ученику. history - его прошлые ответы [(уровень, отметка), ...], последний в конце."""
    if not history:
        return 2                                   # новичку даём средний
    level, mark = history[-1]
    if mark == "no":
        return max(1, level - 1)                   # не ответил: проще
    if mark == "ok" and len(history) > 1 and history[-2][1] == "ok":
        return min(3, level + 1)                   # два верных подряд: сложнее
    return level


def nearest_level(wanted, available):
    """Если заданий нужного уровня нет, берём ближайший из тех, что есть."""
    return min(available, key=lambda level: (abs(level - wanted), level)) if available else None


def sort_tasks(tasks, used_now, seen_by_student):
    """Сначала новые для ученика задания, потом те, что уже звучали в этом опросе или были у него раньше."""
    return sorted(tasks, key=lambda t: (t.id in seen_by_student, t.id in used_now, t.id))


def power(history):
    """Сила ученика по прошлым ответам: верный ответ на сложное задание весит больше."""
    weight = {"ok": 1, "part": 0.5, "no": 0}
    if not history:
        return 1
    return sum(weight[mark] * level for level, mark in history) / len(history)


def split_groups(ids_strong_first, mode):
    """Делит класс на три группы. similar - близкие по силам, mixed - смешанные."""
    groups = [[], [], []]
    if mode == "mixed":
        snake = [0, 1, 2, 2, 1, 0]                 # раздаём «змейкой», чтобы сильные попали во все группы
        for i, student in enumerate(ids_strong_first):
            groups[snake[i % 6]].append(student)
    else:
        size = len(ids_strong_first)
        for i, student in enumerate(ids_strong_first):
            groups[i * 3 // size].append(student)
    random.shuffle(groups)                         # номер группы ничего не говорит о её силе
    return groups


def group_at(station, round_number):
    """Какая группа (0, 1, 2) сидит на станции в этом круге. Станция 0 - «С учителем»."""
    return (station + round_number) % ROUNDS
