# Copyright (c) 2026, NikoMusaev and Contributors
# See license.txt

"""Переводы программ и категорий Learning (learning-services#881): методы
конвейера `set_program_translations`, `set_category_translations` и поля
фикстуры.

Перевод в ответах о программах ученику проверяет `api/test_programs.py`.
"""

import json

import frappe
from frappe.tests import IntegrationTestCase, UnitTestCase

from lms_frappe_app.agent_learning import program_translations as переводы
from lms_frappe_app.agent_learning.errors import Отказ
from lms_frappe_app.api import authoring
from lms_frappe_app.tests.sample_data import создать_пользователя, создать_ученика


class UnitTestПроверкаПереводов(UnitTestCase):
	def ошибки(self, значение, тексты=переводы.ТЕКСТЫ_ПРОГРАММЫ) -> list[str]:
		with self.assertRaises(Отказ) as отказ:
			переводы.проверенные(значение, тексты)
		self.assertEqual(отказ.exception.код, переводы.ПЕРЕВОДЫ_НЕВЕРНЫ)
		return [ошибка["path"] for ошибка in отказ.exception.подробности["errors"]]

	def test_принимает_объект_и_строку_json(self):
		значение = {"en": {"title": " Cross-team work ", "description": "Three courses"}}
		for вид in (значение, json.dumps(значение)):
			with self.subTest(type(вид).__name__):
				self.assertEqual(
					переводы.проверенные(вид, переводы.ТЕКСТЫ_ПРОГРАММЫ),
					{"en": {"title": "Cross-team work", "description": "Three courses"}},
				)

	def test_пустые_тексты_и_языки_отбрасываются(self):
		self.assertEqual(
			переводы.проверенные(
				{"en": {"title": "T", "description": "  "}, "de": {}}, переводы.ТЕКСТЫ_ПРОГРАММЫ
			),
			{"en": {"title": "T"}},
		)
		self.assertEqual(переводы.проверенные({}, переводы.ТЕКСТЫ_КАТЕГОРИИ), {})

	def test_отказы(self):
		for значение, тексты, пути in (
			("{не json", переводы.ТЕКСТЫ_ПРОГРАММЫ, [""]),
			('["en"]', переводы.ТЕКСТЫ_ПРОГРАММЫ, [""]),
			({"ru": {"title": "Работа"}}, переводы.ТЕКСТЫ_ПРОГРАММЫ, ["ru"]),
			({"eng": {"title": "T"}, "EN": {"title": "T"}}, переводы.ТЕКСТЫ_ПРОГРАММЫ, ["eng", "EN"]),
			({"en": "Title"}, переводы.ТЕКСТЫ_ПРОГРАММЫ, ["en"]),
			({"en": {"subtitle": "S"}}, переводы.ТЕКСТЫ_ПРОГРАММЫ, ["en.subtitle"]),
			({"en": {"description": "D"}}, переводы.ТЕКСТЫ_КАТЕГОРИИ, ["en.description"]),
			(
				{"en": {"title": 5, "description": ["D"]}},
				переводы.ТЕКСТЫ_ПРОГРАММЫ,
				["en.title", "en.description"],
			),
		):
			with self.subTest(значение):
				self.assertEqual(self.ошибки(значение, тексты), пути)


