# Copyright (c) 2026, NikoMusaev and Contributors
# See license.txt

"""Порядок курсов программы Learning — на сервере, а не только в интерфейсе (#405)."""

import json

import frappe
from frappe.tests import IntegrationTestCase

from lms_frappe_app.agent_learning.programs import ПОРЯДОК_ПРОГРАММЫ, программы_курсов
from lms_frappe_app.api import public, student
from lms_frappe_app.testing import сколько_запросов
from lms_frappe_app.tests.sample_data import курс_из_релиза, создать_ученика, создать_урок, урок_релиза


class IntegrationTestPrograms(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Administrator")
		суффикс = frappe.generate_hash(length=6)
		self.ученик = создать_ученика(f"program-{суффикс}@example.com")
		self.посторонний = создать_ученика(f"program-other-{суффикс}@example.com")
		# Первый курс — из релиза: его дерево (`course_outline`) отдаётся только
		# курсу из релиза.
		первый, _ = курс_из_релиза()
		self.урок_первого = урок_релиза(первый, "l-1")
		self.урок_второго = создать_урок(f"Второй {суффикс}")
		self.первый = self._курс(self.урок_первого)
		self.второй = self._курс(self.урок_второго)
		self.программа = frappe.get_doc(
			{
				"doctype": "LMS Program",
				"title": f"Цепочка {суффикс}",
				"published": 1,
				"enforce_course_order": 1,
				"program_courses": [{"course": self.первый}, {"course": self.второй}],
				"program_members": [{"member": self.ученик}],
			}
		).insert(ignore_permissions=True)

	@staticmethod
	def _курс(урок: str) -> str:
		курс = frappe.db.get_value(
			"Course Chapter", frappe.db.get_value("Course Lesson", урок, "chapter"), "course"
		)
		frappe.db.set_value("LMS Course", курс, "published", 1)
		return курс

	def от_имени(self, кто: str, метод, **аргументы):
		frappe.set_user(кто)
		try:
			return метод(**аргументы)
		finally:
			frappe.set_user("Administrator")

	def _пройти(self, курс: str) -> None:
		frappe.db.set_value("LMS Enrollment", {"member": self.ученик, "course": курс}, "progress", 100)

	def test_участник_не_записывается_через_голову_предыдущего(self):
		"""Пройденный предыдущий курс открывает следующий."""
		with self.subTest("предыдущий не пройден"):
			ответ = self.от_имени(self.ученик, student.enroll, course=self.второй)

			self.assertEqual(ответ["error"]["code"], ПОРЯДОК_ПРОГРАММЫ)
			self.assertEqual(ответ["error"]["previous"]["id"], self.первый)
			self.assertEqual(ответ["error"]["program"], self.программа.name)

		with self.subTest("текст отказа — на языке запроса, курс и программа — из переводов"):
			# learning-services#766, #881: отказ видит человек на странице курса.
			frappe.db.set_value(
				"LMS Course", self.первый, "course_translations", json.dumps({"en": {"title": "First steps"}})
			)
			frappe.db.set_value(
				"LMS Program",
				self.программа.name,
				"program_translations",
				json.dumps({"en": {"title": "Chain"}}),
			)
			русское = frappe.db.get_value("LMS Course", self.первый, "title")
			self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
			for язык, начало in (
				("en", "Complete the course “First steps” first: the program “Chain” must"),
				("ru", f"Сначала пройдите курс «{русское}»: программа «{self.программа.title}»"),
			):
				frappe.local.lang = язык
				ответ = self.от_имени(self.ученик, student.enroll, course=self.второй)
				self.assertTrue(ответ["error"]["message"].startswith(начало), ответ["error"]["message"])
				self.assertEqual(ответ["error"]["program"], self.программа.name)

		with self.subTest("предыдущий открыт для записи"):
			self.assertTrue(self.от_имени(self.ученик, student.enroll, course=self.первый)["ok"])

		self._пройти(self.первый)
		with self.subTest("пройденный предыдущий открывает следующий"):
			self.assertTrue(self.от_имени(self.ученик, student.enroll, course=self.второй)["ok"])

	def test_без_обязательного_порядка_курс_открыт(self):
		frappe.db.set_value("LMS Program", self.программа.name, "enforce_course_order", 0)

		self.assertTrue(self.от_имени(self.ученик, student.enroll, course=self.второй)["ok"])

	def test_занятие_тоже_проверяет_порядок(self):
		# Запись могла появиться до вступления в программу.
		frappe.get_doc({"doctype": "LMS Enrollment", "member": self.ученик, "course": self.второй}).insert(
			ignore_permissions=True
		)

		ответ = self.от_имени(self.ученик, student.start_lesson, lesson=self.урок_второго)

		self.assertEqual(ответ["error"]["code"], ПОРЯДОК_ПРОГРАММЫ)
		self.assertFalse(
			frappe.db.exists("Agent Learning Session", {"student": self.ученик, "lesson": self.урок_второго})
		)

	def test_страница_курса_знает_место_и_замок(self):
		"""Неопубликованную программу видит только участник."""
		with self.subTest("опубликованная программа"):
			участнику = self.от_имени(self.ученик, public.course_programs, course=self.второй)["data"]
			постороннему = self.от_имени(self.посторонний, public.course_programs, course=self.второй)["data"]

			[программа] = участнику["programs"]
			self.assertEqual((программа["number"], программа["total"]), (2, 2))
			self.assertTrue(программа["member"])
			self.assertEqual(программа["locked_by"]["id"], self.первый)
			self.assertEqual(программа["previous"]["id"], self.первый)
			[чужая] = постороннему["programs"]
			self.assertFalse(чужая["member"])
			self.assertIsNone(чужая["locked_by"])

		frappe.db.set_value("LMS Program", self.программа.name, "published", 0)
		with self.subTest("неопубликованная программа"):
			постороннему = self.от_имени(self.посторонний, public.course_programs, course=self.второй)["data"]
			участнику = self.от_имени(self.ученик, public.course_programs, course=self.второй)["data"]

			self.assertEqual(постороннему["programs"], [])
			self.assertEqual(len(участнику["programs"]), 1)

	def test_страница_урока_ведёт_к_предыдущему_курсу(self):
		вход = self.от_имени(self.ученик, public.lesson_entry, lesson=self.урок_второго)["data"]

		self.assertEqual(вход["program_lock"]["previous"]["id"], self.первый)
		self.assertIsNone(
			self.от_имени(self.ученик, public.lesson_entry, lesson=self.урок_первого)["data"]["program_lock"]
		)

	def test_каталог_агенту_показывает_цепочку_и_замок(self):
		участнику = self.от_имени(self.ученик, student.list_catalog)["data"]["courses"]
		постороннему = self.от_имени(self.посторонний, student.list_catalog)["data"]["courses"]

		[первый] = [курс["programs"] for курс in участнику if курс["id"] == self.первый]
		[второй] = [курс["programs"] for курс in участнику if курс["id"] == self.второй]
		self.assertEqual((первый[0]["number"], первый[0]["next"]["id"]), (1, self.второй))
		self.assertIsNone(первый[0]["locked_by"])
		self.assertEqual(второй[0]["locked_by"]["id"], self.первый)
		[чужой] = [курс["programs"] for курс in постороннему if курс["id"] == self.второй]
		self.assertIsNone(чужой[0]["locked_by"])
		# Курс вне программ — пустой список, а не отсутствие ключа.
		self.assertTrue(all("programs" in курс for курс in участнику))

	def test_мои_курсы_и_программа_курса_знают_место(self):
		self.от_имени(self.ученик, student.enroll, course=self.первый)

		[мой] = [
			курс
			for курс in self.от_имени(self.ученик, student.list_my_courses)["data"]["courses"]
			if курс["id"] == self.первый
		]
		структура = self.от_имени(self.ученик, student.course_outline, course=self.первый)["data"]

		self.assertEqual(мой["programs"][0]["program"], self.программа.name)
		self.assertEqual(
			мой["programs"][0]["next"]["title"], frappe.db.get_value("LMS Course", self.второй, "title")
		)
		self.assertEqual(структура["programs"], мой["programs"])

	def test_программа_и_соседи_на_языке_запроса(self):
		"""Название программы — из её перевода, соседние курсы — из перевода карточки
		(learning-services#881); на русском — основные поля, имена не меняются."""
		frappe.db.set_value(
			"LMS Program",
			self.программа.name,
			"program_translations",
			json.dumps({"en": {"title": "Cross-team chain", "description": "Two courses"}}),
		)
		frappe.db.set_value(
			"LMS Course", self.первый, "course_translations", json.dumps({"en": {"title": "First steps"}})
		)
		frappe.db.set_value(
			"LMS Course", self.второй, "course_translations", json.dumps({"en": {"title": "Second steps"}})
		)
		русские = {
			"программа": self.программа.title,
			"первый": frappe.db.get_value("LMS Course", self.первый, "title"),
			"второй": frappe.db.get_value("LMS Course", self.второй, "title"),
		}
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		for язык, программа, первый, второй in (
			("en", "Cross-team chain", "First steps", "Second steps"),
			("ru", русские["программа"], русские["первый"], русские["второй"]),
		):
			with self.subTest(язык):
				frappe.local.lang = язык
				[у_второго] = self.от_имени(self.ученик, public.course_programs, course=self.второй)["data"][
					"programs"
				]
				[у_первого] = программы_курсов([self.первый], self.ученик)[self.первый]

				self.assertEqual(у_второго["program"], self.программа.name)
				self.assertEqual(у_второго["title"], программа)
				self.assertEqual(у_второго["previous"], {"id": self.первый, "title": первый})
				self.assertEqual(у_второго["locked_by"], {"id": self.первый, "title": первый})
				self.assertEqual(у_первого["next"], {"id": self.второй, "title": второй})

	def test_выборок_не_больше_от_числа_курсов(self):
		# Каталог и список курсов строятся одним вызовом: запрос на курс
		# сделал бы их N+1.
		frappe.set_user(self.ученик)
		self.addCleanup(frappe.set_user, "Administrator")
		программы_курсов([self.второй], self.ученик)
		# Второй курс заперт: и у одного, и у двух нужны все выборки — с
		# прогрессом предыдущего и названиями соседей.
		на_один, _ = сколько_запросов(lambda: программы_курсов([self.второй], self.ученик))
		на_два, _ = сколько_запросов(lambda: программы_курсов([self.первый, self.второй], self.ученик))

		self.assertEqual(на_один, на_два)
