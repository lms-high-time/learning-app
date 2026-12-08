# Copyright (c) 2026, NikoMusaev and Contributors
# See license.txt

"""Метод `publish_release`: граница прав и форма ответа (learning-services#500).

Поведение публикации проверяет `agent_learning/releases/test_service.py`;
здесь — что оно дошло до метода: кто может звать, что релиз принимается и
объектом, и строкой JSON, что отказ едет кодом контракта; инструкторы курса
по списку (learning-services#512), коммит источника (learning-services#514),
список курсов с релизом и открытие курса.
"""

import inspect
import json
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from lms_frappe_app.agent_learning import permissions
from lms_frappe_app.agent_learning.releases import service
from lms_frappe_app.api import authoring
from lms_frappe_app.tests.release_sample import пример_релиза
from lms_frappe_app.tests.sample_data import (
	создать_куратора,
	создать_менеджера,
	создать_организацию,
	создать_пользователя,
	создать_ученика,
)


class IntegrationTestPublishRelease(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		суффикс = frappe.generate_hash(length=6)
		self.куратор = создать_куратора(f"rel-api-{суффикс}@example.com")
		self.ученик = создать_ученика(f"rel-api-pupil-{суффикс}@example.com")
		self.ключ = f"api-{суффикс}"

	def test_ученику_и_руководителю_нельзя(self):
		организация = создать_организацию(f"Релиз {frappe.generate_hash(length=6)}")
		руководитель = создать_менеджера(
			f"rel-api-mgr-{frappe.generate_hash(length=6)}@example.com", организация
		)
		for кто in (self.ученик, руководитель):
			with self.subTest(кто=кто):
				frappe.set_user(кто)
				with self.assertRaises(frappe.PermissionError):
					authoring.publish_release(release=пример_релиза(self.ключ))
		self.assertFalse(frappe.db.exists("LMS Course", {"course_key": self.ключ}))

	def test_повторная_публикация_того_же_релиза(self):
		"""Строка JSON — то же, что объект; пустой `course` ищет курс по ключу."""
		frappe.set_user(self.куратор)
		первый = authoring.publish_release(release=пример_релиза(self.ключ))["data"]

		with self.subTest("строка JSON"):
			ответ = authoring.publish_release(
				release=json.dumps(пример_релиза(self.ключ), ensure_ascii=False)
			)

			self.assertTrue(ответ["data"]["unchanged"], ответ)

		with self.subTest("пустой course"):
			ответ = authoring.publish_release(release=пример_релиза(self.ключ), course="")

			self.assertEqual(ответ["data"]["course"], первый["course"])

	def test_знак_не_для_имени_в_названии_отказ_до_записи(self):
		"""`<` и `>` в названии главы или урока — отказ по контракту до первой
		записи, а не `NameError` Frappe посреди публикации."""
		frappe.set_user(self.куратор)
		релиз = пример_релиза(self.ключ)
		релиз["chapters"][0]["title"] = "Глава <b>"
		релиз["lessons"][0]["title"] = "Урок a > b"

		with (
			mock.patch.object(service, "_завести_курс") as завести,
			mock.patch.object(service.projection, "спроецировать") as спроецировать,
		):
			ответ = authoring.publish_release(release=релиз)

		self.assertEqual(ответ["error"]["code"], "release_inconsistent", ответ)
		self.assertEqual(
			[(п["code"], п["where"], п["chars"]) for п in ответ["error"]["problems"]],
			[
				("title_forbidden_chars", "chapters[ch-1].title", ["<", ">"]),
				("title_forbidden_chars", "lessons[l-1].title", [">"]),
			],
		)
		завести.assert_not_called()
		спроецировать.assert_not_called()
		self.assertFalse(frappe.db.exists("LMS Course", {"course_key": self.ключ}))

	def test_только_post(self):
		self.assertEqual(
			set(frappe.allowed_http_methods_for_whitelisted_func[authoring.publish_release]), {"POST"}
		)

	def test_курс_из_релиза_не_правится_мимо_релиза(self):
		"""Курс из релиза правится новым релизом: правка карточки мимо него — отказ."""
		frappe.set_user(self.куратор)
		курс = authoring.publish_release(release=пример_релиза(self.ключ))["data"]["course"]

		ответ = authoring.update_course(course=курс, title="Другое")

		self.assertEqual(ответ.get("error", {}).get("code"), "course_from_release", ответ)
		self.assertNotEqual(frappe.db.get_value("LMS Course", курс, "title"), "Другое")


class IntegrationTestИнструкторыРелиза(IntegrationTestCase):
	"""`publish_release(…, instructors)`: список заменяет инструкторов курса (learning-services#512)."""

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		суффикс = frappe.generate_hash(length=6)
		self.публикатор = создать_куратора(f"rel-pub-{суффикс}@example.com")
		self.первый = создать_куратора(f"rel-a-{суффикс}@example.com")
		self.второй = создать_куратора(f"rel-b-{суффикс}@example.com", роль="Moderator")
		self.ученик = создать_ученика(f"rel-pupil-{суффикс}@example.com")
		self.ключ = f"ins-{суффикс}"
		frappe.set_user(self.публикатор)

	def опубликовать(self, релиз: dict | None = None, **аргументы) -> dict:
		return authoring.publish_release(release=релиз or пример_релиза(self.ключ), **аргументы)

	def инструкторы(self, курс: str) -> list[str]:
		return frappe.get_all(
			"Course Instructor",
			filters={"parenttype": "LMS Course", "parent": курс},
			pluck="instructor",
			order_by="idx asc",
		)

	def другой_релиз(self) -> dict:
		релиз = пример_релиза(self.ключ)
		релиз["lessons"][0]["title"] = "Урок первый, второе издание"
		return релиз

	def test_без_списка_новый_курс_получает_публикатора(self):
		"""Список применяется и к неизменному релизу: инструкторы не входят в
		дайджест — смена кураторов без новой версии."""
		данные = self.опубликовать()["data"]
		курс = данные["course"]
		with self.subTest("без списка — публикатор"):
			self.assertEqual(данные["instructors"], [self.публикатор])
			self.assertEqual(self.инструкторы(курс), [self.публикатор])

		with self.subTest("список к неизменному релизу"):
			данные = self.опубликовать(instructors=[self.первый])["data"]

			self.assertTrue(данные["unchanged"])
			self.assertEqual((данные["version"], данные["instructors"]), (1, [self.первый]))
			self.assertEqual(self.инструкторы(курс), [self.первый])
			self.assertEqual(frappe.db.count("Agent Course Release", {"course": курс}), 1)

	def test_список_заменяет_набор_и_публикатор_не_добавляется(self):
		данные = self.опубликовать(instructors=[self.первый, self.второй.upper()])["data"]

		self.assertEqual(данные["instructors"], [self.первый, self.второй])
		self.assertEqual(self.инструкторы(данные["course"]), [self.первый, self.второй])

		данные = self.опубликовать(self.другой_релиз(), instructors=json.dumps([self.второй]))["data"]

		self.assertEqual((данные["version"], данные["instructors"]), (2, [self.второй]))

	def test_отказы_до_первой_записи_и_без_списка(self):
		"""Отказ по списку — до первой записи, и у нового курса, и у прежнего.
		Отключённая учётная запись курс не ведёт — даже с авторской ролью. Без
		списка инструкторы курса не трогаются."""
		отключённый = создать_куратора(f"rel-off-{frappe.generate_hash(length=6)}@example.com")
		frappe.db.set_value("User", отключённый, "enabled", 0)
		курс = self.опубликовать(instructors=[self.первый])["data"]["course"]
		for что, инструкторы, код, подробности in (
			("пустой список", [], "instructors_empty", {}),
			("пустой список строкой", "[]", "instructors_empty", {}),
			(
				"нет такого",
				[self.первый, "nobody-here@example.com"],
				"instructor_not_found",
				{"users": ["nobody-here@example.com"]},
			),
			("не автор", [self.второй, self.ученик], "instructor_not_author", {"users": [self.ученик]}),
			("отключённый", [self.первый, отключённый], "instructor_not_found", {"users": [отключённый]}),
		):
			for релиз in (self.другой_релиз(), пример_релиза(f"new-{self.ключ}")):
				with self.subTest(что, ключ=релиз["course"]["key"]):
					ответ = self.опубликовать(релиз, instructors=инструкторы)

					self.assertEqual(ответ.get("error", {}).get("code"), код, (инструкторы, ответ))
					self.assertEqual({к: ответ["error"][к] for к in подробности}, подробности)
		self.assertEqual(self.инструкторы(курс), [self.первый])
		self.assertEqual(frappe.db.count("Agent Course Release", {"course": курс}), 1)
		self.assertFalse(frappe.db.exists("LMS Course", {"course_key": f"new-{self.ключ}"}))

		with self.subTest("без списка инструкторы не трогаются"):
			данные = self.опубликовать(self.другой_релиз())["data"]

			self.assertEqual((данные["version"], данные["instructors"]), (2, [self.первый]))
			self.assertEqual(self.инструкторы(курс), [self.первый])

	def test_другой_куратор_переопубликует_курс(self):
		"""Уроки курса, опубликованного одним куратором, правит релиз другого:
		Learning даёт Course Creator запись `Course Lesson` только своих."""
		frappe.set_user(self.первый)
		курс = self.опубликовать()["data"]["course"]
		коллега = создать_куратора(f"rel-c-{frappe.generate_hash(length=6)}@example.com")
		frappe.set_user(коллега)

		данные = self.опубликовать(self.другой_релиз(), instructors=[self.первый])

		self.assertTrue(данные["ok"], данные)
		self.assertEqual(данные["data"]["lessons"]["updated"], ["l-1"])
		self.assertEqual(
			frappe.db.get_value("Course Lesson", {"course": курс, "title": "Урок первый, второе издание"}, "owner"),
			self.первый,
		)
		self.assertEqual(self.инструкторы(курс), [self.первый])

	def test_куратор_переопубликует_курс_администратора(self):
		frappe.set_user("Administrator")
		курс = self.опубликовать()["data"]["course"]
		frappe.set_user(self.первый)

		данные = self.опубликовать(self.другой_релиз())

		self.assertTrue(данные["ok"], данные)
		self.assertEqual((данные["data"]["version"], данные["data"]["lessons"]["updated"]), (2, ["l-1"]))
		self.assertEqual(
			frappe.db.get_value("Course Lesson", {"course": курс, "title": "Урок первый, второе издание"}, "owner"),
			"Administrator",
		)


class IntegrationTestКоммитРелиза(IntegrationTestCase):
	"""`publish_release(…, commit)`: коммит источника пишется в новую версию
	(learning-services#514)."""

	#: SHA-1 и SHA-256 — git знает оба формата хеша.
	КОММИТ = "0123456789abcdef0123456789abcdef01234567"
	ДРУГОЙ = "fedcba9876543210" * 4

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		суффикс = frappe.generate_hash(length=6)
		frappe.set_user(создать_куратора(f"rel-commit-{суффикс}@example.com"))
		self.ключ = f"commit-{суффикс}"

	def опубликовать(self, релиз: dict | None = None, **аргументы) -> dict:
		return authoring.publish_release(release=релиз or пример_релиза(self.ключ), **аргументы)

	def другой_релиз(self) -> dict:
		релиз = пример_релиза(self.ключ)
		релиз["lessons"][0]["title"] = "Урок первый, второе издание"
		return релиз

	def коммиты(self, курс: str) -> list[tuple[int, str | None]]:
		return [
			(р.version, р.source_commit)
			for р in frappe.get_all(
				"Agent Course Release",
				filters={"course": курс},
				fields=["version", "source_commit"],
				order_by="version asc",
			)
		]

	def test_коммит_пишется_в_новую_версию(self):
		"""Тот же релиз из другого коммита — `unchanged`: коммит в дайджест не
		входит, а запись версии неизменяема. Неверный коммит — отказ до первой
		записи, и у нового курса, и у прежнего; какой коммит неверен, проверяет
		`TestПараметрыАвтора` в `api/test_authoring.py`."""
		данные = self.опубликовать(commit=self.КОММИТ)["data"]
		курс = данные["course"]

		self.assertEqual((данные["version"], данные["commit"]), (1, self.КОММИТ))

		for коммит in (self.ДРУГОЙ, None):
			with self.subTest("unchanged", коммит=коммит):
				данные = self.опубликовать(commit=коммит)["data"]

				self.assertTrue(данные["unchanged"])
				self.assertEqual((данные["version"], данные["commit"]), (1, self.КОММИТ))
		self.assertEqual(self.коммиты(курс), [(1, self.КОММИТ)])

		for релиз in (self.другой_релиз(), пример_релиза(f"new-{self.ключ}")):
			with (
				self.subTest("неверный", ключ=релиз["course"]["key"]),
				mock.patch.object(service, "_разобрать") as разобрать,
			):
				ответ = self.опубликовать(релиз, commit=self.КОММИТ.upper())

				self.assertEqual(ответ.get("error", {}).get("code"), "invalid_commit", ответ)
				разобрать.assert_not_called()
		self.assertEqual(self.коммиты(курс), [(1, self.КОММИТ)])
		self.assertFalse(frappe.db.exists("LMS Course", {"course_key": f"new-{self.ключ}"}))

		данные = self.опубликовать(self.другой_релиз(), commit=self.ДРУГОЙ)["data"]

		self.assertEqual((данные["version"], данные["commit"]), (2, self.ДРУГОЙ))
		self.assertEqual(self.коммиты(данные["course"]), [(1, self.КОММИТ), (2, self.ДРУГОЙ)])
		история = authoring.course_releases(course=данные["course"])["data"]["releases"]
		self.assertEqual([(р["version"], р["commit"]) for р in история], [(2, self.ДРУГОЙ), (1, self.КОММИТ)])

	def test_без_параметра_коммита_нет(self):
		данные = self.опубликовать()["data"]

		self.assertIn("commit", данные)
		self.assertIsNone(данные["commit"])
		self.assertEqual(self.коммиты(данные["course"]), [(1, None)])
		[версия] = authoring.course_releases(course=данные["course"])["data"]["releases"]
		self.assertIsNone(версия["commit"])


class IntegrationTestКурсыИОткрытие(IntegrationTestCase):
	"""`list_courses` с релизом и `publish_course` курса из релиза."""

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		суффикс = frappe.generate_hash(length=6)
		self.куратор = создать_куратора(f"rel-list-{суффикс}@example.com")
		self.ключ = f"list-{суффикс}"
		frappe.set_user(self.куратор)

	def test_список_курсов_с_ключом_и_действующим_релизом(self):
		анонс = authoring.create_course(title="Анонс", summary="к")["data"]["id"]
		курс = authoring.publish_release(release=пример_релиза(self.ключ))["data"]["course"]
		релиз = пример_релиза(self.ключ)
		релиз["lessons"][0]["title"] = "Другой"
		authoring.publish_release(release=релиз)

		строки = {к["id"]: к for к in authoring.list_courses()["data"]["courses"]}

		self.assertEqual((строки[анонс]["course_key"], строки[анонс]["release"]), (None, None))
		self.assertEqual(строки[курс]["course_key"], self.ключ)
		self.assertEqual(строки[курс]["release"]["version"], 2)
		действующий = frappe.db.get_value("LMS Course", курс, "active_release")
		self.assertEqual(
			строки[курс]["release"]["published_at"],
			frappe.db.get_value("Agent Course Release", действующий, "published_at").isoformat(),
		)

	def test_курс_снимается_с_публикации_и_возвращается_обратно(self):
		"""Снятие — обратимая правка каталога: прогресс ученика переживает и
		снятие, и повторную публикацию."""
		курс = authoring.publish_release(release=пример_релиза(self.ключ))["data"]["course"]
		урок = frappe.db.get_value("Course Lesson", {"course": курс, "title": "Урок первый"})
		ученик = создать_ученика(f"reader-{frappe.generate_hash(length=6)}@example.com")
		self.assertTrue(authoring.publish_course(course=курс)["data"]["published"])
		frappe.get_doc(
			{
				"doctype": "LMS Course Progress",
				"lesson": урок,
				"member": ученик,
				"course": курс,
				"status": "Complete",
			}
		).insert(ignore_permissions=True)

		ответ = authoring.unpublish_course(course=курс)["data"]

		self.assertFalse(ответ["published"])
		self.assertFalse(frappe.db.get_value("LMS Course", курс, "published"))
		self.assertTrue(
			frappe.db.exists("LMS Course Progress", {"member": ученик, "lesson": урок}),
			"прогресс ученика пропал вместе с публикацией",
		)
		self.assertTrue(authoring.publish_course(course=курс)["data"]["published"])


class IntegrationTestReleasePublisher(IntegrationTestCase):
	"""Роль служебной учётки конвейера курсов: публикация и нужное ей чтение
	(learning-services#685)."""

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		суффикс = frappe.generate_hash(length=6)
		self.публикатор = создать_пользователя(f"rel-bot-{суффикс}@example.com", authoring.РОЛЬ_ПУБЛИКАТОРА)
		self.куратор = создать_куратора(f"rel-bot-cur-{суффикс}@example.com")
		self.второй_куратор = создать_куратора(f"rel-bot-cur2-{суффикс}@example.com")
		self.ключ = f"bot-{суффикс}"
		frappe.set_user(self.публикатор)

	def test_публикует_и_читает_нужное_публикации(self):
		"""Новый курс — только со списком инструкторов: сам публикатор курс не
		ведёт. Новая версия, повтор и чтение, которым конвейер сверяет версию."""
		with self.subTest("новый курс без списка — отказ до записи"):
			ответ = authoring.publish_release(release=пример_релиза(self.ключ))
			self.assertEqual(ответ.get("error", {}).get("code"), "instructors_empty", ответ)
			self.assertFalse(frappe.db.exists("LMS Course", {"course_key": self.ключ}))

		данные = authoring.publish_release(release=пример_релиза(self.ключ), instructors=[self.куратор])["data"]
		курс = данные["course"]
		self.assertEqual(данные["instructors"], [self.куратор])

		релиз = пример_релиза(self.ключ)
		релиз["lessons"][0]["title"] = "Урок первый, второе издание"
		self.assertEqual(authoring.publish_release(release=релиз)["data"]["version"], 2)
		self.assertTrue(authoring.publish_release(release=релиз)["data"]["unchanged"])
		self.assertEqual(
			frappe.db.get_value("Agent Course Release", {"course": курс, "version": 2}, "published_by"),
			self.публикатор,
		)

		with self.subTest("список к неизменному релизу"):
			данные = authoring.publish_release(release=релиз, instructors=[self.второй_куратор])["data"]
			self.assertTrue(данные["unchanged"])
			self.assertEqual(данные["instructors"], [self.второй_куратор])

		with self.subTest("неверный список — один отказ без имён"):
			for список in (["nobody-here@example.com"], [self.публикатор]):
				ответ = authoring.publish_release(release=релиз, instructors=список)
				self.assertEqual(ответ["error"]["code"], "instructor_not_found", ответ)
				self.assertNotIn("users", ответ["error"])

		курсы = authoring.list_courses()["data"]["courses"]
		self.assertIn(self.ключ, [к["course_key"] for к in курсы])
		версии = authoring.course_releases(course=курс)["data"]["releases"]
		self.assertEqual([в["version"] for в in версии], [2, 1])

	def test_домашки_эталоны_и_прохождения_закрыты(self):
		"""Публикатору закрыто то, что открывает авторская роль: домашки всех
		организаций, эталоны квиза, прохождения, правка курсов."""
		frappe.set_user("Administrator")
		курс = authoring.publish_release(release=пример_релиза(self.ключ), instructors=[self.куратор])["data"][
			"course"
		]
		frappe.set_user(self.публикатор)
		# Ворота: любой новый метод авторинга публикатору закрыт, пока его не
		# добавят к открытым явно.
		открытые = {
			"publish_release",
			"list_courses",
			"course_releases",
			"publish_competency_catalog",
			"competency_catalog",
			"set_program_translations",
			"set_category_translations",
			"set_course_cover",
		}
		методы = {
			имя: функция
			for имя, функция in vars(authoring).items()
			if callable(функция)
			and функция in frappe.whitelisted
			and getattr(функция, "__module__", None) == authoring.__name__
		}
		self.assertLessEqual(открытые, set(методы))
		for имя, функция in sorted(методы.items()):
			if имя in открытые:
				continue
			параметры = {
				п.name: курс
				for п in inspect.signature(функция).parameters.values()
				if п.default is inspect.Parameter.empty and п.kind is п.POSITIONAL_OR_KEYWORD
			}
			with self.subTest(имя), self.assertRaises(frappe.PermissionError):
				функция(**параметры)
		# Роль ученика Learning даёт каждому пользователю, публикатору тоже: из
		# сдач домашки ему видны только свои — то есть никаких.
		self.assertFalse(permissions.методист(self.публикатор))
		self.assertNotEqual(permissions.условие_сдачи(self.публикатор), "")
		for доктайп, право in (
			("LMS Course", "write"),
			("Agent Course Release", "read"),
			("Agent Lesson Homework", "read"),
		):
			with self.subTest(доктайп):
				self.assertFalse(frappe.has_permission(доктайп, право, user=self.публикатор))
