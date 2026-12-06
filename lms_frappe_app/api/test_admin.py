# Copyright (c) 2026, NikoMusaev and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from lms_frappe_app.agent_learning import release_quiz
from lms_frappe_app.agent_learning.releases import service as релизы
from lms_frappe_app.agent_learning.runs import service as прохождения
from lms_frappe_app.api import admin, authoring, student
from lms_frappe_app.tests.release_sample import пример_релиза, релиз_двух_целей, с_входной_проверкой
from lms_frappe_app.tests.sample_data import (
	раздел,
	схема_документа,
	добавить_в_организацию,
	зачислить,
	создать_домашку,
	создать_занятие,
	создать_куратора,
	создать_организацию,
	создать_ученика,
	создать_урок,
	зачислить_на_курс,
	курс_из_релиза,
	урок_релиза,
)


class IntegrationTestResetProgress(IntegrationTestCase):
	"""Сброс прогресса ученика по курсу из админки (learning-services#313)."""

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		суффикс = frappe.generate_hash(length=6)
		self.ученик = создать_ученика(f"reset-{суффикс}@example.com")
		self.урок = создать_урок(f"Урок {суффикс}")
		self.курс = зачислить(self.ученик, self.урок)
		схема_документа(self.курс, "summary", "Резюме", [раздел("goal", "Цель", lesson=self.урок)])

		# Ученик позанимался: занятие, попытка квиза, документ, заметки, репорт.
		frappe.set_user(self.ученик)
		self.занятие = создать_занятие(self.ученик, self.урок)
		student.update_artifact(self.курс, "summary", "goal", fields={"goal": "Открыть кофейню"})
		student.remember("observation", "pace", "Любит примеры", session=self.занятие)
		student.remember("fact", "role", "Владелец кофейни")
		frappe.set_user("Administrator")
		self.репорт = frappe.get_doc(
			{
				"doctype": "Agent Course Report",
				"session": self.занятие,
				"course": self.курс,
				"lesson": self.урок,
				"kind": "Stuck",
				"text": "Непонятен пример",
			}
		).insert(ignore_permissions=True).name
		# Открытая попытка квиза по занятию. Попытку, заведённую квизом урока из
		# релиза, сбрасывает класс курса из релиза ниже.
		self.попытка = frappe.get_doc(
			{
				"doctype": "Agent Quiz Attempt",
				"session": self.занятие,
				"student": self.ученик,
				"lesson": self.урок,
				"course": self.курс,
				"attempt_number": 1,
				"status": "In Progress",
			}
		).insert(ignore_permissions=True).name

	def запись(self) -> str:
		return frappe.db.get_value("LMS Enrollment", {"member": self.ученик, "course": self.курс})

	def сбросить(self, кто: str = "Administrator") -> dict:
		frappe.set_user(кто)
		try:
			return admin.reset_student_progress(self.запись())
		finally:
			frappe.set_user("Administrator")

	def test_сброс_архивирует_прогресс_и_снимает_запись(self):
		"""Занятия, попытки, документ и заметки — в архив; запись на курс снята;
		ответы на репорты ученик видит и после сброса; след сброса — в карточке."""
		итог = self.сбросить()["data"]

		self.assertEqual(
			(итог["sessions_archived"], итог["attempts_archived"], итог["artifacts_archived"], итог["notes_archived"]),
			(1, 1, 1, 1),
		)
		занятие = frappe.db.get_value(
			"Agent Learning Session", self.занятие, ["student", "archived_student", "status"], as_dict=True
		)
		self.assertIsNone(занятие.student)
		self.assertEqual(занятие.archived_student, self.ученик)
		self.assertEqual(занятие.status, "Abandoned", "открытое занятие закрыто, а не брошено задачей")
		попытка = frappe.db.get_value(
			"Agent Quiz Attempt", self.попытка, ["student", "archived_student", "status"], as_dict=True
		)
		self.assertEqual((попытка.student, попытка.archived_student, попытка.status), (None, self.ученик, "Abandoned"))
		self.assertTrue(
			frappe.db.exists("Agent Student Note", {"student": self.ученик, "note_key": "role"}),
			"факт без курса — не прогресс по курсу",
		)
		self.assertIsNone(self.запись())
		self.assertTrue(
			frappe.db.exists(
				"Comment",
				{"reference_doctype": "User", "reference_name": self.ученик, "comment_type": "Info"},
			)
		)

		frappe.set_user(self.ученик)
		self.assertNotIn(self.курс, [к["id"] for к in student.list_my_courses()["data"]["courses"]])
		self.assertIn(self.репорт, [р["id"] for р in student.my_reports()["data"]["reports"]])

	def test_журнал_вопросов_квиза_уходит_в_архив(self):
		"""В событиях квиза — слова ученика: сброс уносит их в архив вместе с
		попыткой, в том числе события без записанного курса (learning-services#510)."""
		def событие(**поля) -> str:
			return frappe.get_doc(
				{
					"doctype": "Agent Quiz Event",
					"kind": "Answer Submitted",
					"attempt": self.попытка,
					"student": self.ученик,
					"student_words": "мой ответ своими словами",
					**поля,
				}
			).insert(ignore_permissions=True).name

		по_курсу = событие(course=self.курс)
		без_курса = событие()
		сосед = создать_ученика(f"reset-n-{frappe.generate_hash(length=6)}@example.com")
		чужое = событие(course=self.курс, student=сосед)

		итог = self.сбросить()["data"]

		self.assertEqual(итог["quiz_events_archived"], 2)
		self.assertEqual(
			frappe.db.get_value("Agent Quiz Event", чужое, "student"), сосед, "чужое событие не тронуто"
		)
		for имя in (по_курсу, без_курса):
			запись = frappe.db.get_value(
				"Agent Quiz Event", имя, ["student", "archived_student", "archived_at"], as_dict=True
			)
			self.assertIsNone(запись.student, имя)
			self.assertEqual(запись.archived_student, self.ученик)
			self.assertIsNotNone(запись.archived_at)

	def test_патч_уносит_в_архив_события_прежних_сбросов(self):
		"""Сброшенные до правки: попытка в архиве, событие — с учеником."""
		from lms_frappe_app.patches.v0_1 import archive_reset_quiz_events

		событие = frappe.get_doc(
			{
				"doctype": "Agent Quiz Event",
				"kind": "Answer Submitted",
				"attempt": self.попытка,
				"student": self.ученик,
				"student_words": "мой ответ",
			}
		).insert(ignore_permissions=True).name
		момент = frappe.utils.now_datetime()
		frappe.db.set_value(
			"Agent Quiz Attempt",
			self.попытка,
			{"student": None, "archived_student": self.ученик, "archived_at": момент},
			update_modified=False,
		)

		archive_reset_quiz_events.execute()
		archive_reset_quiz_events.execute()

		запись = frappe.db.get_value(
			"Agent Quiz Event", событие, ["student", "archived_student", "archived_at"], as_dict=True
		)
		self.assertIsNone(запись.student)
		self.assertEqual(запись.archived_student, self.ученик)
		self.assertIsNotNone(запись.archived_at)

	def test_сдачи_домашки_уходят_в_архив(self):
		"""Повторное прохождение начинается с чистого листа (learning-services#439)."""
		создать_домашку(self.урок)
		frappe.set_user(self.ученик)
		сдача = student.submit_homework(lesson=self.урок, answer="Сделал")["data"]["submission"]["id"]
		итог = self.сбросить()["data"]

		self.assertEqual(итог["homework_archived"], 1)
		запись = frappe.db.get_value(
			"Agent Homework Submission", сдача, ["member", "archived_student", "archived_at"], as_dict=True
		)
		self.assertIsNone(запись.member)
		self.assertEqual(запись.archived_student, self.ученик)
		self.assertIsNotNone(запись.archived_at)

		зачислить(self.ученик, self.урок)
		frappe.set_user(self.ученик)
		self.assertIsNone(student.homework(lesson=self.урок)["data"]["submission"])
		заново = student.submit_homework(lesson=self.урок, answer="Сделал заново")["data"]["submission"]
		self.assertNotEqual(заново["id"], сдача)
		self.assertEqual(заново["version"], 1)

	def test_по_назначению_организации_запись_выдаётся_заново(self):
		организация = создать_организацию(f"Компания {frappe.generate_hash(length=6)}")
		добавить_в_организацию(self.ученик, организация)
		frappe.get_doc(
			{
				"doctype": "Course Allocation",
				"organization": организация,
				"course": self.курс,
				"mandatory": 1,
			}
		).insert(ignore_permissions=True)
		прежняя = self.запись()

		итог = self.сбросить()["data"]

		self.assertTrue(итог["enrolled_again"])
		self.assertIsNotNone(self.запись())
		self.assertNotEqual(self.запись(), прежняя, "запись новая, без прежнего прогресса")

	def test_сбросить_может_только_преподаватель_курса(self):
		"""Ученик и чужой куратор получают ошибку прав и ничего не трогают;
		несуществующая запись — отказ кодом; преподаватель курса сбрасывает."""
		чужой = создать_куратора(f"cc-{frappe.generate_hash(length=6)}@example.com")
		преподаватель = создать_куратора(f"in-{frappe.generate_hash(length=6)}@example.com")
		курс = frappe.get_doc("LMS Course", self.курс)
		курс.append("instructors", {"instructor": преподаватель})
		курс.save(ignore_permissions=True)

		for кто in (self.ученик, чужой):
			with self.subTest(кто=кто), self.assertRaises(frappe.PermissionError):
				self.сбросить(кто)
		self.assertIsNotNone(self.запись(), "после отказа ничего не тронуто")

		with self.subTest("несуществующая запись"):
			ответ = admin.reset_student_progress("нет-такой")
			self.assertFalse(ответ["ok"])
			self.assertEqual(ответ["error"]["code"], admin.ЗАПИСЬ_НЕ_НАЙДЕНА)

		with self.subTest("преподаватель курса"):
			self.assertTrue(self.сбросить(преподаватель)["ok"])