class IntegrationTestПереводыПрограммИКатегорий(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Administrator")
		self.суффикс = frappe.generate_hash(length=6)
		self.программа = (
			frappe.get_doc(
				{"doctype": "LMS Program", "title": f"Работа между отделами {self.суффикс}", "published": 1}
			)
			.insert(ignore_permissions=True)
			.name
		)
		self.категория = (
			frappe.get_doc({"doctype": "LMS Category", "category": f"Управление {self.суффикс}"})
			.insert(ignore_permissions=True)
			.name
		)
		frappe.set_user(
			создать_пользователя(f"tr-bot-{self.суффикс}@example.com", authoring.РОЛЬ_ПУБЛИКАТОРА)
		)

	def test_поля_в_фикстуре(self):
		for doctype, поле in (
			("LMS Program", переводы.ПОЛЕ_ПРОГРАММЫ),
			("LMS Category", переводы.ПОЛЕ_КАТЕГОРИИ),
		):
			with self.subTest(doctype):
				описание = frappe.get_meta(doctype).get_field(поле)
				self.assertIsNotNone(описание)
				self.assertEqual((описание.fieldtype, описание.read_only), ("JSON", 1))

	def test_программа_заменяется_целиком_и_повтор_ничего_не_меняет(self):
		значение = {"en": {"title": "Cross-team work", "description": "Three courses"}}

		ответ = authoring.set_program_translations(program=self.программа, translations=значение)

		self.assertTrue(ответ["ok"], ответ)
		self.assertEqual(
			ответ["data"], {"program": self.программа, "translations": значение, "changed": True}
		)
		with self.subTest("повтор"):
			повтор = authoring.set_program_translations(
				program=self.программа, translations=json.dumps(значение)
			)
			self.assertEqual(повтор["data"]["changed"], False)
		with self.subTest("замена целиком: прежних текстов не остаётся"):
			ответ = authoring.set_program_translations(
				program=self.программа, translations={"en": {"title": "Between teams"}}
			)
			self.assertEqual(ответ["data"]["translations"], {"en": {"title": "Between teams"}})
			self.assertEqual(
				json.loads(frappe.db.get_value("LMS Program", self.программа, переводы.ПОЛЕ_ПРОГРАММЫ)),
				{"en": {"title": "Between teams"}},
			)
		with self.subTest("имя и русские поля не меняются"):
			self.assertTrue(frappe.db.exists("LMS Program", self.программа))
			self.assertEqual(
				frappe.db.get_value("LMS Program", self.программа, "title"),
				f"Работа между отделами {self.суффикс}",
			)
		with self.subTest("пустой объект снимает переводы"):
			ответ = authoring.set_program_translations(program=self.программа, translations={})
			self.assertEqual((ответ["data"]["translations"], ответ["data"]["changed"]), ({}, True))

	def test_категория(self):
		ответ = authoring.set_category_translations(
			category=self.категория, translations={"en": {"title": "Management"}}
		)

		self.assertEqual(
			ответ["data"],
			{"category": self.категория, "translations": {"en": {"title": "Management"}}, "changed": True},
		)
		self.assertFalse(
			authoring.set_category_translations(
				category=self.категория, translations={"en": {"title": "Management"}}
			)["data"]["changed"]
		)
		self.assertEqual(frappe.db.get_value("LMS Category", self.категория, "category"), self.категория)

	def test_отказы(self):
		for метод, вызов, код in (
			(
				"нет программы",
				lambda: authoring.set_program_translations(program=f"нет-{self.суффикс}", translations={}),
				authoring.ПРОГРАММА_НЕ_НАЙДЕНА,
			),
			(
				"нет категории",
				lambda: authoring.set_category_translations(category=f"нет-{self.суффикс}", translations={}),
				authoring.КАТЕГОРИЯ_НЕ_НАЙДЕНА,
			),
			(
				"форма переводов — отказ сервиса кодом контракта",
				lambda: authoring.set_program_translations(
					program=self.программа, translations={"ru": {"title": "Работа"}}
				),
				переводы.ПЕРЕВОДЫ_НЕВЕРНЫ,
			),
		):
			with self.subTest(метод):
				ответ = вызов()
				self.assertFalse(ответ["ok"], ответ)
				self.assertEqual(ответ["error"]["code"], код, ответ)
		self.assertFalse(frappe.db.get_value("LMS Program", self.программа, переводы.ПОЛЕ_ПРОГРАММЫ))
		self.assertFalse(frappe.db.get_value("LMS Category", self.категория, переводы.ПОЛЕ_КАТЕГОРИИ))

	def test_ученику_нельзя(self):
		frappe.set_user(создать_ученика(f"tr-pupil-{self.суффикс}@example.com"))
		for метод, вызов in (
			(
				"set_program_translations",
				lambda: authoring.set_program_translations(
					program=self.программа, translations={"en": {"title": "Mine"}}
				),
			),
			(
				"set_category_translations",
				lambda: authoring.set_category_translations(
					category=self.категория, translations={"en": {"title": "Mine"}}
				),
			),
		):
			with self.subTest(метод):
				with self.assertRaises(frappe.PermissionError):
					вызов()
		frappe.set_user("Administrator")
		self.assertFalse(frappe.db.get_value("LMS Program", self.программа, переводы.ПОЛЕ_ПРОГРАММЫ))
