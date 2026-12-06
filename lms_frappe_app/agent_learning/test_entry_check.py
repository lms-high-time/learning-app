# Copyright (c) 2026, NikoMusaev and Contributors
# See license.txt

"""Правила входной проверки без базы (learning-services#871)."""

import json

from frappe.tests import UnitTestCase

from lms_frappe_app.agent_learning import entry_check

НИТИ = [
	{
		"key": "EC2",
		"text": "Нить EC2.",
		"strong": "Сильно.",
		"weak": {"text": "Слабо.", "misconceptions": [{"key": "M1", "text": "Заблуждение M1."}]},
		"lessons": ["l-1", "l-3"],
	},
	{
		"key": "EC1",
		"text": "Нить EC1.",
		"strong": "Сильно.",
		"weak": {"text": "Слабо.", "misconceptions": []},
		"lessons": ["l-2"],
	},
	{
		"key": "EC3",
		"text": "Нить EC3.",
		"strong": "",
		"weak": {"text": "", "misconceptions": []},
		"lessons": [],
	},
]
ВСЕ = ["EC2", "EC1", "EC3"]


def ответ(ключ: str, **поля) -> dict:
	return {"strand": ключ, "level": "solid", "source": "asked", **поля}


def строка(ключ: str, текст: str, уровень: str, источник: str, **поля) -> dict:
	return {
		"strand": ключ,
		"text": текст,
		"level": уровень,
		"source": источник,
		"prior_ref": "",
		"note": "",
		"misconceptions": [],
		**поля,
	}


class TestСостояние(UnitTestCase):
	def test_состояние(self):
		случаи = {
			"итог записан": (НИТИ, True, True, "recorded"),
			"итог записан, а нитей уже нет": ([], True, False, "recorded"),
			"нитей нет": ([], False, False, "none"),
			"курс начат до нитей": (НИТИ, False, True, "none"),
			"начало курса, итога нет": (НИТИ, False, False, "pending"),
		}
		for имя, (нити, записан, начат, ждём) in случаи.items():
			with self.subTest(имя):
				self.assertEqual(entry_check.состояние(нити, записан, начат), ждём)


class TestВыданные(UnitTestCase):
	def test_выданные(self):
		self.assertEqual(entry_check.выданные(НИТИ, False, 2), НИТИ)
		self.assertEqual([н["key"] for н in entry_check.выданные(НИТИ, True, 2)], ["EC2", "EC1"])
		self.assertEqual(entry_check.выданные(НИТИ, True, 5), НИТИ)


class TestРазобрать(UnitTestCase):
	def test_итог_по_всем_нитям_в_порядке_релиза(self):
		строки = entry_check.разобрать(
			НИТИ,
			ВСЕ,
			"done",
			[
				ответ("EC3", level="weak", note=" Путает "),
				ответ("EC2", level="partial", source="prior", prior_ref=" course-x ", misconceptions=["M1"]),
				ответ("EC1"),
			],
		)
		self.assertEqual(
			строки,
			[
				строка("EC2", "Нить EC2.", "partial", "prior", prior_ref="course-x", misconceptions=["M1"]),
				строка("EC1", "Нить EC1.", "solid", "asked"),
				строка("EC3", "Нить EC3.", "weak", "asked", note="Путает"),
			],
		)

	def test_невыданные_и_пропущенные_при_отказе(self):
		"""Веб-чат выдал две нити, ученик ответил по одной и отказался от остального: третью
		сервер дописывает `not_offered`, пропущенную выданную — `unchecked` от вопроса."""
		self.assertEqual(
			entry_check.разобрать(НИТИ, ["EC2", "EC1"], "declined", json.dumps([ответ("EC1")])),
			[
				строка("EC2", "Нить EC2.", "unchecked", "asked"),
				строка("EC1", "Нить EC1.", "solid", "asked"),
				строка("EC3", "Нить EC3.", "unchecked", "not_offered"),
			],
		)
		self.assertEqual(
			[с["level"] for с in entry_check.разобрать(НИТИ, ВСЕ, "declined", None)], ["unchecked"] * 3
		)

	def test_неверный_итог(self):
		полный = [ответ("EC2"), ответ("EC1"), ответ("EC3")]

		def с(ключ: str, **поля) -> list:
			return [ответ(к, **поля) if к == ключ else ответ(к) for к in ВСЕ]

		случаи = {
			"статус вне набора": ("skipped", ВСЕ, полный, "status"),
			"итог не список": ("done", ВСЕ, {"EC2": {}}, "strands"),
			"итог — не JSON": ("done", ВСЕ, "[{", "strands"),
			"строка не объект": ("done", ВСЕ, [*полный, "EC4"], "strands"),
			"неизвестная нить": ("done", ВСЕ, [*полный, ответ("EC4")], "strands"),
			"ключ нити не строка": ("done", ВСЕ, [*полный, ответ(["EC2"])], "strands"),
			"нить дважды": ("done", ВСЕ, [*полный, ответ("EC1")], "strands"),
			"невыданная нить": ("declined", ["EC2", "EC1"], полный, "strands"),
			"выданная пропущена при done": ("done", ВСЕ, полный[:2], "strands"),
			"уровень вне набора": ("done", ВСЕ, с("EC1", level="good"), "strands.EC1.level"),
			"источник вне набора": ("done", ВСЕ, с("EC1", source="not_offered"), "strands.EC1.source"),
			"prior без ссылки": (
				"done",
				ВСЕ,
				с("EC1", source="prior", prior_ref=" "),
				"strands.EC1.prior_ref",
			),
			"ссылка не строка": ("done", ВСЕ, с("EC1", prior_ref=5), "strands.EC1.prior_ref"),
			"заметка не строка": ("done", ВСЕ, с("EC1", note=["x"]), "strands.EC1.note"),
			"заблуждение не той нити": (
				"done",
				ВСЕ,
				с("EC1", misconceptions=["M1"]),
				"strands.EC1.misconceptions",
			),
			"заблуждение не строка": (
				"done",
				ВСЕ,
				с("EC2", misconceptions=[{"key": "M1"}]),
				"strands.EC2.misconceptions",
			),
			"заблуждения не список": (
				"done",
				ВСЕ,
				с("EC2", misconceptions="M1"),
				"strands.EC2.misconceptions",
			),
		}
		for имя, (статус, выдано, итог, поле) in случаи.items():
			with self.subTest(имя):
				with self.assertRaises(ValueError) as отказ:
					entry_check.разобрать(НИТИ, выдано, статус, итог)
				self.assertEqual(str(отказ.exception), поле)


