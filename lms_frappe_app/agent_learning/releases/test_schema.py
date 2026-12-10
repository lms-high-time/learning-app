# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Проверка релиза по публичной схеме без базы (learning-services#500)."""

import unittest

from frappe.tests import UnitTestCase

from lms_frappe_app.agent_learning.artifacts import schema as схема_документа
from lms_frappe_app.agent_learning.releases import schema
from lms_frappe_app.tests.release_sample import перевести, пример_релиза, с_видом_документа, с_компетенциями


def _слова(узел, найдено: set) -> set:
	"""Все слова схемы, кроме имён свойств и определений."""
	if isinstance(узел, dict):
		for слово, значение in узел.items():
			найдено.add(слово)
			if слово in ("properties", "$defs"):
				for вложенное in значение.values():
					_слова(вложенное, найдено)
			elif слово != "enum" and слово != "const":
				_слова(значение, найдено)
	elif isinstance(узел, list):
		for вложенное in узел:
			_слова(вложенное, найдено)
	return найдено


class TestСхемаРелиза(unittest.TestCase):
	def test_схема_пользуется_только_поддержанными_словами(self):
		"""`Why:` своя проверка понимает подмножество; новое слово в схеме
		молча не проверялось бы вовсе."""
		неизвестные = _слова(schema.схема(), set()) - schema.ПОДДЕРЖАНО
		self.assertFalse(неизвестные, f"проверка не понимает: {sorted(неизвестные)}")

	def test_формат_схемы_совпадает_с_константой(self):
		self.assertEqual(schema.схема()["properties"]["format"]["const"], schema.ФОРМАТ)

	def test_значение_по_узлу(self):
		ключ = schema.схема()["$defs"]["key"]
		число = {"type": "number"}
		for случай, значение, узел, ошибка in (
			("ключ", "e1-L1", ключ, False),
			# `$` в Python совпадает перед конечным переводом строки — в JSON Schema нет.
			("ключ с переводом строки", "e1-L1\n", ключ, True),
			("целое: логическое", True, {"type": "integer"}, True),
			("целое: 3", 3, {"type": "integer"}, False),
			# `3.0` в JSON Schema — целое: тип по значению, а не по записи.
			("целое: 3.0", 3.0, {"type": "integer"}, False),
			("целое: 3.5", 3.5, {"type": "integer"}, True),
			("список в пределе", [1, 2], {"type": "array", "maxItems": 2}, False),
			("список длиннее предела", [1, 2, 3], {"type": "array", "maxItems": 2}, True),
			# `json.loads` пропускает `NaN` и `Infinity`, в JSON их нет.
			*(
				(f"число{с_границами}: {значение}", значение, узел, True)
				for значение in (float("nan"), float("inf"), float("-inf"))
				for с_границами, узел in (
					("", число),
					(" с границами", {**число, "minimum": 0, "maximum": 100}),
				)
			),
		):
			with self.subTest(случай):
				if ошибка:
					self.assertTrue(schema.ошибки(значение, узел))
				else:
					self.assertEqual(schema.ошибки(значение, узел), [])

	def test_слова_рядом_со_ссылкой_проверяются(self):
		"""В 2020-12 `$ref` — одно из слов узла: соседние проверяются вместе с целью ссылки."""
		узел = {"$ref": "#/$defs/key", "maxLength": 3}
		self.assertEqual(schema.ошибки("abc", узел), [])
		self.assertEqual([о["message"] for о in schema.ошибки("abcd", узел)], ["строка длиннее 3"])
		self.assertEqual(len(schema.ошибки("a b c d", узел)), 2)

	def test_путь_ошибки_указывает_место(self):
		ошибки = schema.ошибки({"format": "lms-release/1"})
		self.assertIn({"path": "$", "message": "нет поля «course»"}, ошибки)


class UnitTestПределыВидаДокумента(UnitTestCase):
	def test_пределы_вида_документа_совпадают_с_движком(self):
		"""Предел группы колонки и пунктов «Коротко» в схеме релиза — те же, что
		у движка документов: иначе релиз, прошедший схему, падал бы посреди
		публикации, или движок принимал бы то, что схема отвергла
		(learning-services#940)."""
		определения = schema.схема()["$defs"]
		колонка = определения["section"]["properties"]["columns"]["items"]["properties"]
		self.assertEqual(колонка["group"]["maxLength"], схема_документа.ДЛИНА_ГРУППЫ)
		self.assertEqual(
			определения["document"]["properties"]["summary"]["maxItems"], схема_документа.ПУНКТОВ_КОРОТКО
		)


def _без_документа(релиз: dict) -> None:
	релиз["document"] = None
	for урок in релиз["lessons"]:
		урок["sections"] = []