class IntegrationTestResetProgressRelease(IntegrationTestCase):
	"""Сброс по курсу из релиза: прохождения уроков — в архив (learning-services#504)."""

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Administrator")
		суффикс = frappe.generate_hash(length=6)
		self.ученик = создать_ученика(f"reset-run-{суффикс}@example.com")
		self.ключ = f"reset-{суффикс}"
		self.курс = релизы.опубликовать(релиз_двух_целей(self.ключ), None, "Administrator")["course"]
		self.run = прохождения.прохождение(self.ученик, self.курс, "l-1")
		зачислить(self.ученик, self.run.lesson)
		прохождения.отметить(self.run.name, "term:T1", "done", "Ученик объяснил сам")
		self.попытка = release_quiz.начать(self.run, создать_занятие(self.ученик, self.run.lesson))["attempt"]

	def сбросить(self) -> dict:
		запись = frappe.db.get_value("LMS Enrollment", {"member": self.ученик, "course": self.курс})
		return admin.reset_student_progress(запись)["data"]

	def test_прохождение_в_архив_и_урок_проходится_заново(self):
		"""Прохождение и попытка по релизу уходят в архив. Архивное прохождение
		не мешает новому и не идёт в счёт глав и сверки."""
		прежний_релиз = self.run.release
		итог = self.сбросить()

		self.assertEqual((итог["runs_archived"], итог["attempts_archived"]), (1, 1))
		run = frappe.db.get_value(
			"Agent Lesson Run", self.run.name, ["student", "archived_student", "archived_at"], as_dict=True
		)
		self.assertIsNone(run.student)
		self.assertEqual(run.archived_student, self.ученик)
		self.assertIsNotNone(run.archived_at)
		self.assertEqual(
			frappe.db.get_value("Agent Quiz Attempt", self.попытка, ["student", "status"]),
			(None, "Abandoned"),
		)

		зачислить(self.ученик, self.run.lesson)
		заново = прохождения.прохождение(self.ученик, self.курс, "l-1")

		self.assertNotEqual(заново.name, self.run.name)
		self.assertEqual((заново.status, заново.started_at), ("not_started", None))
		self.assertEqual({п.status for п in заново.goals}, {"open"})
		[глава] = прохождения.главы(self.ученик, self.курс)
		self.assertEqual((глава["status"], глава["lessons_started"]), ("not_started", 0))

		второй = релиз_двух_целей(self.ключ)
		второй["lessons"][0]["objectives"][0]["goals"][0]["title"] = "Термин «другой пример»"
		with patch.object(frappe, "enqueue"):
			релизы.опубликовать(второй, None, "Administrator")
		self.assertEqual(прохождения.сверить_курс(self.курс), 1, "сверено только живое прохождение")
		self.assertEqual(frappe.db.get_value("Agent Lesson Run", self.run.name, "release"), прежний_релиз)

	def test_итог_входной_проверки_в_архив_и_проверка_заново(self):
		"""Итог входной проверки — в архив; курс начинается заново, и старт снова ждёт итога
		(learning-services#871)."""
		курс, _ = курс_из_релиза(
			релиз=с_входной_проверкой(пример_релиза(f"reset-ec-{frappe.generate_hash(length=6)}"))
		)
		урок = урок_релиза(курс, "l-1")
		зачислить_на_курс(self.ученик, курс)
		frappe.set_user(self.ученик)
		занятие = student.start_lesson(lesson=урок)["data"]["session"]
		self.assertTrue(student.record_entry_check(занятие, "declined")["ok"])
		frappe.set_user("Administrator")

		запись = frappe.db.get_value("LMS Enrollment", {"member": self.ученик, "course": курс})
		self.assertEqual(admin.reset_student_progress(запись)["data"]["entry_checks_archived"], 1)
		итог = frappe.db.get_value(
			"Agent Entry Check", {"archived_student": self.ученик, "course": курс}, ["student", "archived_at"]
		)
		self.assertIsNotNone(итог)
		self.assertIsNone(итог[0])
		self.assertIsNotNone(итог[1])
		self.assertEqual(authoring.entry_check_summary(course=курс)["data"]["records"], 0, "архив не считается")

		зачислить_на_курс(self.ученик, курс)
		frappe.set_user(self.ученик)
		старт = student.start_lesson(lesson=урок)["data"]
		self.assertEqual(старт["entry_check"]["status"], "pending")
		# Архивный итог уникальный индекс не занимает: у него ученик NULL.
		self.assertTrue(student.record_entry_check(старт["session"], "declined")["ok"])
		self.assertEqual(frappe.db.count("Agent Entry Check", {"course": курс}), 2)

	def test_после_записи_заново_занятие_первое_и_попытки_полные(self):
		frappe.set_user(self.ученик)
		до = student.start_lesson(lesson=self.run.lesson)["data"]
		frappe.set_user("Administrator")
		self.сбросить()
		зачислить(self.ученик, self.run.lesson)

		frappe.set_user(self.ученик)
		урок = student.start_lesson(lesson=self.run.lesson)["data"]

		self.assertNotEqual(урок["session"], до["session"])
		self.assertEqual(урок["start"]["opening"], "first_in_course")
		self.assertEqual(урок["history"]["lessons"], [])
		self.assertEqual({п["status"] for ц in урок["lesson_map"] for п in ц["goals"]}, {"open"})
		if до["quiz"]["attempts_left"] is not None:
			self.assertGreater(урок["quiz"]["attempts_left"], до["quiz"]["attempts_left"])
