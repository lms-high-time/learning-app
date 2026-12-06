# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Индекс релиза по ключам: запись и чтение (learning-services#500)."""

import json

import frappe
from frappe.tests import IntegrationTestCase, UnitTestCase
from frappe.utils import now_datetime

from lms_frappe_app.agent_learning.releases import index, projection

# Модулем, а не именами: класс тестов проекции в этом модуле прогнался бы второй раз.
from lms_frappe_app.agent_learning.releases import test_projection as проекция
from lms_frappe_app.tests.release_sample import (
	НИТИ_ПРОВЕРКИ,
	карта_компетенций,
	пример_релиза,
	с_входной_проверкой,
	с_каталогом_компетенций,
)
from lms_frappe_app.tests.sample_data import создать_куратора


class IntegrationTestИндексРелиза(IntegrationTestCase):
	"""Тесты класса только читают курс и его первый релиз — они общие на класс;
	релизы других версий тест заводит сам."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.addClassCleanup(frappe.set_user, "Administrator")
		cls.куратор = создать_куратора(f"rel-index-{frappe.generate_hash(length=6)}@example.com")
		frappe.set_user(cls.куратор)
		cls.курс = проекция.курс_куратора(cls.куратор)
		cls.итог = projection.спроецировать(cls.курс, пример_релиза(), проекция.ПУСТО, {})
		frappe.set_user("Administrator")
		cls.релиз = cls.вставить(пример_релиза(), cls.итог, 1)

	@classmethod
	def вставить(cls, релиз: dict, итог, версия: int) -> str:
		return (
			frappe.get_doc(
				{
					"doctype": index.РЕЛИЗ,
					"course": cls.курс,
					"course_key": релиз["course"]["key"],
					"version": версия,
					"release_format": релиз["format"],
					"digest": frappe.generate_hash(length=64),
					"published_by": "Administrator",
					"published_at": now_datetime(),
					"snapshot": json.dumps(релиз, ensure_ascii=False),
					**index.строки(релиз, итог.главы, итог.уроки),
				}
			)
			.insert()
			.name
		)

	def test_ключи_по_порядку(self):
		self.assertEqual(
			index.ключи(self.релиз), {"chapters": ["ch-1", "ch-2"], "lessons": ["l-1", "l-2", "l-3"]}
		)
		self.assertEqual(index.ключи(None), {"chapters": [], "lessons": []})

	def test_уроки_глав(self):
		self.assertEqual(index.уроки_глав(self.релиз), {"ch-1": ["l-1", "l-2"], "ch-2": ["l-3"]})

	def test_урок_и_ключ_урока_в_обе_стороны(self):
		урок = index.урок(self.релиз, "l-2")
		self.assertNotIn("agent", урок)
		self.assertEqual(урок["lesson"], self.итог.уроки["l-2"])
		self.assertEqual(урок["chapter_key"], "ch-1")
		self.assertEqual(json.loads(урок["section_keys"]), ["log", "rules"])
		self.assertEqual(index.ключ_урока(self.релиз, self.итог.уроки["l-2"]), "l-2")
		self.assertIsNone(index.урок(self.релиз, "нет-такого"))
		self.assertEqual(json.loads(index.урок(self.релиз, "l-3")["homework"])["due_days"], 3)

	def test_цели_урока_с_пунктами(self):
		цели = index.цели_урока(self.релиз, "l-1")
		self.assertEqual([ц["key"] for ц in цели], ["l-1-D1"])
		self.assertEqual([п["key"] for п in цели[0]["goals"]], ["term:T1", "l-1-D1/V1", "refute:M1"])
		self.assertEqual([п["required"] for п in цели[0]["goals"]], [True, True, False])
		self.assertEqual(цели[0]["goals"][2]["kind"], "misconception")

	def test_ответы_только_явным_флагом(self):
		вопросы = index.вопросы_урока(self.релиз, "l-1")
		self.assertEqual(len(вопросы), 1)
		self.assertNotIn("correct", вопросы[0])
		self.assertNotIn("explanation", вопросы[0])
		self.assertEqual([в["key"] for в in вопросы[0]["options"]], ["V1", "V2"])
		с_ответами = index.вопросы_урока(self.релиз, "l-1", с_ответами=True)
		self.assertEqual(с_ответами[0]["correct"], "V1")
		self.assertEqual(с_ответами[0]["explanation"], "Потому что так велит условие.")

	def test_эталон_вопроса(self):
		self.assertEqual(
			dict(index.эталон(self.релиз, "l-1", "S1/l-1-D1")),
			{
				"options": [{"key": "V1", "text": "Первый"}, {"key": "V2", "text": "Второй"}],
				"correct": "V1",
				"explanation": "Потому что так велит условие.",
			},
		)
		self.assertIsNone(index.эталон(self.релиз, "l-2", "S1/l-1-D1"))
		self.assertIsNone(index.эталон(self.релиз, "l-1", "S9/l-1-D1"))

	def test_разделы_документа(self):
		строки = frappe.get_all(
			index.РАЗДЕЛ,
			filters={"parenttype": index.РЕЛИЗ, "parent": self.релиз},
			fields=["section_key", "rows", "columns"],
			order_by="idx asc",
		)
		self.assertEqual([(с.section_key, с.rows) for с in строки], [("log", "many"), ("rules", "one")])
		self.assertEqual(json.loads(строки[0].columns)[2]["required"], {"if_column": "decision"})

	def test_снимок_хранит_пакет_агента_как_есть(self):
		self.assertEqual(index.снимок(self.релиз)["agent"], пример_релиза()["agent"])
		self.assertEqual(index.снимок(self.релиз), пример_релиза())

	# --- пакет агента ---

	def test_срез_урока_и_рамка(self):
		пакет = пример_релиза()["agent"]
		for ключ in ("l-1", "l-2", "l-3"):
			self.assertEqual(index.пакет_урока(self.релиз, ключ), пакет["lessons"][ключ], ключ)
		self.assertEqual(
			index.рамка(self.релиз),
			{"frame": пакет["frame"], "learn_about_student": пакет["learn_about_student"]},
		)

	def test_урок_без_среза_и_релиз_без_пакета(self):
		релиз = пример_релиза()
		del релиз["agent"]["lessons"]["l-3"]
		del релиз["agent"]["frame"]
		без_среза = self.вставить(релиз, self.итог, 2)
		self.assertEqual(index.пакет_урока(без_среза, "l-3"), {})
		self.assertEqual(
			index.рамка(без_среза), {"learn_about_student": релиз["agent"]["learn_about_student"]}
		)
		self.assertEqual(index.пакет_урока(без_среза, "нет-такого"), {})

		релиз = пример_релиза()
		del релиз["agent"]
		без_пакета = self.вставить(релиз, self.итог, 3)
		self.assertEqual(index.пакет_урока(без_пакета, "l-1"), {})
		self.assertEqual(index.рамка(без_пакета), {})

	def test_нити_входной_проверки(self):
		"""Нити ложатся в запись релиза в порядке автора и в рамку курса не попадают; у релиза
		без них — `[]`."""
		с_нитями = self.вставить(с_входной_проверкой(пример_релиза()), self.итог, 5)
		self.assertEqual(index.нити(с_нитями), НИТИ_ПРОВЕРКИ)
		self.assertNotIn("entry_check", index.рамка(с_нитями))
		self.assertEqual(index.нити(self.релиз), [])
		self.assertEqual(index.рамка_и_нити(с_нитями), (index.рамка(с_нитями), НИТИ_ПРОВЕРКИ))
		self.assertEqual(index.рамка_и_нити(self.релиз), (index.рамка(self.релиз), []))
		self.assertEqual(index.нити_и_версия(с_нитями), (НИТИ_ПРОВЕРКИ, 5))

	# --- карта компетенций (learning-services#807) ---

	def test_карта_компетенций_и_цели_уроков(self):
		"""Карта — компетенции каталога по целям уроков: цели по порядку уроков, затем составляющие;
		форму из каталога проверяет `catalog.test_course_release`."""
		релиз = с_каталогом_компетенций(пример_релиза())
		с_картой = self.вставить(релиз, self.итог, 4)
		self.assertEqual(
			[к["key"] for к in index.карта_компетенций(с_картой)], [к["key"] for к in карта_компетенций()]
		)
		self.assertEqual(index.компетенции_урока(с_картой, "l-3"), релиз["lessons"][2]["competencies"])
		self.assertEqual(index.компетенции_урока(с_картой, "l-2"), [])
		self.assertEqual(index.компетенции_урока(с_картой, "нет-такого"), [])
		# Релиз без карты — пустые списки, а не ошибка.
		self.assertEqual(index.карта_компетенций(self.релиз), [])
		self.assertEqual(index.компетенции_урока(self.релиз, "l-1"), [])


class TestКлючиРамки(UnitTestCase):
	def test_ключи_по_порядку_пакета_и_не_та_форма(self):
		for рамка_курса, ключи in (
			(пример_релиза()["agent"], ["where_applies", "c-team"]),
			({}, []),
			({"learn_about_student": "не список"}, []),
			(
				{
					"learn_about_student": [
						{"key": "a"},
						"мусор",
						{"text": "без ключа"},
						{"key": 7},
						{"key": "b"},
					]
				},
				["a", "b"],
			),
		):
			with self.subTest(рамка=рамка_курса):
				self.assertEqual(index.ключи_рамки(рамка_курса), ключи)


class TestНитиПакета(UnitTestCase):
	def test_нити_и_не_та_форма(self):
		for случай, пакет, нити in (
			("нити есть", {"entry_check": {"strands": НИТИ_ПРОВЕРКИ}}, НИТИ_ПРОВЕРКИ),
			("пакета нет", None, []),
			("пакет не объект", "пакет строкой", []),
			("проверки нет", {}, []),
			("проверка не объект", {"entry_check": ["не", "объект"]}, []),
			("нити не список", {"entry_check": {"strands": {"EC1": {}}}}, []),
			(
				"нить не объект отбрасывается",
				{"entry_check": {"strands": ["EC1", *НИТИ_ПРОВЕРКИ]}},
				НИТИ_ПРОВЕРКИ,
			),
		):
			with self.subTest(случай):
				self.assertEqual(index.нити_пакета({"agent": пакет}), нити)
