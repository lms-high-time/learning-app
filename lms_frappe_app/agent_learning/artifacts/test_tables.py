# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Разделы документа без базы: схема, запись, заполненность, выгрузка
(learning-services#515).

Схема — журнал договорённостей в миниатюре: раздел `many` с условной
колонкой («кто отвечает» — когда есть решение) и раздел `one` с полями.
"""

import io
import json
import re
from datetime import datetime

import frappe
from frappe.tests import UnitTestCase

from lms_frappe_app.agent_learning.artifacts import codes, data, edits, export, fill, news, schema
from lms_frappe_app.agent_learning.errors import Отказ

ЖУРНАЛ = schema.проверить_раздел(
	{
		"key": "agreements",
		"title": "Договорённости",
		"rows": "many",
		"columns": [
			{"key": "topic", "title": "Тема", "required": True},
			{"key": "decision", "title": "Решение", "required": False},
			{"key": "owner", "title": "Кто отвечает", "required": {"if_column": "decision"}},
		],
	}
)
ПРАВИЛА = schema.проверить_раздел(
	{
		"key": "how_we_decide",
		"title": "Как мы решаем",
		"rows": "one",
		"columns": [
			{"key": "method", "title": "Способ", "required": True},
			{"key": "exception", "title": "Исключение", "required": False},
			{"key": "who_breaks", "title": "Кто снимает", "required": {"if_column": "exception"}},
		],
	}
)


def отказ(тест, код: str, действие, **подробности) -> None:
	with тест.assertRaises(Отказ) as пойман:
		действие()
	тест.assertEqual(пойман.exception.код, код, пойман.exception.сообщение)
	for ключ, значение in подробности.items():
		тест.assertEqual(пойман.exception.подробности.get(ключ), значение, ключ)


class TestСхема(UnitTestCase):
	def test_раздел_в_каноническом_виде(self):
		self.assertEqual(
			ЖУРНАЛ,
			{
				"key": "agreements",
				"title": "Договорённости",
				"description": None,
				"lesson": None,
				"rows": "many",
				"columns": [
					{"key": "topic", "title": "Тема", "required": True},
					{"key": "decision", "title": "Решение", "required": False},
					{"key": "owner", "title": "Кто отвечает", "required": {"if_column": "decision"}},
				],
			},
		)
		self.assertEqual(
			schema.проверить_раздел({"key": " Notes ", "rows": "one", "columns": [{"key": "text"}]}),
			{
				"key": "notes",
				"title": "notes",
				"description": None,
				"lesson": None,
				"rows": "one",
				"columns": [{"key": "text", "title": "text", "required": False}],
			},
		)

	def test_вид_раздела_только_заданный(self):
		"""Группа, короткая подпись и цепочка — в разделе, только когда заданы
		(learning-services#940); из строки базы раздел читает их так же."""
		раздел = schema.проверить_раздел(
			{
				"key": "handoffs",
				"rows": "many",
				"chain": {"who": "role"},
				"columns": [
					{"key": "role", "title": "Роль", "group": "  Кто передаёт  ", "short": " Роль "},
					{"key": "step", "title": "Шаг", "group": "г" * 60},
					{"key": "note", "title": "Заметка", "group": None, "short": None},
				],
			}
		)
		self.assertEqual(раздел["chain"], {"who": "role"})
		self.assertEqual(
			раздел["columns"],
			[
				{"key": "role", "title": "Роль", "required": False, "group": "Кто передаёт", "short": "Роль"},
				{"key": "step", "title": "Шаг", "required": False, "group": "г" * 60},
				{"key": "note", "title": "Заметка", "required": False},
			],
		)
		строка = {
			"block_key": "handoffs",
			"title": "Передачи",
			"rows": "many",
			"columns": json.dumps(раздел["columns"]),
			"chain": json.dumps(раздел["chain"]),
		}
		self.assertEqual(
			(schema.раздел(строка)["chain"], schema.раздел(строка)["columns"]),
			(раздел["chain"], раздел["columns"]),
		)
		self.assertNotIn("chain", schema.раздел({**строка, "chain": None}))

	def test_раздел_для_себя(self):
		"""`private` — в разделе, только когда стоит; из строки базы — так же
		(learning-services#969)."""
		for значение, есть in ((True, True), (False, False), (None, False)):
			with self.subTest(значение):
				раздел = schema.проверить_раздел({"key": "notes", "rows": "one", "private": значение})
				self.assertEqual(раздел.get("private"), True if есть else None)
				self.assertEqual("private" in schema.раздел({"block_key": "notes", "private": int(есть)}), есть)

	def test_коротко(self):
		"""«Коротко» документа: до пяти пунктов `{label, section, column}`, ссылки —
		на раздел документа и его колонку (learning-services#940)."""
		разделы = [ЖУРНАЛ, ПРАВИЛА]

		def пункт(**правка) -> dict:
			return {"label": "Тема", "section": "agreements", "column": "topic", **правка}

		self.assertEqual(
			schema.проверить_коротко(
				[пункт(label="  Тема  "), пункт(label="Способ", section="how_we_decide", column="method")],
				разделы,
			),
			[пункт(), {"label": "Способ", "section": "how_we_decide", "column": "method"}],
		)
		for пусто in (None, []):
			with self.subTest(f"нет пунктов: {пусто!r}"):
				self.assertIsNone(schema.проверить_коротко(пусто, разделы))
		for имя, пункты in {
			"не список": пункт(),
			"больше пяти": [пункт()] * 6,
			"пункт не объект": ["Тема"],
			"нет раздела": [пункт(section="nope")],
			"колонка не из раздела": [пункт(column="method")],
			"лишний ключ": [{**пункт(), "hint": "x"}],
			"нет подписи": [{"section": "agreements", "column": "topic"}],
			"подпись из пробелов": [пункт(label=" ")],
		}.items():
			with self.subTest(имя):
				отказ(
					self,
					codes.НЕВЕРНАЯ_СХЕМА,
					lambda пункты=пункты: schema.проверить_коротко(пункты, разделы),
				)

	def test_неверный_раздел_отказ(self):
		def раздел(**правка):
			return {"key": "log", "rows": "many", "columns": [{"key": "topic"}], **правка}

		for имя, описание in {
			"ключ не латиницей": раздел(key="Лог"),
			"вид строк не из двух": раздел(rows="table"),
			"колонки не список": раздел(columns={"topic": {}}),
			"колонка id": раздел(columns=[{"key": "id"}]),
			"ключ колонки с заглавной": раздел(columns=[{"key": "Topic"}]),
			"колонка дважды": раздел(columns=[{"key": "topic"}, {"key": "topic"}]),
			"условие на чужую колонку": раздел(columns=[{"key": "a", "required": {"if_column": "b"}}]),
			"условие на себя": раздел(columns=[{"key": "a", "required": {"if_column": "a"}}]),
			"required строкой": раздел(columns=[{"key": "a"}, {"key": "b", "required": "a"}]),
			"лишний ключ условия": раздел(
				columns=[{"key": "a"}, {"key": "b", "required": {"if_column": "a", "x": 1}}]
			),
			"группа не строкой": раздел(columns=[{"key": "a", "group": 1}]),
			"группа из пробелов": раздел(columns=[{"key": "a", "group": "  "}]),
			"группа длиннее 60": раздел(columns=[{"key": "a", "group": "г" * 61}]),
			"короткая подпись не строкой": раздел(columns=[{"key": "a", "short": ["Тема"]}]),
			"короткая подпись пустая": раздел(columns=[{"key": "a", "short": ""}]),
			"цепочка у раздела one": раздел(rows="one", chain={"who": "topic"}),
			"цепочка на чужую колонку": раздел(chain={"who": "role"}),
			"цепочка с лишним ключом": раздел(chain={"who": "topic", "step": "topic"}),
			"цепочка не объектом": раздел(chain="topic"),
			"отметка «для себя» строкой": раздел(private="yes"),
		}.items():
			with self.subTest(имя):
				отказ(self, codes.НЕВЕРНАЯ_СХЕМА, lambda описание=описание: schema.проверить_раздел(описание))

	def test_документ_целиком(self):
		def раздел(ключ: str, rows: str, *колонки: str) -> dict:
			return schema.проверить_раздел(
				{"key": ключ, "rows": rows, "columns": [{"key": к} for к in колонки]}
			)

		schema.проверить_документ(
			[раздел("a", "many", "topic"), раздел("b", "many", "topic"), раздел("c", "one", "x")]
		)
		for имя, разделы in {
			"раздел дважды": [раздел("a", "one", "x"), раздел("a", "many", "y")],
			"поле совпало с полем": [раздел("a", "one", "x"), раздел("b", "one", "x")],
			"поле совпало с колонкой": [раздел("a", "many", "x"), раздел("b", "one", "x")],
		}.items():
			with self.subTest(имя):
				отказ(self, codes.НЕВЕРНАЯ_СХЕМА, lambda разделы=разделы: schema.проверить_документ(разделы))


class TestЗапись(UnitTestCase):
	def test_строки_заводятся_правятся_и_удаляются(self):
		д = data.записать(
			ЖУРНАЛ, None, rows=[{"topic": "  Ретро раз в две недели  "}, {"topic": "Созвоны", "decision": 12}]
		)
		self.assertEqual(
			д["tables"]["agreements"],
			[
				{"id": "A1", "topic": "Ретро раз в две недели"},
				{"id": "A2", "topic": "Созвоны", "decision": "12"},
			],
		)
		д = data.записать(ЖУРНАЛ, д, rows=[{"id": "a2", "decision": "", "owner": "Маша"}])
		self.assertEqual(д["tables"]["agreements"][1], {"id": "A2", "topic": "Созвоны", "owner": "Маша"})
		д = data.записать(ЖУРНАЛ, д, delete_rows=["A2"], rows=[{"topic": "Третья"}])
		self.assertEqual(
			[с["id"] for с in д["tables"]["agreements"]], ["A1", "A3"], "номера не переиспользуются"
		)
		self.assertEqual(д["seq"], {"agreements": 3})

	def test_поля_пишутся_и_стираются(self):
		д = data.записать(ПРАВИЛА, None, fields={"method": " Согласие ", "exception": "Бюджет"})
		д = data.записать(ПРАВИЛА, д, fields={"exception": "  "})
		self.assertEqual(д["fields"], {"method": "Согласие"})

	def test_отказы(self):
		журнал = data.записать(ЖУРНАЛ, None, rows=[{"topic": "Ретро"}])
		длинно = "я" * 4001
		for имя, (раздел, параметры, код, подробности) in {
			"строки у раздела one": (
				ПРАВИЛА,
				{"rows": [{"method": "x"}]},
				codes.НЕ_ТОТ_РАЗДЕЛ,
				{"rows": "one"},
			),
			"удаление у раздела one": (
				ПРАВИЛА,
				{"delete_rows": ["H1"]},
				codes.НЕ_ТОТ_РАЗДЕЛ,
				{"rows": "one"},
			),
			"поля у раздела many": (
				ЖУРНАЛ,
				{"fields": {"topic": "x"}},
				codes.НЕ_ТОТ_РАЗДЕЛ,
				{"rows": "many"},
			),
			"нечего писать": (ЖУРНАЛ, {"rows": [], "fields": {}}, codes.НЕЧЕГО_ПИСАТЬ, {}),
			"нет колонки": (
				ЖУРНАЛ,
				{"rows": [{"topik": "x"}]},
				codes.НЕТ_КОЛОНКИ,
				{"column": "topik", "columns": ["topic", "decision", "owner"]},
			),
			"нет поля": (
				ПРАВИЛА,
				{"fields": {"metod": "x"}},
				codes.НЕТ_ПОЛЯ,
				{"field": "metod", "fields": ["method", "exception", "who_breaks"]},
			),
			"правка строки, которой нет": (
				ЖУРНАЛ,
				{"rows": [{"id": "A9", "topic": "x"}]},
				codes.НЕТ_СТРОКИ,
				{"row": "A9"},
			),
			"удаление строки, которой нет": (
				ЖУРНАЛ,
				{"delete_rows": ["A9"]},
				codes.НЕТ_СТРОКИ,
				{"row": "A9"},
			),
			"длинная клетка": (
				ЖУРНАЛ,
				{"rows": [{"topic": длинно}]},
				codes.НЕВЕРНОЕ_ЗНАЧЕНИЕ,
				{"column": "topic", "max": 4000},
			),
			"длинное поле": (
				ПРАВИЛА,
				{"fields": {"method": длинно}},
				codes.НЕВЕРНОЕ_ЗНАЧЕНИЕ,
				{"field": "method", "max": 4000},
			),
			"не текст": (ЖУРНАЛ, {"rows": [{"topic": ["a"]}]}, codes.НЕВЕРНОЕ_ЗНАЧЕНИЕ, {"column": "topic"}),
			"флажок не текст": (
				ПРАВИЛА,
				{"fields": {"method": True}},
				codes.НЕВЕРНОЕ_ЗНАЧЕНИЕ,
				{"field": "method"},
			),
			"строки не список": (ЖУРНАЛ, {"rows": "{}"}, codes.НЕВЕРНОЕ_ЗНАЧЕНИЕ, {"param": "rows"}),
		}.items():
			with self.subTest(имя):
				до = repr(журнал)
				отказ(
					self,
					код,
					lambda раздел=раздел, параметры=параметры: data.записать(раздел, журнал, **параметры),
					**подробности,
				)
				self.assertEqual(repr(журнал), до, "отказ не меняет данных")

	def test_больше_предела_строк_отказ(self):
		д = data.записать(ЖУРНАЛ, None, rows=[{"topic": str(н)} for н in range(data.СТРОК_МАКС)])
		отказ(
			self,
			codes.СТРОК_СЛИШКОМ_МНОГО,
			lambda: data.записать(ЖУРНАЛ, д, rows=[{"topic": "лишняя"}]),
			max=data.СТРОК_МАКС,
		)

	def test_текст_отказа_на_языке_запроса(self):
		"""Отказ записи документа видит человек на странице «Мои документы»: текст
		— на языке запроса, плейсхолдер подставлен (learning-services#766)."""
		д = data.записать(ЖУРНАЛ, None, rows=[{"topic": str(н)} for н in range(data.СТРОК_МАКС)])
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		for язык, текст in (
			("en", f"No more than {data.СТРОК_МАКС} rows"),
			("ru", f"Не больше {data.СТРОК_МАКС} строк"),
		):
			with self.subTest(язык):
				frappe.local.lang = язык
				with self.assertRaises(Отказ) as пойман:
					data.записать(ЖУРНАЛ, д, rows=[{"topic": "лишняя"}])
				self.assertEqual(пойман.exception.сообщение, текст)

	def test_строки_и_json_строкой(self):
		"""Тело запроса формой приносит списки и объекты строками JSON."""
		д = data.записать(ЖУРНАЛ, None, rows='[{"topic": "Ретро"}]')
		д = data.записать(ПРАВИЛА, д, fields='{"method": "Согласие"}')
		self.assertEqual(
			(д["tables"]["agreements"][0]["topic"], д["fields"]["method"]), ("Ретро", "Согласие")
		)

	def test_очистка(self):
		д = data.записать(ЖУРНАЛ, None, rows=[{"topic": "Ретро"}])
		д = data.записать(ПРАВИЛА, д, fields={"method": "Согласие"})
		д["fields"]["other_field"] = "чужое"

		без_журнала = data.очистить(ЖУРНАЛ, д)
		self.assertNotIn("agreements", без_журнала["tables"])
		self.assertEqual(без_журнала["seq"], {"agreements": 1}, "номера после очистки не переиспользуются")
		self.assertEqual(data.очистить(ПРАВИЛА, д)["fields"], {"other_field": "чужое"})


class TestЗатронутое(UnitTestCase):
	"""Дописывание и правка заполненного различаются (learning-services#614)."""

	def test_раздел_many(self):
		было = data.записать(ЖУРНАЛ, None, rows=[{"topic": "Ретро"}, {"topic": "Созвоны"}])
		for что, (запись, ожидается) in {
			"новая строка": ({"rows": [{"topic": "Третья"}]}, []),
			"пустая клетка": ({"rows": [{"id": "A1", "decision": "Раз в неделю"}]}, []),
			"то же значение": ({"rows": [{"id": "A1", "topic": "Ретро"}]}, []),
			"правка клетки": ({"rows": [{"id": "A1", "topic": "Демо"}]}, ["A1.topic"]),
			"id в другом регистре": ({"rows": [{"id": "a1", "topic": "Демо"}]}, ["A1.topic"]),
			"стёртая клетка": ({"rows": [{"id": "A2", "topic": ""}]}, ["A2.topic"]),
			"удалённая строка": ({"delete_rows": ["A2"]}, ["A2"]),
			"удаление и новая строка": ({"delete_rows": ["A2"], "rows": [{"topic": "Ещё"}]}, ["A2"]),
		}.items():
			with self.subTest(что):
				стало = data.записать(ЖУРНАЛ, было, **запись)
				self.assertEqual(data.затронутое(ЖУРНАЛ, было, стало), ожидается)
		self.assertEqual(data.затронутое(ЖУРНАЛ, было, data.очистить(ЖУРНАЛ, было)), ["A1", "A2"])
		# Число становится текстом при записи: то же значение числом — не правка.
		с_числом = data.записать(ЖУРНАЛ, было, rows=[{"id": "A1", "decision": 12}])
		то_же = data.записать(ЖУРНАЛ, с_числом, rows=[{"id": "A1", "decision": "12"}])
		self.assertEqual(data.затронутое(ЖУРНАЛ, с_числом, то_же), [])

	def test_раздел_one(self):
		было = data.записать(ПРАВИЛА, None, fields={"method": "Согласие"})
		for что, (поля, ожидается) in {
			"пустое поле": ({"exception": "Бюджет"}, []),
			"правка поля": ({"method": "Голосование"}, ["method"]),
			"стёртое поле": ({"method": ""}, ["method"]),
		}.items():
			with self.subTest(что):
				стало = data.записать(ПРАВИЛА, было, fields=поля)
				self.assertEqual(data.затронутое(ПРАВИЛА, было, стало), ожидается)


class TestИзменённыеКлетки(UnitTestCase):
	"""Какие клетки запись написала и какие опустошила — по ним ставятся и
	снимаются отметки «новое от агента» (learning-services#953)."""

	def test_раздел_many(self):
		было = data.записать(ЖУРНАЛ, None, rows=[{"topic": "Ретро", "decision": "Да"}, {"topic": "Созвоны"}])
		for что, (запись, записанные, опустевшие) in {
			"новая строка": (
				{"rows": [{"topic": "Третья", "decision": "Нет"}]},
				["agreements|A3|topic", "agreements|A3|decision"],
				[],
			),
			"пустая новая строка": ({"rows": [{}]}, [], []),
			"правка и пустая клетка": (
				{"rows": [{"id": "A1", "topic": "Демо", "owner": "Маша"}]},
				["agreements|A1|topic", "agreements|A1|owner"],
				[],
			),
			"то же значение": ({"rows": [{"id": "A1", "topic": "Ретро"}]}, [], []),
			"стёртая клетка": ({"rows": [{"id": "A1", "decision": ""}]}, [], ["agreements|A1|decision"]),
			"удалённая строка": (
				{"delete_rows": ["A1"]},
				[],
				["agreements|A1|topic", "agreements|A1|decision"],
			),
		}.items():
			with self.subTest(что):
				стало = data.записать(ЖУРНАЛ, было, **запись)
				self.assertEqual(data.изменённые_клетки(ЖУРНАЛ, было, стало), (записанные, опустевшие))
		self.assertEqual(
			data.изменённые_клетки(ЖУРНАЛ, было, data.очистить(ЖУРНАЛ, было)),
			([], ["agreements|A1|topic", "agreements|A1|decision", "agreements|A2|topic"]),
		)

	def test_раздел_one(self):
		было = data.записать(ПРАВИЛА, None, fields={"method": "Согласие"})
		for что, (поля, записанные, опустевшие) in {
			"новое поле": ({"exception": "Бюджет"}, ["how_we_decide||exception"], []),
			"правка поля": ({"method": "Голосование"}, ["how_we_decide||method"], []),
			"то же значение": ({"method": "Согласие"}, [], []),
			"стёртое поле": ({"method": ""}, [], ["how_we_decide||method"]),
		}.items():
			with self.subTest(что):
				стало = data.записать(ПРАВИЛА, было, fields=поля)
				self.assertEqual(data.изменённые_клетки(ПРАВИЛА, было, стало), (записанные, опустевшие))
		self.assertEqual(
			data.изменённые_клетки(ПРАВИЛА, было, data.очистить(ПРАВИЛА, было)),
			([], ["how_we_decide||method"]),
		)


class TestНовоеОтАгента(UnitTestCase):
	"""Отметки «новое от агента»: кто ставит, кто снимает, что видит страница
	(learning-services#953)."""

	РАНО = "2026-12-01T10:00:00"
	ПОЗДНО = "2026-12-02T10:00:00"

	def test_обновить(self):
		прежние = {"a|A1|topic": self.РАНО, "a|A1|note": self.РАНО, "a|A2|topic": self.РАНО}
		записанные, опустевшие = ["a|A1|topic", "a|A3|topic"], ["a|A2|topic"]
		self.assertEqual(
			news.обновить(прежние, записанные, опустевшие, True, self.ПОЗДНО),
			{"a|A1|topic": self.ПОЗДНО, "a|A1|note": self.РАНО, "a|A3|topic": self.ПОЗДНО},
			"агент отмечает записанное, опустевшее теряет отметку",
		)
		self.assertEqual(
			news.обновить(прежние, записанные, опустевшие, False, self.ПОЗДНО),
			{"a|A1|note": self.РАНО},
			"сайт снимает отметки с того, что изменил",
		)

	def test_новое_и_подрезка(self):
		д = data.записать(ЖУРНАЛ, None, rows=[{"topic": "Ретро", "decision": "Да"}, {"topic": "Созвоны"}])
		д = data.записать(ПРАВИЛА, д, fields={"method": "Согласие"})
		д["tables"]["agreements"][0]["removed"] = "Убранная колонка"
		отметки = {
			"how_we_decide||method": self.ПОЗДНО,
			"agreements|A2|topic": self.ПОЗДНО,
			"agreements|A1|decision": self.ПОЗДНО,
			"agreements|A1|topic": self.РАНО,
			"agreements|A1|owner": self.ПОЗДНО,  # клетка пуста
			"agreements|A1|removed": self.ПОЗДНО,  # колонки нет в схеме
			"gone|G1|x": self.ПОЗДНО,  # раздела нет в схеме
			"agreements|A9|topic": "не время",
		}
		сырые = json.dumps(отметки)
		разделы = [ЖУРНАЛ, ПРАВИЛА]
		просмотрено = datetime.fromisoformat("2026-12-01T12:00:00")

		self.assertEqual(
			news.новое(разделы, д, сырые, просмотрено),
			[
				{"block": "agreements", "row": "A1", "column": "decision"},
				{"block": "agreements", "row": "A2", "column": "topic"},
				{"block": "how_we_decide", "row": None, "column": "method"},
			],
			"новее просмотра, непустое, в схеме; порядок документа",
		)
		self.assertEqual(len(news.новое(разделы, д, сырые, None)), 4, "без просмотра — все отмеченные")
		self.assertEqual(news.новое(разделы, д, None, None), [])
		self.assertEqual(
			news.подрезать(сырые, просмотрено),
			{к: в for к, в in отметки.items() if в == self.ПОЗДНО},
			"просмотренное и испорченное уходит, записанное позже остаётся",
		)


class TestПравкиУченика(UnitTestCase):
	"""Что ученик поправил сам с прошлого чтения агента (learning-services#967)."""

	РАНО = "2026-12-01T10:00:00"
	ПОЗДНО = "2026-12-02T10:00:00"
	МЕЖДУ = datetime.fromisoformat("2026-12-01T12:00:00")

	def _правка(self, прежние, раздел, было, агент=False, **запись):
		стало = data.очистить(раздел, было) if запись.get("clear") else data.записать(раздел, было, **запись)
		return edits.обновить(прежние, раздел, было, стало, агент, self.ПОЗДНО)

	def test_обновить(self):
		было = data.записать(
			ЖУРНАЛ, None, rows=[{"topic": "Ретро", "decision": "Да"}, {"topic": "Созвоны"}, {}]
		)
		прежние = {"agreements|A1|topic": self.РАНО, "agreements|A2|topic": self.РАНО}
		for что, агент, запись, ожидается in (
			(
				"ученик правит, стирает и добавляет",
				False,
				{
					"rows": [
						{"id": "A1", "decision": ""},
						{"id": "A2", "topic": "Встречи"},
						{"topic": "Новая"},
					]
				},
				{
					"agreements|A1|topic": self.РАНО,
					"agreements|A1|decision": self.ПОЗДНО,
					"agreements|A2|topic": self.ПОЗДНО,
					"agreements|A4|topic": self.ПОЗДНО,
				},
			),
			(
				"удалённая строка — одна отметка вместо отметок клеток",
				False,
				{"delete_rows": ["A1"]},
				{"agreements|A2|topic": self.РАНО, "agreements|A1|": self.ПОЗДНО},
			),
			("удалена пустая строка — сказать нечего", False, {"delete_rows": ["A3"]}, прежние),
			(
				"очистка удаляет все строки",
				False,
				{"clear": True},
				{"agreements|A1|": self.ПОЗДНО, "agreements|A2|": self.ПОЗДНО},
			),
			(
				"запись агента снимает отметку с того, что изменила",
				True,
				{"rows": [{"id": "A1", "topic": "Демо", "decision": "Нет"}], "delete_rows": ["A2"]},
				{},
			),
			("то же значение — не правка", False, {"rows": [{"id": "A1", "topic": "Ретро"}]}, прежние),
		):
			with self.subTest(что):
				self.assertEqual(self._правка(прежние, ЖУРНАЛ, было, агент, **запись), ожидается)

		стёрта = data.записать(ЖУРНАЛ, было, rows=[{"id": "A2", "topic": ""}])
		self.assertEqual(
			self._правка({"agreements|A2|topic": self.РАНО}, ЖУРНАЛ, стёрта, delete_rows=["A2"]),
			{"agreements|A2|": self.ПОЗДНО},
			"сначала стёр, потом удалил строку — сказано об удалении",
		)
		поля = data.записать(ПРАВИЛА, None, fields={"method": "Согласие"})
		self.assertEqual(
			self._правка({}, ПРАВИЛА, поля, clear=True),
			{"how_we_decide||method": self.ПОЗДНО},
			"у раздела one строк нет — отмечено поле",
		)

	def test_с_прошлого_чтения(self):
		д = data.записать(ЖУРНАЛ, None, rows=[{"topic": "Ретро", "owner": "Маша"}, {"topic": "Созвоны"}])
		д = data.записать(ПРАВИЛА, д, fields={"method": "Согласие"})
		отметки = {
			"how_we_decide||method": self.ПОЗДНО,
			"agreements|A7|": self.ПОЗДНО,
			"agreements|A6|": self.РАНО,
			"agreements|A1|owner": self.ПОЗДНО,
			"agreements|A1|decision": self.ПОЗДНО,  # стёрта
			"agreements|A1|topic": self.РАНО,
			"agreements|A1|removed": self.ПОЗДНО,  # колонки нет в схеме
			"gone|G1|x": self.ПОЗДНО,  # раздела нет в схеме
			"gone|G2|": self.ПОЗДНО,
		}
		self.assertEqual(
			edits.с_прошлого_чтения([ЖУРНАЛ, ПРАВИЛА], д, json.dumps(отметки), self.МЕЖДУ),
			[
				{"key": "agreements", "row": "A1", "columns": ["decision", "owner"]},
				{"key": "agreements", "row": "A7", "deleted": True},
				{"key": "how_we_decide", "row": None, "columns": ["method"]},
			],
			"новее чтения, в схеме; порядок документа, удалённые строки — в конце раздела",
		)
		self.assertEqual(edits.с_прошлого_чтения([ЖУРНАЛ, ПРАВИЛА], д, None, self.МЕЖДУ), [])

	def test_прочитано(self):
		отметки = json.dumps({"a|A1|x": self.РАНО, "a|A1|y": self.ПОЗДНО})
		было = {"Claude": "2026-11-30T10:00:00", "ChatGPT": "2026-11-30T10:00:00"}
		чтения, остались = edits.прочитано(json.dumps(было), отметки, "Claude", self.МЕЖДУ)
		self.assertEqual(чтения, {**было, "Claude": self.МЕЖДУ.isoformat()})
		self.assertEqual(остались, json.loads(отметки), "ChatGPT ещё не видел ни одной")
		чтения, остались = edits.прочитано(json.dumps(чтения), отметки, "ChatGPT", self.МЕЖДУ)
		self.assertEqual(остались, {"a|A1|y": self.ПОЗДНО}, "увиденное всеми уходит")
		раньше = datetime.fromisoformat("2026-11-01T10:00:00")
		self.assertEqual(
			edits.прочитано(json.dumps(чтения), отметки, "Claude", раньше)[0], чтения, "назад не идёт"
		)


class TestЗаполненность(UnitTestCase):
	def test_состояние_раздела(self):
		"""Готов, черновик или пуст — то же правило, что у страницы документа
		(`sectionState`): черновик — записано хоть что-то, но раздел не готов."""
		for имя, раздел, запись, ожидается in (
			("many: строк нет", ЖУРНАЛ, None, fill.ПУСТ),
			("many: только заведённая пустая строка", ЖУРНАЛ, {"rows": [{}]}, fill.ПУСТ),
			("many: нет обязательного", ЖУРНАЛ, {"rows": [{"decision": "Раз в неделю"}]}, fill.ЧЕРНОВИК),
			(
				"many: пустая строка рядом с черновиком",
				ЖУРНАЛ,
				{"rows": [{}, {"decision": "Да"}]},
				fill.ЧЕРНОВИК,
			),
			("many: заполнен", ЖУРНАЛ, {"rows": [{"topic": "Ретро"}]}, fill.ГОТОВ),
			("one: полей нет", ПРАВИЛА, None, fill.ПУСТ),
			("one: только необязательное", ПРАВИЛА, {"fields": {"exception": "Бюджет"}}, fill.ЧЕРНОВИК),
			("one: обязательное есть", ПРАВИЛА, {"fields": {"method": "Согласие"}}, fill.ГОТОВ),
		):
			with self.subTest(имя):
				д = data.записать(раздел, None, **запись) if запись else data.данные(None)
				self.assertEqual(fill.состояние(раздел, д), ожидается)
		# Значение колонки, которой нет в схеме, — не запись: наружу оно не выходит.
		д = data.данные(
			{"tables": {"agreements": [{"id": "A1", "removed": "Старое"}]}, "fields": {"gone": "x"}}
		)
		self.assertEqual((fill.состояние(ЖУРНАЛ, д), fill.состояние(ПРАВИЛА, д)), (fill.ПУСТ, fill.ПУСТ))

	def test_раздел_many(self):
		for имя, строки, заполнен, пустые in (
			("строк нет", [], False, []),
			# Страница заводит пустую строку и заполняет её потом: такая строка не в счёт.
			("только пустая строка", [{}], False, []),
			("обязательное непусто", [{"topic": "Ретро"}], True, []),
			("пустая строка рядом с полной", [{"topic": "Ретро"}, {}], True, []),
			(
				"нет обязательного и условного",
				[{"decision": "Раз в две недели"}],
				False,
				[{"row": "A1", "column": "topic"}, {"row": "A1", "column": "owner"}],
			),
			("условие выполнено", [{"topic": "Ретро", "decision": "Да", "owner": "Маша"}], True, []),
		):
			with self.subTest(имя):
				д = data.записать(ЖУРНАЛ, None, rows=строки) if строки else data.данные(None)
				self.assertEqual(fill.заполнен(ЖУРНАЛ, д), заполнен)
				self.assertEqual(fill.пустые_клетки(ЖУРНАЛ, д), пустые)

	def test_раздел_one(self):
		нет_обязательных = schema.проверить_раздел(
			{"key": "notes", "rows": "one", "columns": [{"key": "note"}]}
		)
		for имя, раздел, поля, заполнен, пустые in (
			("пусто", ПРАВИЛА, {}, False, [{"field": "method"}]),
			("обязательное есть", ПРАВИЛА, {"method": "Согласие"}, True, []),
			(
				"условное не хватает",
				ПРАВИЛА,
				{"method": "Согласие", "exception": "Бюджет"},
				False,
				[{"field": "who_breaks"}],
			),
			("без обязательных — пусто", нет_обязательных, {}, False, []),
			("без обязательных — есть значение", нет_обязательных, {"note": "x"}, True, []),
		):
			with self.subTest(имя):
				д = data.данные({"fields": поля})
				self.assertEqual(fill.заполнен(раздел, д), заполнен)
				self.assertEqual(fill.пустые_клетки(раздел, д), пустые)

	def test_колонка_вне_схемы_не_видна(self):
		"""Клетка колонки, убранной из схемы, хранится, но в строках раздела её нет."""
		д = data.данные(
			{"tables": {"agreements": [{"id": "A1", "topic": "Ретро", "old": "x", "decision": ""}]}}
		)
		self.assertEqual(data.строки(ЖУРНАЛ, д), [{"id": "A1", "topic": "Ретро"}])


class TestВыгрузка(UnitTestCase):
	def данные(self) -> dict:
		д = data.записать(ЖУРНАЛ, None, rows=[{"topic": "Ретро | раз\nв две недели", "decision": "=1+1"}])
		д = data.записать(ПРАВИЛА, д, fields={"method": "Согласие\nили голосование"})
		# Данные, записанные раньше движком с числами, хранят число.
		д["fields"]["exception"] = 5
		return д

	def test_markdown(self):
		д = self.данные()
		self.assertEqual(
			export.markdown(ЖУРНАЛ, д),
			"| ID | Тема | Решение | Кто отвечает |\n| --- | --- | --- | --- |\n"
			"| A1 | Ретро \\| раз в две недели | =1+1 |  |",
		)
		self.assertEqual(
			export.markdown(ПРАВИЛА, д), "- Способ: Согласие\n  или голосование\n- Исключение: 5"
		)
		self.assertEqual(export.markdown(ЖУРНАЛ, data.данные(None)), "")
		# Подписи выгрузки — на языке получателя файла (learning-services#767).
		for язык, пусто in (("ru", "_Не заполнено._"), ("en", "_Not filled in._")):
			with self.subTest(язык):
				self.assertEqual(
					export.собрать_markdown("Журнал", [ПРАВИЛА, ЖУРНАЛ], data.данные(None), язык),
					f"# Журнал\n\n## Как мы решаем\n\n{пусто}\n\n## Договорённости\n\n{пусто}\n",
				)

	def test_книга_xlsx(self):
		from openpyxl import load_workbook

		второй = {**ЖУРНАЛ, "key": "areas", "title": "Договорённости"}
		странный = {**ЖУРНАЛ, "key": "odd", "title": "Что/где: [итог]?" + "я" * 40}
		история = {
			**ЖУРНАЛ,
			"key": "history",
			"title": "History",
			"columns": [{"key": "sum", "title": "=SUM(A1)", "required": False}],
		}
		книга = load_workbook(
			io.BytesIO(export.книга_xlsx([ЖУРНАЛ, ПРАВИЛА, второй, странный, история], self.данные(), "ru"))
		)

		self.assertEqual(
			книга.sheetnames,
			["Договорённости", "Поля", "Договорённости (2)", "Что где   итог  " + "я" * 15, "History (2)"],
			"имя History Excel держит за собой",
		)
		self.assertEqual(книга["History (2)"]["B1"].data_type, "s", "шапка с «=» — не формула")
		журнал = книга["Договорённости"]
		self.assertEqual([к.value for к in журнал[1]], ["ID", "Тема", "Решение", "Кто отвечает"])
		self.assertEqual([к.value for к in журнал[2]][:3], ["A1", "Ретро | раз\nв две недели", "=1+1"])
		self.assertEqual(журнал["C2"].data_type, "s", "текст с «=» — не формула")
		self.assertEqual(
			[[к.value for к in ряд] for ряд in книга["Поля"].iter_rows()],
			[
				["Раздел", "Поле", "Значение"],
				["Как мы решаем", "Способ", "Согласие\nили голосование"],
				["Как мы решаем", "Исключение", "5"],
				["Как мы решаем", "Кто снимает", None],
			],
		)

	def test_книга_xlsx_на_английском(self):
		"""Лист полей и его шапка — на языке получателя; названия — из схемы."""
		from openpyxl import load_workbook

		книга = load_workbook(io.BytesIO(export.книга_xlsx([ЖУРНАЛ, ПРАВИЛА], self.данные(), "en")))

		self.assertEqual(книга.sheetnames, ["Договорённости", "Fields"])
		self.assertEqual(
			[к.value for к in книга["Fields"][1]] + [к.value for к in книга["Fields"][2]][:2],
			["Section", "Field", "Value", "Как мы решаем", "Способ"],
		)


class TestЛист(UnitTestCase):
	"""Лист документа — HTML предпросмотра и PDF (learning-services#949)."""

	ЖУРНАЛ_ЛИСТА = schema.проверить_раздел(
		{
			"key": "agreements",
			"title": "Договорённости",
			"rows": "many",
			"columns": [
				{"key": "topic", "title": "Тема: о чём договорились", "required": True},
				{"key": "decision", "title": "Решение: что выбрали и почему"},
				{"key": "owner", "title": "Кто отвечает за исполнение", "short": "Ответственный"},
				{"key": "note", "title": "Заметка"},
			],
		}
	)

	def лист(self, д: dict, разделы=None, **параметры) -> str:
		return export.собрать_html(
			"Журнал", разделы or [self.ЖУРНАЛ_ЛИСТА, ПРАВИЛА], д, **{"язык": "ru", **параметры}
		)

	def test_шрифт_literata_на_экране_и_в_pdf(self):
		"""Лист набран Literata: на экране — файлами `woff2` с сайта, в PDF —
		`woff` внутри страницы (learning-services#960)."""
		from pathlib import Path

		from frappe.utils import scrub_urls

		д = data.записать(ПРАВИЛА, None, fields={"method": "Согласие"})
		экран, pdf = self.лист(д), self.лист(д, pdf=True)
		for лист in (экран, pdf):
			self.assertIn('"Literata", "DejaVu Serif", Georgia, serif', лист)
		адреса = re.findall(r"url\('/assets/lms_frappe_app/(fonts/[^']+\.woff2)'\)", экран)
		self.assertEqual(len(адреса), 6)
		for адрес in адреса:
			with self.subTest(адрес):
				self.assertTrue(Path(frappe.get_app_path("lms_frappe_app", "public", адрес)).is_file())
		self.assertNotIn("data:", экран)

		self.assertEqual(pdf.count("url(data:font/woff;base64,"), 2)
		self.assertNotIn("/assets/", pdf)
		# Печать PDF прогоняет лист через `scrub_urls`: правило шрифта она не трогает.
		self.assertEqual(scrub_urls(pdf), pdf)
		# Тело листа — одно и то же.
		self.assertEqual(экран.split("</style>", 1)[1], pdf.split("</style>", 1)[1])

	def test_короткая_подпись(self):
		for колонка, подпись in (
			({"title": "Тема: о чём договорились", "short": "Тема договора"}, "Тема договора"),
			({"title": "Тема: о чём: договорились"}, "Тема"),
			({"title": "Кто отвечает"}, "Кто отвечает"),
			({"title": ": без начала"}, ": без начала"),
		):
			with self.subTest(колонка["title"]):
				self.assertEqual(export.короткая_подпись(колонка), подпись)

	def test_только_заполненные_ответы_с_короткими_подписями(self):
		д = data.записать(
			self.ЖУРНАЛ_ЛИСТА,
			None,
			rows=[
				{"topic": "Ретро", "decision": "Раз в две недели", "owner": "Маша"},
				{},
				{"decision": "Без темы"},
			],
		)
		лист = self.лист(д, автор="Анна Петрова", курс="Договорённости в команде")

		self.assertTrue(лист.startswith("<!doctype html>"))
		# Заголовки раздела и записи — на одной странице с первым ответом.
		self.assertIn(
			'<div class="group keep"><h2>Договорённости</h2><h3>Ретро</h3>'
			'<dl><div class="pair keep"><dt>Решение</dt><dd>Раз в две недели</dd></div></dl></div>',
			лист,
		)
		self.assertIn("<dt>Ответственный</dt><dd>Маша</dd>", лист)
		# Первая колонка — заголовок записи; без неё — «Запись N» по порядку
		# заполненных записей: заведённая пустая строка — не запись.
		self.assertIn("<h3>Запись 2</h3>", лист)
		for нет in ("Заметка", "Тема", "Как мы решаем", "Кто отвечает"):
			with self.subTest(нет):
				self.assertNotIn(нет, лист)
		self.assertIn("Анна Петрова", лист)
		self.assertIn('<p class="course">Курс: Договорённости в команде</p>', лист)
		self.assertNotIn("<script", лист)

		пустой = self.лист(data.данные(None))
		self.assertIn('<p class="empty">Не заполнено.</p>', пустой)

	def test_коротко(self):
		д = data.записать(ПРАВИЛА, None, fields={"method": "Согласие"})
		коротко = [
			{"label": "Как решаем", "section": "how_we_decide", "column": "method"},
			{"label": "Первая тема", "section": "agreements", "column": "topic"},
		]
		for язык, пусто, заголовок in (
			("ru", "ещё не определено", "Коротко"),
			("en", "not decided yet", "In short"),
		):
			with self.subTest(язык):
				лист = self.лист(д, коротко=коротко, язык=язык)
				self.assertIn(
					f'<section class="summary"><h2>{заголовок}</h2><dl>'
					'<div class="pair keep"><dt>Как решаем</dt><dd>Согласие</dd></div>'
					f'<div class="pair keep"><dt>Первая тема</dt><dd class="empty">{пусто}</dd></div>',
					лист,
				)
		# Без «Коротко» в схеме — нет блока.
		self.assertNotIn('class="summary"', self.лист(д))
		# У раздела `many` значение — из первой непустой записи: заведённая
		# пустая строка записью не считается.
		д = data.записать(self.ЖУРНАЛ_ЛИСТА, д, rows=[{}, {"topic": "Ретро"}])
		self.assertIn(
			'<div class="pair keep"><dt>Первая тема</dt><dd>Ретро</dd></div>', self.лист(д, коротко=коротко)
		)

	def test_раздела_для_себя_на_листе_нет(self):
		"""Лист уходит получателю: ни ответов раздела для себя, ни пунктов
		«Коротко» из него, ни «Черновика» из-за него (learning-services#969)."""
		для_себя = [{**self.ЖУРНАЛ_ЛИСТА, "private": True}, ПРАВИЛА]
		коротко = [
			{"label": "Как решаем", "section": "how_we_decide", "column": "method"},
			{"label": "Пол цены", "section": "agreements", "column": "topic"},
		]
		# `decision` без обязательной темы: раздел для себя не готов.
		д = data.записать(self.ЖУРНАЛ_ЛИСТА, None, rows=[{"decision": "2 200 000"}])
		for pdf in (False, True):
			with self.subTest(pdf=pdf):
				лист = self.лист(д, для_себя, коротко=коротко, pdf=pdf)
				тело = лист.split("</style>", 1)[1]
				for нет in ("2 200 000", "Пол цены", "Договорённости"):
					self.assertNotIn(нет, тело)
				self.assertIn(
					'<p class="empty">То, что уходит получателю, ещё не заполнено.</p>', тело
				)

		д = data.записать(ПРАВИЛА, д, fields={"method": "Согласие"})
		лист = self.лист(д, для_себя, коротко=коротко)
		self.assertIn("<dt>Как решаем</dt><dd>Согласие</dd>", лист)
		self.assertNotIn('class="draft"', лист)
		self.assertNotIn("2 200 000", лист)
		# Все пункты «Коротко» — из раздела для себя: блока нет.
		self.assertNotIn('class="summary"', self.лист(д, для_себя, коротко=коротко[1:]))

	def test_длинный_ответ_переносится_по_строкам(self):
		"""Короткий ответ не разрывается между страницами (`keep`), длинный —
		переносится по строкам; заголовки над длинным первым ответом — в его
		первой строке (`lead`), с подписью (learning-services#960)."""
		абзац = "слово " * 60
		длинный = "\n".join([абзац.strip()] * 2)
		# Шесть строк по оценке — ещё целиком; семь коротких абзацев — уже нет.
		self.assertTrue(export._короткий("строка\n" * 5 + "строка"))
		self.assertFalse(export._короткий("строка\n" * 6 + "строка"))
		self.assertFalse(export._короткий(длинный))

		д = data.записать(
			self.ЖУРНАЛ_ЛИСТА, None, rows=[{"topic": "Ретро", "decision": длинный, "owner": "Маша"}]
		)
		д = data.записать(ПРАВИЛА, д, fields={"method": "Согласие", "exception": длинный})
		лист = self.лист(д)
		self.assertIn(
			'<div class="group lead"><div class="heads"><h2>Договорённости</h2><h3>Ретро</h3></div>'
			f'<dl><div class="pair"><dt>Решение</dt><dd>{длинный}</dd></div></dl></div>'
			'<dl><div class="pair keep"><dt>Ответственный</dt><dd>Маша</dd></div></dl>',
			лист,
		)
		# Подпись, которая не поместится в строку, — обёртка `keep`: в `lead`
		# под подпись место в одну строку.
		длинная = "Подпись " * 8
		раздел = schema.проверить_раздел(
			{
				"key": "notes",
				"title": "Заметки",
				"rows": "one",
				"columns": [{"key": "text", "title": длинная}],
			}
		)
		self.assertIn(
			f'<div class="group keep"><h2>Заметки</h2><dl><div class="pair"><dt>{длинная.strip()}</dt>',
			self.лист(data.данные({"fields": {"text": длинный}}), разделы=[раздел]),
		)
		# Длинный ответ не первым — пара без `keep`, заголовок — с коротким первым.
		self.assertIn(
			'<div class="group keep"><h2>Как мы решаем</h2>'
			'<dl><div class="pair keep"><dt>Способ</dt><dd>Согласие</dd></div></dl></div>'
			f'<dl><div class="pair"><dt>Исключение</dt><dd>{длинный}</dd></div></dl>',
			лист,
		)

	def test_черновик_пока_готовы_не_все_разделы(self):
		д = data.записать(self.ЖУРНАЛ_ЛИСТА, None, rows=[{"topic": "Ретро"}])
		self.assertFalse(export.готов([self.ЖУРНАЛ_ЛИСТА, ПРАВИЛА], д))
		self.assertIn('<p class="draft">Черновик</p>', self.лист(д))
		self.assertNotIn("Готово", self.лист(д))
		self.assertIn(
			'<p class="draft">Draft</p>',
			self.лист(data.данные(None), разделы=[ПРАВИЛА], язык="en"),
		)

		д = data.записать(ПРАВИЛА, д, fields={"method": "Согласие"})
		self.assertTrue(export.готов([self.ЖУРНАЛ_ЛИСТА, ПРАВИЛА], д))
		self.assertNotIn('class="draft"', self.лист(д))

	def test_разметка_из_ответа_экранирована(self):
		"""Ответы, названия, подписи и имя автора — текст: лист показывают на
		странице и печатают в PDF."""
		раздел = schema.проверить_раздел(
			{
				"key": "notes",
				"title": "Заметки <i>",
				"rows": "one",
				"columns": [{"key": "text", "title": "Текст <b>", "short": "Текст <u>"}],
			}
		)
		д = data.данные({"fields": {"text": "<script>alert(1)</script>\n<b>жирно</b> & ещё"}})
		лист = export.собрать_html(
			"Журнал <img src=x>",
			[раздел],
			д,
			автор='Анна <a href="x">',
			курс="<s>курс</s>",
			коротко=[{"label": "<em>итог</em>", "section": "notes", "column": "text"}],
			язык="ru",
		)
		тело = лист.split("</style>", 1)[1]
		for сырое in ("<script", "<b>", "<i>", "<u>", "<img", "<a ", "<s>", "<em>"):
			with self.subTest(сырое):
				self.assertNotIn(сырое, тело)
		# Перенос строки в ответе — как есть: лист держит его стилем `pre-wrap`.
		# `(` и `=` — сущностями: их не тронет `scrub_urls` при печати PDF.
		self.assertIn(
			"<dd>&lt;script&gt;alert&#40;1)&lt;/script&gt;\n&lt;b&gt;жирно&lt;/b&gt; &amp; ещё</dd>", тело
		)
		self.assertIn("<dt>Текст &lt;u&gt;</dt>", тело)
