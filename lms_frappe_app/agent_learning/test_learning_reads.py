# Copyright (c) 2026, NikoMusaev and Contributors
# See license.txt

"""Чтения Learning: состав курса и каталог — по правилу витрины, статистика —
персоналу (learning-services#692)."""

import frappe
from frappe import _
from frappe.tests import IntegrationTestCase, UnitTestCase

from lms_frappe_app.tests.sample_data import зачислить, создать_куратора, создать_урок, создать_ученика

МОДУЛЬ = "lms_frappe_app.agent_learning.learning_reads"


def подмены() -> dict[str, str]:
	"""HTTP-имя метода Learning → подмена этого модуля, из хуков."""
	return {
		имя: подмены[-1]
		for имя, подмены in frappe.get_hooks("override_whitelisted_methods").items()
		if подмены[-1].startswith(f"{МОДУЛЬ}.")
	}


def вызвать(имя: str, *args):
	"""Тем путём, каким идёт запрос страницы: функция по HTTP-имени после подмены.
	`имя` без модуля — из `lms.lms.utils`."""
	полное = имя if "." in имя else f"lms.lms.utils.{имя}"
	return frappe.get_attr(frappe.override_whitelisted_method(полное))(*args)


class TestПодменыЧтенийLearning(UnitTestCase):
	"""Без базы: состав подменённых чтений Learning. Что их оригиналы не
	вызываются под другими путями, держит `tests/test_whitelist_guard.py`."""

	def test_состав_подмен(self):
		self.assertEqual(
			set(подмены()),
			{
				"lms.lms.api.get_chart_details",
				*(
					f"lms.lms.utils.{имя}"
					for имя in (
						"get_course_outline",
						"get_lesson",
						"get_courses",
						"get_course_count",
						"get_reviews",
						"get_batches",
						"get_batch_count",
						"get_chart_data",
						"get_course_completion_data",
					)
				),
			},
		)


