# Copyright (c) 2026, NikoMusaev and Contributors
# See license.txt

"""Итог входной проверки по занятию: `record_entry_check` и отказ `entry_check_pending` методов
урока до начала курса (learning-services#871). Правила итога — `agent_learning.test_entry_check`; здесь — проводка."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import now_datetime

from lms_frappe_app.agent_learning import entry_check
from lms_frappe_app.agent_learning.runs import service as прохождения
from lms_frappe_app.api import authoring, student
from lms_frappe_app.tests.release_sample import пример_релиза, с_входной_проверкой
from lms_frappe_app.tests.sample_data import (
	зачислить_на_курс,
	курс_из_релиза,
	политика_по_умолчанию,
	создать_куратора,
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
		случаи = {
			"курс без нитей": (
				lambda: self.записать(self.занятие("l-1", self.без_нитей)),
				student.ПРОВЕРКА_НЕ_НУЖНА,
				None,
			),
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
				if поле == "strands":
					self.assertEqual(ошибка["strands"], ["EC2", "EC1", "EC3", "EC4"])
		with self.subTest("курс начат"):
			run = прохождения.прохождение(self.ученик, self.курс, "l-2")
			прохождения.отметить(run.name, "term:T1", "done", "Назвал термин")
			self.отказ(self.записать(занятие), student.ПРОВЕРКА_НЕ_НУЖНА)
		self.assertFalse(frappe.db.exists(ПРОВЕРКА, {"student": self.ученик}))

	def test_гонка_записи_итога(self):
		"""Гонку MariaDB стенда в тесте не вызвать — одна транзакция: заглушка записи отдаёт её так,
		как база отдала бы второму из двух вызовов разом. Откат подменён: настоящий снял бы данные
		теста. Сообщение Frappe «must be unique» в ответ не уходит."""

		def дубль(*args, **kwargs):
			frappe.msgprint("Student must be unique")
			raise frappe.UniqueValidationError("1062")

		занятие = self.занятие()
		for имя, исход, код in (
			("взаимоблокировка", frappe.QueryDeadlockError("1020"), "busy"),
			("дубль", дубль, student.ПРОВЕРКА_ЗАПИСАНА),
		):
			with self.subTest(имя):
				сообщений = len(frappe.local.message_log)
				with (
					patch.object(entry_check, "записать", side_effect=исход),
					patch.object(frappe.db, "rollback") as откат,
				):
					self.отказ(self.записать(занятие), код)
				откат.assert_called_once()
				self.assertEqual(len(frappe.local.message_log), сообщений)
				self.assertFalse(frappe.db.exists(ПРОВЕРКА, {"student": self.ученик}))

	def test_веб_чат_и_отказ_ученика(self):
		"""Курс начат со второго урока в веб-чате: итог принимается по его занятию. Веб-чату выданы
		три нити из четырёх: четвёртую сервер дописывает `not_offered`. Отказ ученика записывается
		и с неполным списком."""
		занятие = self.занятие("l-2", channel="web")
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

	def test_курс_не_начать_без_итога(self):
		"""Методы любого урока отказывают, пока начало курса ждёт итога, и ничего не пишут: курс не
		начать и со второго урока. После итога — отказывают по своей причине."""
		занятие = self.занятие()
		второе = self.занятие("l-2")

		def методы(занятие: str) -> dict:
			return {
				"mark_goal": lambda: student.mark_goal(занятие, "term:T1", "done", "Назвал термин"),
				"request_quiz": lambda: student.request_quiz(занятие),
				"complete_lesson": lambda: student.complete_lesson(занятие),
			}

		for ключ, з in (("l-1", занятие), ("l-2", второе)):
			for имя, вызов in методы(з).items():
				with self.subTest(f"{имя} {ключ}"):
					self.отказ(вызов(), student.ПРОВЕРКА_НЕ_ПРОВЕДЕНА)
		self.assertFalse(
			frappe.db.exists("Agent Lesson Run", {"student": self.ученик, "started_at": ("is", "set")})
		)
		методы = методы(занятие)

		self.данные(self.записать(занятие))
		for имя, код in (("request_quiz", "goals_open"), ("complete_lesson", "goals_open")):
			with self.subTest(f"{имя} после итога"):
				self.отказ(методы[имя](), код)
		self.данные(методы["mark_goal"]())

	def test_без_проверки_методы_не_отказывают(self):
		"""Курс без нитей и курс, пройденный до нитей урок без отметок: проверки нет."""
		run = прохождения.прохождение(self.ученик, self.курс, "l-3")
		run.db_set({"status": прохождения.ПРОЙДЕН, "passed_at": now_datetime()})
		for имя, занятие in (
			("курс без нитей", self.занятие("l-1", self.без_нитей)),
			("урок курса пройден без отметок", self.занятие("l-1")),
		):
			with self.subTest(имя):
				self.данные(student.mark_goal(занятие, "term:T1", "done", "Назвал термин"))


class IntegrationTestEntryCheckSummary(IntegrationTestCase):
	"""Авторская сводка входных проверок (learning-services#871): только счёт; правила счёта —
	`entry_check.сводка`."""

	def test_сводка_без_учеников(self):
		frappe.set_user("Administrator")
		self.addCleanup(frappe.set_user, "Administrator")
		политика_по_умолчанию()
		курс, _ = курс_из_релиза(
			релиз=с_входной_проверкой(пример_релиза(f"entry-sum-{frappe.generate_hash(length=6)}"))
		)
		ученики = []
		for номер, (статус, нити) in enumerate(
			(
				(
					"done",
					[нить("EC2", level="weak", note="Тайная заметка", misconceptions=["M1"]), нить("EC1")],
				),
				("declined", []),
			)
		):
			frappe.set_user("Administrator")
			ученик = создать_ученика(f"entry-sum-{номер}-{frappe.generate_hash(length=6)}@example.com")
			ученики.append(ученик)
			зачислить_на_курс(ученик, курс)
			frappe.set_user(ученик)
			занятие = student.start_lesson(lesson=урок_релиза(курс, "l-1"))["data"]["session"]
			ответ = student.record_entry_check(занятие, статус, нити, summary="Итог ученика")
			self.assertTrue(ответ["ok"], ответ)
		frappe.set_user("Administrator")

		сводка = authoring.entry_check_summary(course=курс)
		self.assertTrue(сводка["ok"], сводка)
		данные = сводка["data"]
		self.assertEqual((данные["course"], данные["records"], данные["declined"]), (курс, 2, 1))
		self.assertEqual(
			[(н["key"], н["solid"], н["weak"], н["unchecked"]) for н in данные["strands"]],
			[("EC2", 0, 1, 1), ("EC1", 1, 0, 1)],
		)
		self.assertEqual(данные["strands"][0]["misconceptions"], [{"key": "M1", "count": 1}])
		текст = frappe.as_json(данные)
		for лишнее in (*ученики, "Тайная заметка", "Итог ученика"):
			self.assertNotIn(лишнее, текст)

		frappe.set_user(создать_куратора(f"entry-sum-author-{frappe.generate_hash(length=6)}@example.com"))
		with self.assertRaises(frappe.PermissionError):
			authoring.entry_check_summary(course=курс)
