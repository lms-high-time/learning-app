# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Схема документа курса из релиза (learning-services#500)."""

import json

import frappe
from frappe.tests import IntegrationTestCase

from lms_frappe_app.agent_learning.releases import document, projection

# Модулем, а не именами: класс тестов проекции в этом модуле прогнался бы второй раз.
from lms_frappe_app.agent_learning.releases import test_projection as проекция
from lms_frappe_app.api import student
from lms_frappe_app.tests.release_sample import пример_релиза, с_видом_документа
from lms_frappe_app.tests.sample_data import зачислить, создать_куратора, создать_ученика

СХЕМА = "Agent Course Artifact"


class IntegrationTestДокументИзРелиза(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.куратор = создать_куратора(f"rel-doc-{frappe.generate_hash(length=6)}@example.com")
		frappe.set_user(self.куратор)
		self.курс = проекция.курс_куратора(self.куратор)
		self.итог = projection.спроецировать(self.курс, пример_релиза(), проекция.ПУСТО, {})

	def спроецировать(self, релиз: dict, прежний: str | None = None):
		return document.спроецировать(
			self.курс, релиз["document"], релиз["lessons"], self.итог.уроки, прежний
		)

	def блоки(self) -> dict:
		имя = frappe.db.get_value(СХЕМА, {"course": self.курс, "slug": "notebook", "is_active": 1})
		return {б.block_key: б for б in frappe.get_doc(СХЕМА, имя).blocks}

	def test_разделы_становятся_блоками(self):
		ответ = self.спроецировать(пример_релиза())

		self.assertEqual(ответ, {"artifact": "notebook", "version": 1})
		схема = frappe.get_doc(СХЕМА, {"course": self.курс, "slug": "notebook", "is_active": 1})
		self.assertEqual((схема.title, схема.purpose), ("Тетрадь", "Зачем ученику тетрадь."))
		блоки = self.блоки()
		self.assertEqual(list(блоки), ["log", "rules"])
		разделы = {р["key"]: р for р in пример_релиза()["document"]["sections"]}
		for ключ, урок in (("log", "l-1"), ("rules", "l-2")):
			with self.subTest(ключ):
				блок = блоки[ключ]
				self.assertEqual(
					(блок.title, блок.description, блок.lesson, блок.rows),
					(
						разделы[ключ]["title"],
						разделы[ключ]["description"],
						self.итог.уроки[урок],
						разделы[ключ]["rows"],
					),
				)
				self.assertEqual(json.loads(блок.columns), разделы[ключ]["columns"])

	def test_тот_же_документ_та_же_версия(self):
		self.спроецировать(пример_релиза())

		self.assertEqual(
			self.спроецировать(пример_релиза(), "notebook"), {"artifact": "notebook", "version": 1}
		)
		self.assertEqual(frappe.db.count(СХЕМА, {"course": self.курс}), 1)

	def test_правка_колонки_новая_версия(self):
		self.спроецировать(пример_релиза())
		релиз = пример_релиза()
		релиз["document"]["sections"][0]["columns"][0]["title"] = "Тема встречи"

		self.assertEqual(self.спроецировать(релиз, "notebook"), {"artifact": "notebook", "version": 2})
		self.assertEqual(frappe.db.count(СХЕМА, {"course": self.курс, "is_active": 1}), 1)

	def test_правка_описания_раздела_новая_версия(self):
		self.спроецировать(пример_релиза())
		релиз = пример_релиза()
		релиз["document"]["sections"][1]["description"] = "Как решаем теперь."

		self.assertEqual(self.спроецировать(релиз, "notebook")["version"], 2)
		self.assertEqual(self.блоки()["rules"].description, "Как решаем теперь.")

	def test_вид_документа_доходит_до_схемы(self):
		"""Группы и короткие подписи — в колонках блока, цепочка — у блока,
		отметка «для себя» — у блока, «Коротко» — у схемы; тот же вид в новом релизе — та же версия
		(learning-services#940)."""
		релиз = с_видом_документа(пример_релиза())
		self.assertEqual(self.спроецировать(релиз)["version"], 1)

		журнал, правила = self.блоки()["log"], self.блоки()["rules"]
		разделы = релиз["document"]["sections"]
		self.assertEqual(json.loads(журнал.columns), разделы[0]["columns"])
		self.assertEqual((json.loads(журнал.chain), правила.chain), ({"who": "responsible"}, None))
		self.assertEqual((журнал.private, правила.private), (1, 0))
		summary = frappe.db.get_value(
			СХЕМА, {"course": self.курс, "slug": "notebook", "is_active": 1}, "summary"
		)
		self.assertEqual(json.loads(summary), релиз["document"]["summary"])
		self.assertEqual(self.спроецировать(с_видом_документа(пример_релиза()), "notebook")["version"], 1)

	def test_пробелы_вида_документа_срезаются_и_версию_не_плодят(self):
		"""Группа и подпись «Коротко» хранятся без пробелов по краям; тот же релиз
		ещё раз сверяется с ними в той же форме — версия та же."""

		def релиз_с_пробелами() -> dict:
			релиз = с_видом_документа(пример_релиза())
			релиз["document"]["sections"][0]["columns"][0]["group"] = "  Что обсудили  "
			релиз["document"]["summary"][0]["label"] = " Первая тема "
			return релиз

		self.assertEqual(self.спроецировать(релиз_с_пробелами())["version"], 1)
		self.assertEqual(json.loads(self.блоки()["log"].columns)[0]["group"], "Что обсудили")
		summary = frappe.db.get_value(
			СХЕМА, {"course": self.курс, "slug": "notebook", "is_active": 1}, "summary"
		)
		self.assertEqual(json.loads(summary)[0]["label"], "Первая тема")
		self.assertEqual(self.спроецировать(релиз_с_пробелами(), "notebook")["version"], 1)

	def test_правка_вида_документа_новая_версия(self):
		"""Релиз, в котором поменялись только «Коротко», цепочка или отметка «для себя», —
		новая версия схемы. Правки копятся: каждая — единственная разница с прошлой публикацией."""
		релиз = с_видом_документа(пример_релиза())
		self.спроецировать(релиз)
		for версия, (случай, правка) in enumerate(
			(
				("«Коротко»", lambda р: р["document"]["summary"].pop()),
				("цепочка", lambda р: р["document"]["sections"][0]["chain"].update(who="decision")),
				("«Коротко» снято", lambda р: р["document"].pop("summary")),
				("цепочка снята", lambda р: р["document"]["sections"][0].pop("chain")),
				("для себя снято", lambda р: р["document"]["sections"][0].pop("private")),
				("для себя", lambda р: р["document"]["sections"][0].update(private=True)),
			),
			start=2,
		):
			with self.subTest(случай):
				правка(релиз)
				self.assertEqual(self.спроецировать(релиз, "notebook")["version"], версия)

	def test_документ_ушёл_из_релиза(self):
		self.спроецировать(пример_релиза())
		релиз = пример_релиза()
		релиз["document"] = None

		self.assertIsNone(self.спроецировать(релиз, "notebook"))
		self.assertFalse(frappe.db.exists(СХЕМА, {"course": self.курс, "is_active": 1}))

	def test_ученик_пишет_в_раздел_по_ключу(self):
		self.спроецировать(пример_релиза())
		frappe.set_user("Administrator")
		ученик = создать_ученика(f"rel-doc-pupil-{frappe.generate_hash(length=6)}@example.com")
		зачислить(ученик, self.итог.уроки["l-1"])
		frappe.set_user(ученик)

		ответ = student.update_artifact(self.курс, "notebook", "log", rows=[{"topic": "Первая встреча"}])
		self.assertTrue(ответ["ok"], ответ)
		ответ = student.update_artifact(self.курс, "notebook", "rules", fields={"scope": "Бюджет"})
		self.assertTrue(ответ["ok"], ответ)
