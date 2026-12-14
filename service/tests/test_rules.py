"""Проверка правил: кого спросить, какой уровень дать, как делить на группы."""
import unittest
from datetime import date

from app import ai, files, rules


class Rules(unittest.TestCase):
    def test_first_is_who_was_not_asked_longest(self):
        last = {1: date(2026, 12, 10), 2: date(2026, 12, 1)}
        self.assertEqual(rules.make_queue([1, 2, 3], last, {}), [3, 2, 1])      # 3 ещё ни разу не спрашивали

    def test_less_answers_goes_first_on_the_same_day(self):
        day = date(2026, 12, 1)
        self.assertEqual(rules.make_queue([1, 2], {1: day, 2: day}, {1: 5, 2: 2}), [2, 1])

    def test_level_advice(self):
        self.assertEqual(rules.advise_level([]), 2)
        self.assertEqual(rules.advise_level([(2, "no")]), 1)
        self.assertEqual(rules.advise_level([(1, "no")]), 1)
        self.assertEqual(rules.advise_level([(2, "ok")]), 2)
        self.assertEqual(rules.advise_level([(2, "ok"), (2, "ok")]), 3)
        self.assertEqual(rules.advise_level([(3, "part")]), 3)

    def test_groups_hold_everyone_once(self):
        for mode in ("similar", "mixed"):
            groups = rules.split_groups(list(range(26)), mode)
            self.assertEqual(sorted(sum(groups, [])), list(range(26)))
            self.assertLessEqual(max(map(len, groups)) - min(map(len, groups)), 1)

    def test_every_group_visits_every_station(self):
        for group in range(3):
            stations = {s for r in range(3) for s in range(3) if rules.group_at(s, r) == group}
            self.assertEqual(stations, {0, 1, 2})


class AiAnswer(unittest.TestCase):
    def test_json_with_words_around(self):
        self.assertEqual(ai.parse_json('Вот задания: {"tasks": []} Готово'), {"tasks": []})

    def test_bad_answer_is_an_error(self):
        with self.assertRaises(ai.AiError):
            ai.parse_json("не знаю")
        with self.assertRaises(ai.AiError):
            ai.check_tasks([{"text": ""}], ["Дроби"])

    def test_wrong_fields_are_repaired(self):
        task = ai.check_tasks([{"text": "Сколько?", "level": 9, "place": "луна", "topic": "чужая"}], ["Дроби"])[0]
        self.assertEqual((task["level"], task["place"], task["topic"]), (2, "seat", "Дроби"))


class Files(unittest.TestCase):
    def test_unknown_and_broken_files(self):
        for name, data in (("a.exe", b"1"), ("a.pdf", b"not a pdf"), ("a.docx", b"1"), ("a.txt", b"  ")):
            with self.assertRaises(files.FileError):
                files.read_text(name, data)

    def test_old_windows_text(self):
        self.assertEqual(files.read_text("a.txt", "Дроби".encode("cp1251")), "Дроби")