class TestТекст(UnitTestCase):
	def test_текст(self):
		self.assertEqual(entry_check.текст(" Итог ", "summary"), "Итог")
		self.assertEqual(entry_check.текст(None, "summary"), "")
		for значение in (5, ["Итог"], {"text": "Итог"}):
			with self.subTest(значение=значение):
				with self.assertRaises(ValueError) as отказ:
					entry_check.текст(значение, "summary")
				self.assertEqual(str(отказ.exception), "summary")


class TestДлинное(UnitTestCase):
	def test_длинное(self):
		предел = entry_check.ПРЕДЕЛ_ТЕКСТА
		ссылка = entry_check.ПРЕДЕЛ_ССЫЛКИ
		строки = [строка("EC1", "", "solid", "asked")]
		случаи = {
			"всё в пределах": ("x" * предел, "", строки, None),
			"summary": ("x" * (предел + 1), "", строки, ("summary", предел)),
			"learner_correction": ("", "x" * (предел + 1), строки, ("learner_correction", предел)),
			"заметка": ("", "", [{**строки[0], "note": "x" * (предел + 1)}], ("strands.EC1.note", предел)),
			"ссылка": (
				"",
				"",
				[{**строки[0], "prior_ref": "x" * (ссылка + 1)}],
				("strands.EC1.prior_ref", ссылка),
			),
		}
		for имя, (итог, поправка, строки_, ждём) in случаи.items():
			with self.subTest(имя):
				self.assertEqual(entry_check.длинное(итог, поправка, строки_), ждём)


class TestБлоки(UnitTestCase):
	def test_блок_ожидания(self):
		self.assertEqual(
			entry_check.блок_ожидания(НИТИ[:1], [{"course": "c"}]),
			{"status": "pending", "strands": НИТИ[:1], "prior": [{"course": "c"}]},
		)

	def test_блок_итога_отмечает_нити_этого_урока(self):
		запись = {
			"status": "done",
			"recorded_at": "2026-12-06T10:00:00",
			"release_version": 2,
			"summary": "Итог",
			"learner_correction": "",
		}
		строки = [
			строка("EC2", "Нить EC2.", "solid", "asked"),
			строка("EC1", "Нить EC1.", "weak", "asked"),
			# Нити уже нет в действующем релизе — урок она не указывает.
			строка("EC9", "Старая нить.", "weak", "asked"),
		]
		блок = entry_check.блок_итога(запись, строки, НИТИ, "l-3")
		self.assertEqual({к: в for к, в in блок.items() if к != "strands"}, запись)
		self.assertEqual(
			[(с["strand"], с["this_lesson"]) for с in блок["strands"]],
			[("EC2", True), ("EC1", False), ("EC9", False)],
		)
		self.assertEqual(блок["strands"][1], {**строки[1], "this_lesson": False})


class TestСводка(UnitTestCase):
	def test_сводка(self):
		def с(итог: str, ключ: str, уровень: str, *заблуждения) -> dict:
			return {"strand": ключ, "level": уровень, "misconceptions": list(заблуждения)}

		итоги = [
			{"name": "a", "status": "done"},
			{"name": "b", "status": "declined"},
			{"name": "c", "status": "done"},
		]
		строки = [
			с("a", "EC2", "weak", "M1"),
			с("a", "EC1", "solid"),
			с("b", "EC2", "unchecked"),
			# Заблуждения нет в действующем релизе или ключ не строка — не считается.
			с("c", "EC2", "partial", "M1", "M9", ["M1"]),
			# Нити нет в действующем релизе — итог в `records`, а в разбивке её нет.
			с("c", "EC9", "weak"),
		]
		сводка = entry_check.сводка(итоги, строки, НИТИ)

		self.assertEqual((сводка["records"], сводка["declined"]), (3, 1))
		self.assertEqual(
			сводка["strands"],
			[
				{
					"key": "EC2",
					"text": "Нить EC2.",
					"solid": 0,
					"partial": 1,
					"weak": 1,
					"unchecked": 1,
					"misconceptions": [{"key": "M1", "count": 2}],
				},
				{
					"key": "EC1",
					"text": "Нить EC1.",
					"solid": 1,
					"partial": 0,
					"weak": 0,
					"unchecked": 0,
					"misconceptions": [],
				},
				{
					"key": "EC3",
					"text": "Нить EC3.",
					"solid": 0,
					"partial": 0,
					"weak": 0,
					"unchecked": 0,
					"misconceptions": [],
				},
			],
		)

	def test_пустая_сводка(self):
		self.assertEqual(entry_check.сводка([], [], []), {"records": 0, "declined": 0, "strands": []})
