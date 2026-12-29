# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Курс из релиза правит только публикация (learning-services#500, #512, #526).

Поля релиза у `LMS Course`, порядок глав курса, хуки `validate` и `on_trash`
у `Course Chapter` и `Course Lesson`, вставка и удаление строк оглавления, переименование;
домашки и схема документа курса и права Course Creator на них.
Пути — те, которыми ходят Desk и Learning: `frappe.client`, `frappe.delete_doc`,
`delete_documents`.
"""

import json
from unittest.mock import patch

import frappe
from frappe.client import delete as удалить_из_desk
from frappe.client import insert as вставить_из_desk
from frappe.client import rename_doc, set_value
from frappe.client import save as сохранить_из_desk
from frappe.tests import IntegrationTestCase
from lms.lms.api import delete_documents

from lms_frappe_app.agent_learning.doctype.agent_course_release.test_agent_course_release import (
	вставить_релиз,
)
from lms_frappe_app.agent_learning.errors import КУРС_ИЗ_РЕЛИЗА, Отказ
from lms_frappe_app.agent_learning.releases import service
from lms_frappe_app.agent_learning.releases.course_guard import ДОКУМЕНТ, ПЕРЕВОД_АВТОРА
from lms_frappe_app.tests.release_sample import пример_релиза
from lms_frappe_app.tests.sample_data import (
	курс_из_релиза,
	создать_домашку,
	создать_куратора,
	создать_курс,
	создать_урок,
	раздел,
	схема_документа,
	урок_релиза,
)

ДОМАШКА = "Agent Lesson Homework"
БЛОК_СХЕМЫ = "Agent Artifact Block"
БЛОК = раздел("notes", "Заметки")


def права_из_файла(тест, *doctypes: str) -> None:
	"""Права доктайпов на время теста — из их файлов `.json`, а не из базы сайта.

	`Why:` права в базе меняет только `migrate`, а тест проверяет права, с
	которыми доктайп уходит в приложение. Подменяется список прав в объекте
	меты доктайпа — он общий для всего процесса тестов, поэтому подмена
	снимается в конце теста вместе с кэшем прав ролей. Права в базе сайта она
	не меняет. На свежем сайте права совпадают с файлом.

	Подмену ставит обёртка `frappe.get_meta` на каждый объект меты, который та
	отдаёт. `Why:` мету держит `client_cache` процесса, и объект может смениться
	посреди теста: запись ключа в redis любым процессом сбрасывает местную
	копию, и следующий `get_meta` отдаёт новый объект с правами из базы.
	"""
	права = {}
	for doctype in doctypes:
		имя = frappe.scrub(doctype)
		путь = frappe.get_app_path("lms_frappe_app", "agent_learning", "doctype", имя, f"{имя}.json")
		with open(путь) as файл:
			права[doctype] = [frappe._dict(право) for право in json.load(файл)["permissions"]]
	исходная = frappe.get_meta
	подменённые = []

	def get_meta(doctype, cached=True):
		мета = исходная(doctype, cached=cached)
		свои = права.get(мета.name)
		if свои is not None and мета.permissions is not свои:
			подменённые.append((мета, мета.permissions))
			мета.permissions = свои
		return мета

	def снять() -> None:
		for мета, прежние in reversed(подменённые):
			мета.permissions = прежние
		frappe.local.role_permissions = {}

	заплатка = patch.object(frappe, "get_meta", get_meta)
	заплатка.start()
	тест.addCleanup(снять)
	тест.addCleanup(заплатка.stop)
	frappe.local.role_permissions = {}


class IntegrationTestПоляРелизаУКурса(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Administrator")

	def test_ключ_курса_из_релиза_правкой_не_меняется(self):
		# Куратор публикует курс — и становится его преподавателем: Learning даёт ему править курс.
		куратор = создать_куратора(f"rel-guard-{frappe.generate_hash(length=6)}@example.com")
		frappe.set_user(куратор)
		ответ = service.опубликовать(пример_релиза(f"guard-{frappe.generate_hash(length=6)}"), None, куратор)
		курс = frappe.get_doc("LMS Course", ответ["course"])
		курс.course_key = "other-key"
		with self.assertRaises(frappe.ValidationError):
			курс.save()
		курс.reload()
		курс.short_introduction = "Правка карточки в desk"
		курс.save()

	def test_переводы_карточки_правят_релиз_и_автор(self):
		"""Переводы карточки (learning-services#738) обычным сохранением не меняются
		и у курса без релиза: пишут их публикация и авторские методы с флагом."""
		курс = frappe.get_doc("LMS Course", создать_курс(f"Переводы {frappe.generate_hash(length=6)}"))
		курс.course_translations = json.dumps({"en": {"title": "Desk"}})
		with self.assertRaisesRegex(frappe.ValidationError, "Переводы карточки"):
			курс.save()
		курс.reload()
		курс.course_translations = json.dumps({"en": {"title": "Desk"}})
		курс.flags[ПЕРЕВОД_АВТОРА] = True
		курс.save()
		self.assertEqual(
			json.loads(frappe.db.get_value("LMS Course", курс.name, "course_translations")),
			{"en": {"title": "Desk"}},
		)

	def test_действующий_релиз_только_свой(self):
		свой = создать_курс(f"Правила {frappe.generate_hash(length=6)}")
		чужой = вставить_релиз(создать_курс(f"Чужой {frappe.generate_hash(length=6)}"))
		курс = frappe.get_doc("LMS Course", свой)
		курс.active_release = чужой
		курс.flags.from_release = True
		with self.assertRaisesRegex(frappe.ValidationError, "релиз другого курса"):
			курс.save()

		курс = frappe.get_doc("LMS Course", свой)
		курс.active_release = f"REL-нет-{frappe.generate_hash(length=6)}"
		курс.flags.from_release = True
		# Обычную правку остановит ещё проверка Link; хук держит и путь мимо неё.
		курс.flags.ignore_links = True
		with self.assertRaisesRegex(frappe.ValidationError, "Такого релиза нет"):
			курс.save()


class IntegrationTestСтруктураКурсаИзРелиза(IntegrationTestCase):
	"""Desk и любой путь мимо публикации: главы, уроки и порядок глав курса из релиза.

	Курс из релиза общий на класс: тесты его только читают и получают отказы.
	Тест, которому правка курса из релиза проходит, публикует свой (`свой_курс`).
	Курс без релиза тесты правят — его заводит `setUp`.
	"""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.addClassCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Administrator")
		cls.курс, cls.урок, cls.глава = cls.свой_курс()

	@staticmethod
	def свой_курс(ключ: str | None = None) -> tuple[str, str, str]:
		"""Курс из релиза: (курс, урок `l-1`, его глава)."""
		курс, _ = курс_из_релиза(релиз=пример_релиза(ключ or f"guard-{frappe.generate_hash(length=6)}"))
		урок = урок_релиза(курс, "l-1")
		return курс, урок, frappe.db.get_value("Course Lesson", урок, "chapter")

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Administrator")
		self.свободный_урок = создать_урок(f"Без релиза {frappe.generate_hash(length=6)}")
		self.свободная_глава, self.свободный_курс = frappe.db.get_value(
			"Course Lesson", self.свободный_урок, ["chapter", "course"]
		)

	def сделать_преподавателем(self, пользователь: str, *курсы: str):
		"""Вписывает в карточки курсов. `Why:` с 2.69 Learning сам не пускает к
		чужому курсу, и без этого до нашего правила дело не дошло бы."""
		for курс in курсы:
			frappe.get_doc(
				{
					"doctype": "Course Instructor",
					"parent": курс,
					"parenttype": "LMS Course",
					"parentfield": "instructors",
					"instructor": пользователь,
				}
			).db_insert()
			frappe.clear_document_cache("LMS Course", курс)

	def отказ(self, действие):
		with self.assertRaises(Отказ) as пойман:
			действие()
		self.assertEqual(пойман.exception.код, КУРС_ИЗ_РЕЛИЗА)
		return пойман.exception

	def test_урок_и_глава_курса_из_релиза_не_правятся(self):
		урок = frappe.get_doc("Course Lesson", self.урок)
		урок.title = "Правка в desk"
		self.assertEqual(self.отказ(урок.save).подробности, {"course": self.курс})
		глава = frappe.get_doc("Course Chapter", self.глава)
		глава.title = "Правка в desk"
		self.отказ(глава.save)
		глава.reload()
		глава.lessons = глава.lessons[::-1]
		self.отказ(глава.save)
		self.assertEqual(frappe.db.get_value("Course Lesson", self.урок, "title"), "Урок первый")

	def test_в_курс_из_релиза_не_добавить(self):
		self.отказ(
			frappe.get_doc({"doctype": "Course Chapter", "course": self.курс, "title": "Лишняя"}).insert
		)
		self.отказ(
			frappe.get_doc({"doctype": "Course Lesson", "chapter": self.глава, "title": "Лишний"}).insert
		)

	def test_смена_курса_проверяет_прежний_и_новый(self):
		# Из курса из релиза — в свободный.
		глава = frappe.get_doc("Course Chapter", self.глава)
		глава.course = self.свободный_курс
		self.отказ(глава.save)
		урок = frappe.get_doc("Course Lesson", self.урок)
		урок.chapter = self.свободная_глава
		self.assertEqual(self.отказ(урок.save).подробности, {"course": self.курс})
		# Из свободного — в курс из релиза: курс урока приходит из главы.
		глава = frappe.get_doc("Course Chapter", self.свободная_глава)
		глава.course = self.курс
		self.отказ(глава.save)
		урок = frappe.get_doc("Course Lesson", self.свободный_урок)
		урок.chapter = self.глава
		self.assertEqual(self.отказ(урок.save).подробности, {"course": self.курс})

	def test_курс_без_релиза_правится_свободно(self):
		урок = frappe.get_doc("Course Lesson", self.свободный_урок)
		урок.title = "Правка в desk"
		урок.save()
		глава = frappe.get_doc("Course Chapter", self.свободная_глава)
		глава.title = "Правка в desk"
		глава.lessons = []
		глава.save()
		вторая = frappe.get_doc(
			{"doctype": "Course Chapter", "course": self.свободный_курс, "title": "Вторая"}
		).insert()
		курс = frappe.get_doc("LMS Course", self.свободный_курс)
		курс.append("chapters", {"chapter": вторая.name})
		курс.save()
		курс.chapters = курс.chapters[::-1]
		курс.save()
		frappe.delete_doc("Course Lesson", урок.name)
		self.assertFalse(frappe.db.exists("Course Lesson", урок.name))

	def test_порядок_и_набор_глав_курса_из_релиза_не_правятся(self):
		# Курс сохраняется — свой, а не общий.
		курс = frappe.get_doc("LMS Course", self.свой_курс()[0])
		было = [с.chapter for с in курс.chapters]
		курс.chapters = курс.chapters[::-1]
		for idx, строка in enumerate(курс.chapters, start=1):
			строка.idx = idx
		self.отказ(курс.save)
		# Строки, переставленные в памяти без `idx`, порядка Learning не меняют:
		# он читается по `idx`.
		курс.reload()
		курс.chapters = курс.chapters[::-1]
		курс.save()
		курс.reload()
		self.assertEqual([с.chapter for с in курс.chapters], было)
		курс.chapters = курс.chapters[:1]
		self.отказ(курс.save)
		курс.reload()
		лишняя = frappe.get_doc(
			{"doctype": "Course Chapter", "course": self.свободный_курс, "title": "Чужая"}
		).insert()
		курс.append("chapters", {"chapter": лишняя.name})
		self.отказ(курс.save)

	def test_строку_оглавления_курса_из_релиза_не_удалить(self):
		"""Строку удаляет `frappe.delete_doc` по праву `delete` на родителе:
		Desk (`delete_items`) — куратором, `delete_documents` — модератором."""
		куратор = создать_куратора(f"rel-guard-{frappe.generate_hash(length=6)}@example.com")
		модератор = создать_куратора(f"rel-guard-{frappe.generate_hash(length=6)}@example.com", "Moderator")
		self.сделать_преподавателем(куратор, self.курс)
		глава = frappe.db.get_value("Chapter Reference", {"parent": self.курс, "chapter": self.глава}, "name")
		урок = frappe.db.get_value("Lesson Reference", {"parent": self.глава, "lesson": self.урок}, "name")

		frappe.set_user(куратор)
		self.отказ(lambda: frappe.delete_doc("Chapter Reference", глава))
		self.отказ(lambda: frappe.delete_doc("Lesson Reference", урок))
		frappe.set_user(модератор)
		self.отказ(lambda: delete_documents("Chapter Reference", [глава]))
		self.отказ(lambda: delete_documents("Lesson Reference", [урок]))

		frappe.set_user("Administrator")
		self.assertTrue(frappe.db.exists("Chapter Reference", глава))
		self.assertTrue(frappe.db.exists("Lesson Reference", урок))

	def test_строку_оглавления_курса_из_релиза_не_вставить(self):
		"""`POST /api/resource` со строкой вставляет её по праву `create` на родителе,
		мимо `validate` курса и главы; строку курса без релиза — можно."""
		куратор = создать_куратора(f"rel-guard-{frappe.generate_hash(length=6)}@example.com")
		self.сделать_преподавателем(куратор, self.курс, self.свободный_курс)
		вторая = frappe.get_doc(
			{"doctype": "Course Chapter", "course": self.свободный_курс, "title": "Вторая"}
		).insert()
		другой_урок = frappe.get_doc(
			{"doctype": "Course Lesson", "chapter": self.свободная_глава, "title": "Другой"}
		).insert()

		def глава(курс: str):
			return frappe.new_doc(
				"Chapter Reference",
				parent=курс,
				parenttype="LMS Course",
				parentfield="chapters",
				chapter=вторая.name,
			)

		def урок(глава_: str):
			return frappe.new_doc(
				"Lesson Reference",
				parent=глава_,
				parenttype="Course Chapter",
				parentfield="lessons",
				lesson=другой_урок.name,
			)

		frappe.set_user(куратор)
		self.отказ(глава(self.курс).insert)
		self.отказ(урок(self.глава).insert)
		глава(self.свободный_курс).insert()
		урок(self.свободная_глава).insert()

		frappe.set_user("Administrator")
		self.assertFalse(frappe.db.exists("Chapter Reference", {"parent": self.курс, "chapter": вторая.name}))
		self.assertFalse(
			frappe.db.exists("Lesson Reference", {"parent": self.глава, "lesson": другой_урок.name})
		)

	def test_строку_оглавления_курса_без_релиза_удалить_можно(self):
		модератор = создать_куратора(f"rel-guard-{frappe.generate_hash(length=6)}@example.com", "Moderator")
		урок = frappe.db.get_value("Lesson Reference", {"parent": self.свободная_глава}, "name")
		глава = frappe.db.get_value("Chapter Reference", {"parent": self.свободный_курс}, "name")
		self.assertTrue(урок and глава)

		frappe.set_user(модератор)
		delete_documents("Lesson Reference", [урок])
		frappe.delete_doc("Chapter Reference", глава)

		frappe.set_user("Administrator")
		self.assertFalse(frappe.db.exists("Lesson Reference", урок))
		self.assertFalse(frappe.db.exists("Chapter Reference", глава))

	def test_порядок_оглавления_через_idx_не_обойти(self):
		"""`frappe.client.save` с переставленными `idx` и `frappe.client.set_value`
		по строке: второй сохраняет родителя, и его `validate` видит перестановку."""

		def порядок() -> list[str]:
			return frappe.get_all(
				"Chapter Reference", filters={"parent": self.курс}, pluck="chapter", order_by="idx asc"
			)

		было = порядок()
		курс = frappe.get_doc("LMS Course", self.курс).as_dict()
		for строка, idx in zip(курс["chapters"], range(len(курс["chapters"]), 0, -1), strict=True):
			строка["idx"] = idx
		self.отказ(lambda: сохранить_из_desk(frappe.as_json(курс)))
		self.отказ(lambda: set_value("Chapter Reference", курс["chapters"][0]["name"], '{"idx": 5}'))
		урок = frappe.db.get_value("Lesson Reference", {"parent": self.глава, "lesson": self.урок}, "name")
		self.отказ(lambda: set_value("Lesson Reference", урок, '{"idx": 5}'))
		self.assertEqual(порядок(), было)

	def test_курс_главу_и_урок_курса_из_релиза_не_переименовать(self):
		for doctype, имя, свободный in (
			("Course Lesson", self.урок, self.свободный_урок),
			("Course Chapter", self.глава, self.свободная_глава),
			("LMS Course", self.курс, self.свободный_курс),
		):
			with self.subTest(doctype=doctype):
				self.отказ(lambda doctype=doctype, имя=имя: rename_doc(doctype, имя, f"{имя}-renamed"))
				self.отказ(
					lambda doctype=doctype, имя=имя, свободный=свободный: rename_doc(
						doctype, имя, свободный, merge=True
					)
				)
				# Слияние записи курса без релиза с записью курса из релиза — тоже правка его.
				self.отказ(
					lambda doctype=doctype, имя=имя, свободный=свободный: rename_doc(
						doctype, свободный, имя, merge=True
					)
				)
				self.assertTrue(frappe.db.exists(doctype, имя))
				self.assertTrue(frappe.db.exists(doctype, свободный))

	def test_курс_без_релиза_переименовывается(self):
		другой_урок = создать_урок(f"Без релиза {frappe.generate_hash(length=6)}")

		новое = rename_doc("Course Lesson", self.свободный_урок, f"{self.свободный_урок}-renamed")
		rename_doc("Course Lesson", другой_урок, новое, merge=True)
		курс = rename_doc("LMS Course", self.свободный_курс, f"{self.свободный_курс}-renamed")

		self.assertTrue(frappe.db.exists("Course Lesson", новое))
		self.assertFalse(frappe.db.exists("Course Lesson", другой_урок))
		self.assertTrue(frappe.db.exists("LMS Course", курс))

	def test_карточка_и_публикация_курса_из_релиза_правятся(self):
		курс = frappe.get_doc("LMS Course", self.свой_курс()[0])
		курс.title = "Новое название"
		курс.short_introduction = "Новое описание"
		курс.published = 1
		курс.save()
		курс.published = 0
		курс.save()
		self.assertEqual(frappe.db.get_value("LMS Course", курс.name, "title"), "Новое название")

	def test_новая_версия_релиза_проходит(self):
		"""Проекция меняет порядок глав, переносит урок между главами и правит его — под флагом."""
		ключ = f"guard-{frappe.generate_hash(length=6)}"
		_, урок, _ = self.свой_курс(ключ)
		релиз = пример_релиза(ключ)
		уроки = {у["key"]: у for у in релиз["lessons"]}
		первая, вторая = релиз["chapters"]
		первая["lessons"], вторая["lessons"] = ["l-2"], ["l-3", "l-1"]
		релиз["chapters"] = [вторая, первая]
		релиз["lessons"] = [уроки["l-3"], уроки["l-1"], уроки["l-2"]]
		уроки["l-1"]["chapter"] = вторая["key"]
		уроки["l-1"]["title"] = "Урок первый, исправленный"
		куратор = создать_куратора(f"rel-guard-{frappe.generate_hash(length=6)}@example.com")

		ответ = service.опубликовать(релиз, None, "Administrator", [куратор])

		self.assertEqual((ответ["version"], ответ["unchanged"]), (2, False))
		self.assertEqual(frappe.db.get_value("Course Lesson", урок, "title"), "Урок первый, исправленный")
		# Тот же релиз со сменой инструкторов — `unchanged` под флагом.
		повтор = service.опубликовать(релиз, None, "Administrator", ["Administrator"])
		self.assertEqual((повтор["unchanged"], повтор["instructors"]), (True, ["Administrator"]))


class IntegrationTestДомашкаИДокументКурсаИзРелиза(IntegrationTestCase):
	"""Домашки и схему документа курса из релиза правит только публикация;
	курса без релиза — Moderator и System Manager в Desk (learning-services#526).

	Курс из релиза, курс без релиза и пользователи ролей общие на класс: тесты
	их только читают и получают отказы. Тест, которому правка проходит, заводит
	свои записи.
	"""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.addClassCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Administrator")
		суффикс = frappe.generate_hash(length=6)
		cls.куратор = создать_куратора(f"rel-guard-cc-{суффикс}@example.com")
		cls.курс, cls.домашка = cls.курс_куратора(f"guard-hw-{суффикс}")
		cls.урок = урок_релиза(cls.курс, "l-1")
		cls.схема = frappe.db.get_value(ДОКУМЕНТ, {"course": cls.курс, "is_active": 1})
		cls.свободный_урок, cls.свободный_курс, cls.свободная_схема = cls.свободные(суффикс)
		cls.свободная_домашка = создать_домашку(cls.свободный_урок).name
		cls.урок_без_домашки = создать_урок(f"Без релиза и домашки {суффикс}")
		cls.модератор = создать_куратора(f"rel-guard-mod-{суффикс}@example.com", "Moderator")
		cls.админ = создать_куратора(f"rel-guard-sm-{суффикс}@example.com", "System Manager")

	@classmethod
	def курс_куратора(cls, ключ: str) -> tuple[str, str]:
		"""Курс из релиза от куратора: (курс, домашка урока `l-3`)."""
		курс, _ = курс_из_релиза(cls.куратор, релиз=пример_релиза(ключ))
		return курс, frappe.db.get_value(ДОМАШКА, {"lesson": урок_релиза(курс, "l-3")})

	@staticmethod
	def свободные(суффикс: str) -> tuple[str, str, str]:
		"""Курс без релиза: (урок, курс, схема документа)."""
		урок = создать_урок(f"Без релиза {суффикс}")
		курс = frappe.db.get_value("Course Lesson", урок, "course")
		return урок, курс, схема_документа(курс, "journal", "Журнал", [БЛОК])["data"]["id"]

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Administrator")
		права_из_файла(self, ДОМАШКА, ДОКУМЕНТ)

	def сделать_преподавателем(self, пользователь: str, *курсы: str):
		"""Вписывает в карточки курсов. `Why:` с 2.69 Learning сам не пускает к
		чужому курсу, и без этого до нашего правила дело не дошло бы."""
		for курс in курсы:
			frappe.get_doc(
				{
					"doctype": "Course Instructor",
					"parent": курс,
					"parenttype": "LMS Course",
					"parentfield": "instructors",
					"instructor": пользователь,
				}
			).db_insert()
			frappe.clear_document_cache("LMS Course", курс)

	def отказ(self, действие):
		with self.assertRaises(Отказ) as пойман:
			действие()
		self.assertEqual(пойман.exception.код, КУРС_ИЗ_РЕЛИЗА)

	def правки(self, домашка: str, схема: str, урок: str, курс: str) -> dict:
		"""Пути `/api/resource` и Desk: создать, сохранить и удалить домашку и схему.

		`урок` — урок без домашки, `курс` — курс новой схемы.
		"""

		def сохранить(doctype, имя, **поля):
			return lambda: сохранить_из_desk(
				frappe.as_json({**frappe.get_doc(doctype, имя).as_dict(), **поля})
			)

		return {
			"домашка: создать": lambda: вставить_из_desk(
				{
					"doctype": ДОМАШКА,
					"lesson": урок,
					"title": "Своя",
					"description": "Своё задание.",
					"answer_mode": "text",
					"due_mode": "none",
				}
			),
			"домашка: сохранить": сохранить(ДОМАШКА, домашка, title="Правка мимо релиза"),
			"домашка: удалить": lambda: удалить_из_desk(ДОМАШКА, домашка),
			"схема: создать": lambda: вставить_из_desk(
				{"doctype": ДОКУМЕНТ, "course": курс, "slug": "own", "title": "Своя", "is_active": 1}
			),
			"схема: сохранить": сохранить(ДОКУМЕНТ, схема, title="Правка мимо релиза"),
			"схема: удалить": lambda: удалить_из_desk(ДОКУМЕНТ, схема),
		}

	def test_куратор_только_читает_домашки_и_схемы(self):
		"""Ни курса из релиза, ни чужого курса без релиза: права на запись у Course Creator нет."""
		for doctype in (ДОМАШКА, ДОКУМЕНТ):
			self.assertTrue(frappe.has_permission(doctype, "read", user=self.куратор), doctype)
			for право in ("write", "create", "delete"):
				self.assertFalse(frappe.has_permission(doctype, право, user=self.куратор), (doctype, право))
		frappe.set_user(self.куратор)
		for правки in (
			self.правки(self.домашка, self.схема, self.урок, self.курс),
			self.правки(
				self.свободная_домашка, self.свободная_схема, self.урок_без_домашки, self.свободный_курс
			),
		):
			for что, действие in правки.items():
				with self.subTest(что), self.assertRaises(frappe.PermissionError):
					действие()
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value(ДОМАШКА, self.домашка, "title"), "Задание")
		self.assertTrue(frappe.db.exists(ДОКУМЕНТ, self.свободная_схема))

	def test_курс_из_релиза_не_правят_и_модератор_с_администратором(self):
		for кто in (self.модератор, self.админ, "Administrator"):
			frappe.set_user(кто)
			for что, действие in self.правки(self.домашка, self.схема, self.урок, self.курс).items():
				with self.subTest(кто=кто, что=что):
					self.отказ(действие)
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value(ДОМАШКА, self.домашка, "title"), "Задание")
		self.assertTrue(frappe.db.exists(ДОКУМЕНТ, self.схема))

	def test_домашку_и_схему_не_перенести_в_курс_из_релиза_и_из_него(self):
		frappe.set_user(self.админ)
		домашка = frappe.get_doc(ДОМАШКА, self.свободная_домашка)
		домашка.lesson = self.урок
		self.отказ(домашка.save)
		домашка = frappe.get_doc(ДОМАШКА, self.домашка)
		домашка.lesson = self.свободный_урок
		self.отказ(домашка.save)
		схема = frappe.get_doc(ДОКУМЕНТ, self.свободная_схема)
		схема.course = self.курс
		self.отказ(схема.save)
		схема = frappe.get_doc(ДОКУМЕНТ, self.схема)
		схема.course = self.свободный_курс
		self.отказ(схема.save)

	def test_строку_схемы_курса_из_релиза_не_удалить_и_схему_не_переименовать(self):
		строка = frappe.db.get_value(БЛОК_СХЕМЫ, {"parent": self.схема}, "name")
		frappe.set_user(self.модератор)
		self.отказ(lambda: frappe.delete_doc(БЛОК_СХЕМЫ, строка))
		self.отказ(lambda: rename_doc(ДОКУМЕНТ, self.схема, f"{self.схема}-renamed"))
		self.отказ(lambda: rename_doc(ДОКУМЕНТ, self.свободная_схема, self.схема, merge=True))
		frappe.set_user("Administrator")
		self.assertTrue(frappe.db.exists(БЛОК_СХЕМЫ, строка))
		self.assertTrue(frappe.db.exists(ДОКУМЕНТ, self.схема))

	def test_строку_схемы_курса_из_релиза_не_вставить_и_не_править(self):
		"""`POST /api/resource` и `PUT` строки: вставка и правка строки по праву на
		схеме, мимо её `validate`; строку схемы курса без релиза — можно."""

		def строка(схема: str):
			return frappe.new_doc(
				БЛОК_СХЕМЫ,
				parent=схема,
				parenttype=ДОКУМЕНТ,
				parentfield="blocks",
				block_key="extra",
				title="Лишний",
				rows="one",
			)

		# Строку в схему курса без релиза тест вставляет — схема своя.
		*_, свободная_схема = self.свободные(frappe.generate_hash(length=6))
		прежняя = frappe.get_doc(БЛОК_СХЕМЫ, frappe.db.get_value(БЛОК_СХЕМЫ, {"parent": self.схема}, "name"))
		for кто in (self.модератор, "Administrator"):
			frappe.set_user(кто)
			with self.subTest(кто=кто):
				self.отказ(строка(self.схема).insert)
				правка = frappe.get_doc(БЛОК_СХЕМЫ, прежняя.name)
				правка.title = "Правка мимо релиза"
				self.отказ(правка.save)
		frappe.set_user(self.модератор)
		строка(свободная_схема).insert()

		frappe.set_user("Administrator")
		self.assertFalse(frappe.db.exists(БЛОК_СХЕМЫ, {"parent": self.схема, "block_key": "extra"}))
		self.assertEqual(frappe.db.get_value(БЛОК_СХЕМЫ, прежняя.name, "title"), прежняя.title)
		self.assertTrue(frappe.db.exists(БЛОК_СХЕМЫ, {"parent": свободная_схема, "block_key": "extra"}))

	def test_курс_без_релиза_правят_модератор_и_администратор(self):
		# Домашку уроку без домашки тест заводит — урок свой.
		урок_без_домашки = создать_урок(f"Без релиза и домашки {frappe.generate_hash(length=6)}")
		for кто in (self.модератор, self.админ):
			frappe.set_user("Administrator")
			урок = создать_урок(f"Без релиза {frappe.generate_hash(length=6)}")
			курс = frappe.db.get_value("Course Lesson", урок, "course")
			домашка = создать_домашку(урок).name
			схема = схема_документа(курс, "journal", "Журнал", [БЛОК])["data"]["id"]
			frappe.set_user(кто)
			for что, действие in self.правки(домашка, схема, урок_без_домашки, курс).items():
				with self.subTest(кто=кто, что=что):
					действие()
			frappe.set_user("Administrator")
			self.assertFalse(frappe.db.exists(ДОМАШКА, домашка))
			self.assertFalse(frappe.db.exists(ДОКУМЕНТ, схема))
			self.assertTrue(frappe.db.exists(ДОКУМЕНТ, {"course": курс, "slug": "own"}))
			# Домашка урока без домашки заведена: следующему кругу урок нужен снова пустой.
			frappe.delete_doc(ДОМАШКА, frappe.db.get_value(ДОМАШКА, {"lesson": урок_без_домашки}))

	def test_публикация_куратором_правит_снимает_и_удаляет(self):
		"""Новая версия от Course Creator: домашка и схема правятся, домашка снимается."""
		ключ = f"guard-hw-{frappe.generate_hash(length=6)}"
		курс, домашка = self.курс_куратора(ключ)
		релиз = пример_релиза(ключ)
		уроки = {у["key"]: у for у in релиз["lessons"]}
		уроки["l-3"]["homework"]["title"] = "Задание, исправленное"
		релиз["document"]["title"] = "Тетрадь, исправленная"
		frappe.set_user(self.куратор)

		service.опубликовать(релиз, None, self.куратор)

		self.assertEqual(frappe.db.get_value(ДОМАШКА, домашка, "title"), "Задание, исправленное")
		действующая = frappe.db.get_value(
			ДОКУМЕНТ, {"course": курс, "is_active": 1}, ["title", "version"], as_dict=True
		)
		self.assertEqual((действующая.title, действующая.version), ("Тетрадь, исправленная", 2))

		уроки["l-3"]["homework"] = None
		service.опубликовать(релиз, None, self.куратор)

		self.assertFalse(frappe.db.exists(ДОМАШКА, домашка))
