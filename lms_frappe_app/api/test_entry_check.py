# Copyright (c) 2026, NikoMusaev and Contributors
# See license.txt

"""Итог входной проверки по занятию: `record_entry_check` и отказ `entry_check_pending` методов
урока (learning-services#871). Правила итога — `agent_learning.test_entry_check`; здесь — проводка."""

import frappe
from frappe.tests import IntegrationTestCase

from lms_frappe_app.api import student
from lms_frappe_app.tests.release_sample import пример_релиза, с_входной_проверкой
from lms_frappe_app.tests.sample_data import (
	зачислить_на_курс,
	курс_из_релиза,
	политика_по_умолчанию,
	создать_ученика,
	урок_релиза,
)

ПРОВЕРКА = "Agent Entry Check"


def нить(ключ: str, **поля) -> dict:
	return {"strand": ключ, "level": "solid", "source": "asked", **поля}


class IntegrationTestEntryCheck(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		"""Курс с четырьмя нитями и курс без нитей; строки курсов тесты не меняют."""
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.курс, cls.релиз = курс_из_релиза(
			релиз=с_входной_проверкой(пример_релиза(f"entry-rec-{frappe.generate_hash(length=6)}"), ещё=2)
		)
		cls.без_нитей, _ = курс_из_релиза()

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		политика_по_умолчанию()
		self.ученик = создать_ученика(f"entry-rec-{frappe.generate_hash(length=6)}@example.com")
		for курс in (self.курс, self.без_нитей):
			зачислить_на_курс(self.ученик, курс)
		frappe.set_user(self.ученик)

	def данные(self, ответ: dict) -> dict:
		self.assertTrue(ответ["ok"], ответ)
		return ответ["data"]

	def отказ(self, ответ: dict, код: str) -> dict:
		self.assertFalse(ответ["ok"], ответ)
		self.assertEqual(ответ["error"]["code"], код, ответ)
		return ответ["error"]

	def занятие(self, ключ: str = "l-1", курс: str | None = None, **параметры) -> str:
		урок = урок_релиза(курс or self.курс, ключ)
		return self.данные(student.start_lesson(lesson=урок, frame=False, **параметры))["session"]

	def записать(self, занятие: str, status: str = "done", strands=None, **поля) -> dict:
		if strands is None:
			strands = [нить(к) for к in ("EC2", "EC1", "EC3", "EC4")]
		поля.setdefault("summary", "Знает основы, путает термины")
		return student.record_entry_check(занятие, status, strands, **поля)

	# --- record_entry_check ---

	def test_итог_записан_один_раз(self):
		занятие = self.занятие()
		данные = self.данные(
			self.записать(
				занятие,
				strands=[
					нить("EC2", level="weak", misconceptions=["M1"]),
					*[нить(к) for к in ("EC1", "EC3", "EC4")],
				],
			)
		)

		self.assertEqual(данные["status"], "done")
		self.assertEqual(
			[(с["strand"], с["level"]) for с in данные["strands"]][:2], [("EC2", "weak"), ("EC1", "solid")]
		)
		self.assertEqual(данные["next_step"]["kind"], "goal")
		запись = frappe.get_doc(ПРОВЕРКА, {"student": self.ученик, "course": self.курс})
		self.assertEqual(
			(запись.session, запись.release, запись.release_version, запись.web_chat, запись.summary),
			(
				занятие,
				self.релиз,
				frappe.db.get_value("Agent Course Release", self.релиз, "version"),
				0,
				"Знает основы, путает термины",
			),
		)
		self.assertEqual(frappe.parse_json(запись.strands[0].misconceptions), ["M1"])
		self.assertEqual(len(запись.strands), 4)

		self.отказ(self.записать(занятие), student.ПРОВЕРКА_ЗАПИСАНА)

	def test_отказы_до_записи(self):
		занятие = self.занятие()
		закрытое = self.занятие("l-1", self.без_нитей)
		frappe.db.set_value("Agent Learning Session", закрытое, "status", "Abandoned")
		случаи = {
			"не первый урок": (lambda: self.записать(self.занятие("l-2")), student.ПРОВЕРКА_НЕ_НУЖНА, None),
			"курс без нитей": (
				lambda: self.записать(self.занятие("l-1", self.без_нитей)),
				student.ПРОВЕРКА_НЕ_НУЖНА,
				None,
			),
			"закрытое занятие": (lambda: self.записать(закрытое), student.ЗАНЯТИЕ_ЗАКРЫТО, None),
			"итог не по нитям": (
				lambda: self.записать(занятие, strands=[нить("EC2")]),
				student.ПРОВЕРКА_НЕВЕРНА,
				"strands",
			),
			"done без summary": (
				lambda: self.записать(занятие, summary=" "),
				student.ПРОВЕРКА_НЕВЕРНА,
				"summary",
			),
			"длинная поправка": (
				lambda: self.записать(занятие, learner_correction="x" * 1001),
				student.ПРОВЕРКА_НЕВЕРНА,
				"learner_correction",
			),
		}
		for имя, (вызов, код, поле) in случаи.items():
			with self.subTest(имя):
				ошибка = self.отказ(вызов(), код)
				if поле:
					self.assertEqual(ошибка["field"], поле)
		self.assertFalse(frappe.db.exists(ПРОВЕРКА, {"student": self.ученик}))

	def test_веб_чат_и_отказ_ученика(self):
		"""Веб-чату выданы три нити из четырёх: четвёртую сервер дописывает `not_offered`. Отказ
		ученика записывается и с неполным списком."""
		занятие = self.занятие(channel="web")
		данные = self.данные(self.записать(занятие, "declined", [нить("EC1")], summary=""))

		self.assertEqual(
			[(с["strand"], с["level"], с["source"]) for с in данные["strands"]],
			[
				("EC2", "unchecked", "asked"),
				("EC1", "solid", "asked"),
				("EC3", "unchecked", "asked"),
				("EC4", "unchecked", "not_offered"),
			],
		)
		self.assertEqual(
			frappe.db.get_value(ПРОВЕРКА, {"student": self.ученик}, ["status", "web_chat"]), ("declined", 1)
		)

	# --- entry_check_pending ---

	def test_первый_урок_не_закрыть_без_итога(self):
		"""Методы урока отказывают, пока первый урок ждёт итога, и ничего не пишут; после итога —
		отказывают по своей причине."""
		занятие = self.занятие()
		методы = {
			"mark_goal": lambda: student.mark_goal(занятие, "term:T1", "done", "Назвал термин"),
			"request_quiz": lambda: student.request_quiz(занятие),
			"complete_lesson": lambda: student.complete_lesson(занятие),
		}
		for имя, вызов in методы.items():
			with self.subTest(имя):
				self.отказ(вызов(), student.ПРОВЕРКА_НЕ_ПРОВЕДЕНА)
		run = frappe.db.get_value("Agent Learning Session", занятие, "run")
		self.assertIsNone(frappe.db.get_value("Agent Lesson Run", run, "started_at"))

		self.данные(self.записать(занятие))
		for имя, код in (("request_quiz", "goals_open"), ("complete_lesson", "goals_open")):
			with self.subTest(f"{имя} после итога"):
				self.отказ(методы[имя](), код)
		self.данные(методы["mark_goal"]())

	def test_без_проверки_методы_не_отказывают(self):
		for имя, занятие in (
			("курс без нитей", self.занятие("l-1", self.без_нитей)),
			("не первый урок", self.занятие("l-2")),
		):
			with self.subTest(имя):
				self.данные(student.mark_goal(занятие, "term:T1", "done", "Назвал термин"))
