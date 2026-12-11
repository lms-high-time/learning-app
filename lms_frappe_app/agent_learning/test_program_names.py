# Copyright (c) 2026, NikoMusaev and Contributors
# See license.txt

"""Имя новой программы — латиница с кодом, не название (learning-services#948)."""

import re
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase, UnitTestCase

from lms_frappe_app.agent_learning import program_names as имена

ФОРМА = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*-[a-z0-9]{4}$")


class ТестОсновы(UnitTestCase):
	def test_первые_слова_латиницей(self):
		self.assertEqual(имена.основа("Своя команда: нанять, ввести в работу, оценить"), "svoya-komanda")
		self.assertEqual(
			имена.основа("Операционное управление: от стыков к ритму"), "operatsionnoe-upravlenie"
		)

	def test_латиница_и_цифры_остаются(self):
		self.assertEqual(имена.основа("AI для команды 2027"), "ai-dlya")

	def test_длинная_основа_обрезается_без_дефиса_в_конце(self):
		основа = имена.основа("Сверхдлинноеназваниепрограммы второе")
		self.assertLessEqual(len(основа), имена.ДЛИНА_ОСНОВЫ)
		self.assertFalse(основа.endswith("-"))

	def test_без_букв_и_цифр(self):
		self.assertEqual(имена.основа("«—»"), имена.ОСНОВА_ПО_УМОЛЧАНИЮ)

	def test_код_без_похожих_символов(self):
		for _ in range(200):
			код = имена.код()
			self.assertEqual(len(код), имена.ДЛИНА_КОДА)
			self.assertFalse(set(код) & set("lo01"), код)


class ТестИмениПрограммы(IntegrationTestCase):
	def новая(self, название: str):
		программа = frappe.get_doc({"doctype": "LMS Program", "title": название}).insert(
			ignore_permissions=True
		)
		self.addCleanup(frappe.delete_doc, "LMS Program", программа.name, force=True, ignore_permissions=True)
		return программа

	def test_имя_латиницей_с_кодом_название_не_меняется(self):
		программа = self.новая("Своя команда: нанять, ввести в работу, оценить")

		self.assertRegex(программа.name, ФОРМА)
		self.assertTrue(программа.name.startswith("svoya-komanda-"))
		self.assertEqual(программа.title, "Своя команда: нанять, ввести в работу, оценить")
		# С правилом Learning `field:title` сохранение переписало бы название именем.
		программа.reload()
		программа.description = "Описание"
		программа.save(ignore_permissions=True)
		self.assertEqual(
			frappe.db.get_value("LMS Program", программа.name, "title"),
			"Своя команда: нанять, ввести в работу, оценить",
		)

	def test_правило_learning_снято(self):
		self.assertEqual(frappe.get_meta("LMS Program").autoname, "hash")

	def test_похожие_названия_не_занимают_имя_друг_у_друга(self):
		первая = self.новая("Своя команда: нанять")
		вторая = self.новая("Своя команда: оценить")

		self.assertNotEqual(первая.name, вторая.name)
		self.assertEqual(имена.основа(первая.title), имена.основа(вторая.title))

	def test_занятый_код_заменяется_новым(self):
		# Названия программ уникальны, поэтому второе — другое, с той же основой.
		первая = self.новая("Повтор: курс")
		занятый = первая.name.rsplit("-", 1)[1]
		with mock.patch.object(имена, "код", side_effect=[занятый, "zz99"]):
			вторая = self.новая("Повтор — курс")

		self.assertEqual(вторая.name, "povtor-kurs-zz99")