class IntegrationTestЧтенияLearning(IntegrationTestCase):
	"""Состав курса вне витрины — записанному и персоналу; каталог — опубликованные."""

	def test_оглавление_урок_и_каталог_по_витрине(self):
		self.addCleanup(frappe.set_user, "Administrator")
		суффикс = frappe.generate_hash(length=6)
		ученик = создать_ученика(f"lr-{суффикс}@example.com")
		записанный = создать_ученика(f"lr-in-{суффикс}@example.com")
		модератор = создать_куратора(f"lr-mod-{суффикс}@example.com", "Moderator")
		инструктор = создать_ученика(f"lr-ins-{суффикс}@example.com")
		урок = создать_урок(f"Чтения {суффикс}")
		зачислить(записанный, урок)
		курс = frappe.db.get_value("Course Lesson", урок, "course")
		frappe.get_doc("LMS Course", курс).append("instructors", {"instructor": инструктор}).db_insert()
		frappe.get_doc(
			{
				"doctype": "LMS Course Review",
				"name": frappe.generate_hash(length=10),
				"course": курс,
				"review": "Отзыв",
				"rating": 1,
			}
		).db_insert()
		витрина = {
			"неопубликованный": ({"published": 0, "upcoming": 0}, False, False),
			"анонс": ({"published": 1, "upcoming": 1}, False, True),
			"опубликованный": ({"published": 1, "upcoming": 0}, True, True),
		}
		for что, (поля, состав_открыт, в_каталоге) in витрина.items():
			frappe.db.set_value("LMS Course", курс, поля)
			for кто, свой in ((ученик, False), (записанный, True), (инструктор, True), (модератор, True)):
				with self.subTest(что, кто=кто):
					frappe.set_user(кто)
					try:
						открыт = состав_открыт or свой
						self.assertEqual(bool(вызвать("get_course_outline", курс)), открыт)
						self.assertEqual(bool(вызвать("get_lesson", курс, 1, 1)), открыт)
						self.assertEqual(bool(вызвать("get_reviews", курс)), открыт)
						каталог = {к.name for к in вызвать("get_courses", {"name": курс})}
						self.assertEqual(курс in каталог, в_каталоге or кто == модератор)
						self.assertEqual(
							вызвать("get_courses", {"name": курс, "published": 0}) == [],
							кто != модератор or поля["published"] == 1,
						)
						self.assertEqual(вызвать("get_course_count", {"name": курс}), len(каталог))
						if кто == записанный:
							свои = {к.name for к in вызвать("get_courses", {"enrolled": 1})}
							self.assertIn(курс, свои)
					finally:
						frappe.set_user("Administrator")

	def test_группы_по_витрине(self):
		"""Неопубликованную группу видят только её участник — во вкладке своих — и персонал."""
		self.addCleanup(frappe.set_user, "Administrator")
		суффикс = frappe.generate_hash(length=6)
		ученик = создать_ученика(f"lb-{суффикс}@example.com")
		участник = создать_ученика(f"lb-in-{суффикс}@example.com")
		модератор = создать_куратора(f"lb-mod-{суффикс}@example.com", "Moderator")
		группа = frappe.get_doc(
			{
				"doctype": "LMS Batch",
				"title": f"Группа {суффикс}",
				"start_date": "2099-01-01",
				"end_date": "2099-12-31",
				"start_time": "10:00:00",
				"end_time": "11:00:00",
			}
		)
		группа.flags.ignore_validate = True
		группа.flags.ignore_mandatory = True
		группа = группа.insert(ignore_permissions=True).name
		frappe.get_doc(
			{
				"doctype": "LMS Batch Enrollment",
				"name": frappe.generate_hash(length=10),
				"batch": группа,
				"member": участник,
			}
		).db_insert()
		for опубликована in (0, 1):
			frappe.db.set_value("LMS Batch", группа, "published", опубликована)
			for кто, видит in (
				(ученик, bool(опубликована)),
				(участник, bool(опубликована)),
				(модератор, True),
			):
				with self.subTest(опубликована=опубликована, кто=кто):
					frappe.set_user(кто)
					try:
						видимые = {г.name for г in вызвать("get_batches", {"name": группа})}
						self.assertEqual(группа in видимые, видит)
						self.assertEqual(вызвать("get_batch_count", {"name": группа}), len(видимые))
						if кто == участник:
							свои = {г.name for г in вызвать("get_batches", {"enrolled": 1})}
							self.assertIn(группа, свои)
					finally:
						frappe.set_user("Administrator")

	def test_статистика_только_персоналу(self):
		"""Страница «Статистика» — для персонала; методы под ней — тоже."""
		self.addCleanup(frappe.set_user, "Administrator")
		суффикс = frappe.generate_hash(length=6)
		ученик = создать_ученика(f"ls-{суффикс}@example.com")
		модератор = создать_куратора(f"ls-mod-{суффикс}@example.com", "Moderator")
		вызовы = {
			"lms.lms.api.get_chart_details": (),
			"get_course_completion_data": (),
			"get_chart_data": ("Нет такого графика",),
		}
		for имя, аргументы in вызовы.items():
			with self.subTest(имя):
				frappe.set_user(ученик)
				try:
					with self.assertRaises(frappe.PermissionError):
						вызвать(имя, *аргументы)
				finally:
					frappe.set_user("Administrator")
		frappe.set_user(модератор)
		self.assertIn("enrollments", вызвать("lms.lms.api.get_chart_details"))
		self.assertEqual(len(вызвать("get_course_completion_data")), 2)

	def test_ведущий_групп_видит_группы_и_статистику(self):
		"""`Batch Evaluator` Learning — персонал для групп и статистики.

		Группа опубликована: черновики групп Learning с 2.69 показывает
		только `Moderator`."""
		self.addCleanup(frappe.set_user, "Administrator")
		суффикс = frappe.generate_hash(length=6)
		ведущий = создать_куратора(f"lbe-{суффикс}@example.com", "Batch Evaluator")
		группа = frappe.get_doc(
			{
				"doctype": "LMS Batch",
				"title": f"Группа {суффикс}",
				"start_date": "2099-01-01",
				"end_date": "2099-12-31",
				"published": 1,
			}
		)
		группа.flags.ignore_validate = True
		группа.flags.ignore_mandatory = True
		группа = группа.insert(ignore_permissions=True).name
		frappe.set_user(ведущий)
		self.assertIn(группа, {г.name for г in вызвать("get_batches", {"name": группа})})
		self.assertEqual(len(вызвать("get_course_completion_data")), 2)

	def test_страница_spa_курса_вне_витрины(self):
		"""Мета-теги страницы курса вне витрины — сайта, а не курса; версия Frappe
		в загрузке страницы — только пользователю Desk."""
		from lms.www import _lms

		from lms_frappe_app.agent_learning import learning_reads

		self.assertIn(
			"lms_frappe_app.agent_learning.learning_reads.страница_learning",
			frappe.get_hooks("update_website_context"),
		)

		self.addCleanup(frappe.set_user, "Administrator")
		суффикс = frappe.generate_hash(length=6)
		ученик = создать_ученика(f"lsp-{суффикс}@example.com")
		урок = создать_урок(f"Страница {суффикс}")
		курс = frappe.db.get_value("Course Lesson", урок, "course")
		название = frappe.db.get_value("LMS Course", курс, "title")
		прежний = frappe.local.form_dict
		self.addCleanup(setattr, frappe.local, "form_dict", прежний)

		def страница(кто: str, путь: str) -> frappe._dict:
			frappe.set_user(кто)
			frappe.local.form_dict = frappe._dict(app_path=путь)
			context = frappe._dict(
				title="Сайт",
				favicon="/favicon.png",
				boot=frappe._dict(frappe_version=frappe.__version__),
				meta=_lms.get_meta(путь, "Сайт", "/favicon.png"),
			)
			learning_reads.страница_learning(context)
			return context

		for опубликован, видно in ((0, False), (1, True)):
			frappe.db.set_value("LMS Course", курс, "published", опубликован)
			for кто in ("Guest", ученик):
				with self.subTest(опубликован=опубликован, кто=кто):
					for путь in (f"courses/{курс}", f"courses/{курс}/learn/1-1"):
						self.assertEqual(страница(кто, путь).meta.get("title") == название, видно)
		frappe.db.set_value("LMS Course", курс, "published", 0)
		# Картинка закрытой страницы — как у Learning по умолчанию: сайта, иначе значок.
		frappe.db.set_single_value("LMS Settings", "meta_image", "/files/site.png")
		self.assertEqual(страница("Guest", f"courses/{курс}").meta.image, "/files/site.png")
		frappe.db.set_single_value("LMS Settings", "meta_image", None)
		self.assertEqual(страница("Guest", f"courses/{курс}").meta.image, "/favicon.png")
		self.assertEqual(страница("Administrator", f"courses/{курс}").meta.get("title"), название)
		self.assertNotIn("frappe_version", страница(ученик, "courses").boot)
		self.assertIn("frappe_version", страница("Administrator", "courses").boot)

	def test_текст_для_ботов_и_карта_курсов_по_витрине(self):
		"""Каталог и карточка для ботов без JavaScript и карта курсов — ровно
		курсы каталога гостя: опубликованные и анонсы; гостевой доступ закрыт —
		ничего (learning-services#903)."""
		from lms.lms.utils import get_lms_route
		from lms.www import _lms

		from lms_frappe_app.agent_learning import learning_reads
		from lms_frappe_app.www import courses_sitemap

		self.addCleanup(frappe.set_user, "Administrator")
		гостевой = frappe.db.get_single_value("LMS Settings", "allow_guest_access")
		self.addCleanup(frappe.db.set_single_value, "LMS Settings", "allow_guest_access", гостевой)
		frappe.db.set_single_value("LMS Settings", "allow_guest_access", 1)
		урок = создать_урок(f"Боты {frappe.generate_hash(length=6)}")
		курс = frappe.db.get_value("Course Lesson", урок, "course")
		адрес = get_lms_route(f"courses/{курс}")
		frappe.db.set_value(
			"LMS Course",
			курс,
			{"course_promise": "Обещание для агента", "announce_objectives": "Первая\nВторая"},
		)
		прежний = frappe.local.form_dict
		self.addCleanup(setattr, frappe.local, "form_dict", прежний)

		def страница(путь: str) -> frappe._dict:
			frappe.set_user("Guest")
			frappe.local.form_dict = frappe._dict(app_path=путь)
			context = frappe._dict(
				title="Сайт",
				favicon="/favicon.png",
				boot=frappe._dict(),
				meta=_lms.get_meta(путь, "Сайт", "/favicon.png"),
			)
			learning_reads.страница_learning(context)
			frappe.set_user("Administrator")
			return context

		def карта() -> list[str]:
			frappe.set_user("Guest")
			try:
				return courses_sitemap.ссылки_курсов()
			finally:
				frappe.set_user("Administrator")

		витрина = {
			"неопубликованный": ({"published": 0, "upcoming": 0}, False),
			"анонс": ({"published": 1, "upcoming": 1}, True),
			"опубликованный": ({"published": 1, "upcoming": 0}, True),
		}
		for что, (поля, виден) in витрина.items():
			frappe.db.set_value("LMS Course", курс, поля)
			with self.subTest(что):
				каталог = {п["href"]: п for п in страница("courses").seo["sections"][0]["items"]}
				self.assertEqual(адрес in каталог, виден)
				ссылки = карта()
				self.assertTrue(ссылки[0].endswith(get_lms_route("courses")))
				self.assertEqual(any(ссылка.endswith(адрес) for ссылка in ссылки), виден)
				карточка = страница(f"courses/{курс}")
				if not виден:
					self.assertIsNone(карточка.get("seo"))
					continue
				разделы = {р["heading"]: р for р in карточка.seo["sections"]}
				self.assertEqual(
					[ц["text"] for ц in разделы[_("Course goals")]["items"]], ["Первая", "Вторая"]
				)
				# Обещание читает агент на занятии; гостю его не показывают.
				self.assertNotIn("Обещание для агента", frappe.as_json(карточка.seo))
				self.assertEqual(_("Upcoming course") in разделы, поля["upcoming"] == 1)
				self.assertEqual(
					каталог[адрес]["note"].startswith(_("Upcoming course")), поля["upcoming"] == 1
				)
				# Карточка анонса открыта, а его состав — нет.
				self.assertEqual(карточка.meta.get("title"), frappe.db.get_value("LMS Course", курс, "title"))
				self.assertIsNone(страница(f"courses/{курс}/learn/1-1").get("seo"))

		frappe.db.set_single_value("LMS Settings", "allow_guest_access", 0)
		self.assertIsNone(страница("courses").get("seo"))
		self.assertIsNone(страница(f"courses/{курс}").get("seo"))
		self.assertEqual(карта(), [])

	def test_карта_курсов_экранирует_адреса(self):
		"""Шаблон карты выводит адреса через `e`: Jinja во Frappe не экранирует сам."""
		xml = frappe.render_template(
			"lms_frappe_app/www/courses-sitemap.xml", {"links": ["https://x/<loc>&"]}
		)
		self.assertIn("<loc>https://x/&lt;loc&gt;&amp;</loc>", xml)
