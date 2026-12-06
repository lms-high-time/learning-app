# Copyright (c) 2026, NikoMusaev and Contributors
# See license.txt

import frappe
from frappe.tests import IntegrationTestCase

from lms_frappe_app.tests.sample_data import (
	добавить_в_организацию,
	создать_куратора,
	создать_курс,
	создать_менеджера,
	создать_организацию,
	создать_ученика,
)

DOCTYPE = "Agent Entry Check"


class IntegrationTestAgentEntryCheck(IntegrationTestCase):
	"""Итог входной проверки: один на ученика и курс, записанный не изменяется
	(learning-services#871)."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		суффикс = frappe.generate_hash(length=6)
		cls.курс = создать_курс(f"Входная проверка {суффикс}")
		cls.другой_курс = создать_курс(f"Входная проверка, другой {суффикс}")

	def setUp(self):
		self.ученик = создать_ученика(f"entry-check-{frappe.generate_hash(length=6)}@example.com")

	def итог(self, курс: str):
		return frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"student": self.ученик,
				"course": курс,
				"status": "done",
				"strands": [{"strand": "EC1", "level": "solid", "source": "asked"}],
			}
		).insert(ignore_permissions=True)

	def test_один_итог_на_ученика_и_курс(self):
		self.итог(self.курс)
		self.итог(self.другой_курс)
		with self.assertRaises((frappe.UniqueValidationError, frappe.DuplicateEntryError)):
			self.итог(self.курс)

	def test_итог_не_изменяется(self):
		итог = self.итог(self.курс)
		self.assertTrue(итог.recorded_at)
		итог.summary = "Другой итог"
		with self.assertRaises(frappe.ValidationError):
			итог.save(ignore_permissions=True)

	def test_итог_читает_только_платформа(self):
		"""Ни ученик, ни руководитель его команды, ни автор курса итог не читают. Модератор
		читает, но не правит."""
		суффикс = frappe.generate_hash(length=6)
		организация = создать_организацию(f"Входная проверка {суффикс}")
		добавить_в_организацию(self.ученик, организация)
		итог = self.итог(self.курс)
		for кто, пользователь in (
			("ученик", self.ученик),
			("руководитель", создать_менеджера(f"entry-check-mgr-{суффикс}@example.com", организация)),
			("автор", создать_куратора(f"entry-check-author-{суффикс}@example.com")),
		):
			with self.subTest(кто):
				self.assertFalse(frappe.has_permission(DOCTYPE, "read", doc=итог.name, user=пользователь))

		with self.subTest("модератор читает, но не правит"):
			модератор = создать_куратора(f"entry-check-moder-{суффикс}@example.com", роль="Moderator")
			self.assertTrue(frappe.has_permission(DOCTYPE, "read", doc=итог.name, user=модератор))
			self.assertFalse(frappe.has_permission(DOCTYPE, "write", doc=итог.name, user=модератор))