class TestСхемаНаПримере(unittest.TestCase):
	def test_проходит_схему(self):
		for случай, правка in {
			"пример как есть": lambda релиз: None,
			"agent и map непрозрачны": lambda релиз: релиз.update(agent={"что": ["угодно", 1, None]}, map={}),
			"документ может отсутствовать": _без_документа,
			# learning-services#738: переводы необязательны, у карточки — только название.
			"переводы карточки и глав": перевести,
			"перевод карточки без описаний": lambda релиз: релиз["course"].update(
				translations={"en": {"title": "Sample"}, "de": {"title": "Beispiel", "summary": ""}}
			),
			# learning-services#825: каталог компетенций и цели уроков необязательны.
			"цели уроков по компетенциям каталога": с_компетенциями,
			# learning-services#940: группы, короткие подписи, цепочка и «Коротко» необязательны.
			"вид документа": с_видом_документа,
		}.items():
			with self.subTest(случай):
				релиз = пример_релиза()
				правка(релиз)
				self.assertEqual(schema.ошибки(релиз), [])

	def test_лишнее_поле_урока(self):
		релиз = пример_релиза()
		релиз["lessons"][0]["body"] = "материал"
		self.assertIn({"path": "$.lessons[0].body", "message": "лишнее поле"}, schema.ошибки(релиз))

	def test_путь_ошибки_по_правке(self):
		for случай, правка, путь in (
			(
				"неверный вид пункта",
				lambda релиз: релиз["lessons"][0]["objectives"][0]["goals"][0].update(kind="icon"),
				"$.lessons[0].objectives[0].goals[0].kind",
			),
			(
				"условие обязательности с лишним полем",
				lambda релиз: релиз["document"]["sections"][0]["columns"][2]["required"].update(also="x"),
				"$.document.sections[0].columns[2].required.also",
			),
		):
			with self.subTest(случай):
				релиз = пример_релиза()
				правка(релиз)
				self.assertEqual([о["path"] for о in schema.ошибки(релиз)], [путь])

	def test_ошибка_по_правке(self):
		for случай, правка, ошибка in (
			(
				# `anyOf` с `null`: не-null значение разбирается по своему варианту — автор
				# видит лишнее поле колонки, а не «не подходит ни под один вариант» у документа.
				"вариант с null отдаёт ошибки самого значения",
				lambda релиз: релиз["document"]["sections"][0]["columns"][0].update(hint="подсказка"),
				{"path": "$.document.sections[0].columns[0].hint", "message": "лишнее поле"},
			),
			(
				"цель урока по компетенции вне шкалы",
				lambda релиз: с_компетенциями(релиз)["lessons"][0]["competencies"][0].update(target=5),
				{"path": "$.lessons[0].competencies[0].target", "message": "больше 4"},
			),
			(
				# Определения компетенций — только в каталоге (learning-services#839).
				"карта компетенций в релизе",
				lambda релиз: с_компетенциями(релиз).update(
					competencies=[{"key": "base-1", "kind": "base", "title": "Т", "description": "О"}]
				),
				{"path": "$.competencies", "message": "лишнее поле"},
			),
			(
				"отрицательный срок домашки",
				lambda релиз: релиз["lessons"][2]["homework"].update(due_days=-1),
				{"path": "$.lessons[2].homework.due_days", "message": "меньше 0"},
			),
			(
				"цепочка с лишним полем",
				lambda релиз: с_видом_документа(релиз)["document"]["sections"][0]["chain"].update(step="x"),
				{"path": "$.document.sections[0].chain.step", "message": "лишнее поле"},
			),
			(
				"ни один вариант по типу",
				lambda релиз: релиз.update(document="тетрадь"),
				{"path": "$.document", "message": "не подходит ни под один вариант"},
			),
		):
			with self.subTest(случай):
				релиз = пример_релиза()
				правка(релиз)
				self.assertEqual(schema.ошибки(релиз), [ошибка])

	def test_переводы_по_правке(self):
		"""Ключ перевода — код языка, кроме `ru`: русский текст — основные поля; у
		перевода только свои поля, название обязательно (learning-services#738)."""
		for случай, правка, ошибка in (
			(
				"язык не кодом",
				lambda р: р["course"]["translations"].update(EN={"title": "Sample"}),
				{"path": "$.course.translations.EN", "message": "не по шаблону ^[a-z]{2}$"},
			),
			(
				"русский перевод карточки",
				lambda р: р["course"]["translations"].update(ru={"title": "Пример"}),
				{"path": "$.course.translations.ru", "message": "запрещённое значение"},
			),
			(
				"русский перевод главы",
				lambda р: р["chapters"][0]["translations"].update(ru={"title": "Глава"}),
				{"path": "$.chapters[0].translations.ru", "message": "запрещённое значение"},
			),
			(
				"лишнее поле перевода карточки",
				lambda р: р["course"]["translations"]["en"].update(promise="By the end"),
				{"path": "$.course.translations.en.promise", "message": "лишнее поле"},
			),
			(
				"перевод карточки без названия",
				lambda р: р["course"]["translations"]["en"].pop("title"),
				{"path": "$.course.translations.en", "message": "нет поля «title»"},
			),
			(
				"язык главы не кодом",
				lambda р: р["chapters"][0]["translations"].update(eng={"title": "Chapter"}),
				{"path": "$.chapters[0].translations.eng", "message": "не по шаблону ^[a-z]{2}$"},
			),
			(
				"лишнее поле перевода главы",
				lambda р: р["chapters"][0]["translations"]["en"].update(description="Text"),
				{"path": "$.chapters[0].translations.en.description", "message": "лишнее поле"},
			),
		):
			with self.subTest(случай):
				релиз = перевести(пример_релиза())
				правка(релиз)
				self.assertEqual(schema.ошибки(релиз), [ошибка])
