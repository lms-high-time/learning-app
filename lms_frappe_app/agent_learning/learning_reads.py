# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Чтения Learning для страниц — по правилу витрины и только персоналу (learning-services#692).

Страницы Learning берут оглавление, урок и каталог методами `lms.lms.utils`,
открытыми и гостю. Состав курса вне витрины — неопубликованного или анонса —
открыт тому, кому курс открыт (`permissions.курс_открыт`): записанному,
инструктору курса и персоналу; то же правило держат карта курса, вход в урок
и главы через `/api/resource`.

Методы подменяются хуком `override_whitelisted_methods`, а не правкой форка;
оригиналы сняты из реестра whitelisted (`whitelist_guard.py`), и под другими
путями модулей они не вызываются. Разрешённый вызов уходит в Learning как
есть.

- Оглавление (`get_course_outline`) и урок (`get_lesson`) курса, который
  пользователю не открыт, — пустой ответ, как Learning отвечает при закрытом
  гостевом доступе.
- Отзывы курса (`get_reviews`) — по тому же правилу, иначе `[]`.
- Каталог (`get_courses`, `get_course_count`) — только опубликованные курсы,
  анонсы в их числе: карточка анонса в каталоге и есть его витрина. Группы
  (`get_batches`, `get_batch_count`) — только опубликованные. Запрос
  неопубликованных — пустой ответ. Вкладка своих записей (`enrolled`) — как
  в Learning. Персоналу — без ограничения; для групп и статистики персонал —
  ещё `Batch Evaluator`, у которого в Learning своя работа с группами.
- Статистика платформы (`get_chart_data`, `get_course_completion_data`,
  `lms.lms.api.get_chart_details`) — только персоналу, остальным отказ в
  правах: её показывает только страница «Статистика» для персонала.
- Страница SPA Learning (`/lms/...`): мета-теги курса и группы, которые
  пользователю не открыты, заменяются мета-тегами сайта, а версия Frappe в
  загрузке страницы — только пользователю Desk (`страница_learning`, хук
  `update_website_context`). Карточка анонса открыта, его состав — нет.
  Открытой странице каталога и курса — текст для ботов без JavaScript
  (`текст_для_ботов`, learning-services#903).
"""

import frappe
from frappe import _
from frappe.utils import cint
from lms.lms import api as learning_api
from lms.lms import utils as learning

from lms_frappe_app.agent_learning import announcements, permissions
from lms_frappe_app.agent_learning import course_translations as переводы_курса


@frappe.whitelist(allow_guest=True)
def get_course_outline(course: str, progress: bool = False) -> list:
	"""Оглавление Learning — если курс пользователю открыт, иначе `[]`."""
	if not permissions.курс_открыт(course):
		return []
	return learning.get_course_outline(course, progress)


@frappe.whitelist(allow_guest=True)
def get_lesson(course: str, chapter: int, lesson: int) -> dict:
	"""Урок Learning — если курс пользователю открыт, иначе `{}`."""
	if not permissions.курс_открыт(course):
		return {}
	return learning.get_lesson(course, chapter, lesson)


@frappe.whitelist(allow_guest=True)
def get_courses(
	filters: dict | None = None, start: int = 0, limit_page_length: int | str | None = None
) -> list:
	"""Каталог Learning по фильтрам витрины (`_фильтры_каталога`)."""
	фильтры = _фильтры_каталога(filters)
	return [] if фильтры is None else learning.get_courses(фильтры, start, limit_page_length)


@frappe.whitelist(allow_guest=True)
def get_course_count(filters: dict | None = None) -> int:
	"""Число курсов каталога по тем же фильтрам, что `get_courses`."""
	фильтры = _фильтры_каталога(filters)
	return 0 if фильтры is None else learning.get_course_count(фильтры)


@frappe.whitelist(allow_guest=True)
def get_reviews(course: str) -> list:
	"""Отзывы курса — если курс пользователю открыт, иначе `[]`."""
	if not permissions.курс_открыт(course):
		return []
	return learning.get_reviews(course)


@frappe.whitelist(allow_guest=True)
def get_batches(
	filters: dict | None = None,
	start: int = 0,
	order_by: str = "start_date",
	limit_page_length: int | str | None = None,
) -> list:
	"""Группы Learning по фильтрам витрины (`_фильтры_каталога`)."""
	фильтры = _фильтры_каталога(filters, _персонал_групп)
	return [] if фильтры is None else learning.get_batches(фильтры, start, order_by, limit_page_length)


@frappe.whitelist(allow_guest=True)
def get_batch_count(filters: dict | None = None) -> int:
	"""Число групп по тем же фильтрам, что `get_batches`."""
	фильтры = _фильтры_каталога(filters, _персонал_групп)
	return 0 if фильтры is None else learning.get_batch_count(фильтры)


@frappe.whitelist()
def get_chart_data(
	chart_name: str, timegrain: str = "Daily", from_date: str | None = None, to_date: str | None = None
):
	"""График статистики — персоналу."""
	_только_персоналу()
	return learning.get_chart_data(chart_name, timegrain, from_date, to_date)


@frappe.whitelist()
def get_course_completion_data() -> list:
	"""Доли пройденных записей на курс — персоналу."""
	_только_персоналу()
	return learning.get_course_completion_data()


@frappe.whitelist()
def get_chart_details() -> dict:
	"""Счётчики платформы — персоналу."""
	_только_персоналу()
	return learning_api.get_chart_details()


#: Роль Learning, которая ведёт группы: для групп и статистики она — персонал.
ВЕДУЩИЙ_ГРУПП = "Batch Evaluator"


def _персонал_групп(user: str) -> bool:
	return permissions.курсы_без_ограничений(user) or ВЕДУЩИЙ_ГРУПП in frappe.get_roles(user)


def _только_персоналу() -> None:
	if not _персонал_групп(frappe.session.user):
		frappe.throw(frappe._("Not permitted"), frappe.PermissionError)


def _фильтры_каталога(filters, персонал=permissions.курсы_без_ограничений) -> dict | None:
	"""Фильтры вызывающего плюс `published`, кроме вкладки своих записей и
	персонала; `None` — вызывающий просит неопубликованное, ответ пуст."""
	фильтры = dict(frappe.parse_json(filters) or {})
	if фильтры.get("enrolled") or персонал(frappe.session.user):
		return фильтры
	if "published" in фильтры and not cint(фильтры["published"]):
		return None
	фильтры["published"] = 1
	return фильтры


def страница_learning(context) -> None:
	"""Хук `update_website_context`: мета-теги и загрузка страницы SPA Learning."""
	if context.get("boot") is None or "meta" not in context:
		return
	путь = frappe.form_dict.get("app_path") or ""
	if frappe.get_cached_value("User", frappe.session.user, "user_type") != "System User":
		context.boot.pop("frappe_version", None)
	части = путь.split("/")
	if _страница_закрыта(части):
		context.meta = frappe._dict(
			title=context.get("title"),
			image=frappe.db.get_single_value("LMS Settings", "meta_image") or context.get("favicon"),
			description=frappe.db.get_single_value("LMS Settings", "meta_description") or "",
			keywords=frappe.db.get_single_value("LMS Settings", "meta_keywords") or "",
		)
	else:
		context.seo = текст_для_ботов(части)


def _страница_закрыта(части: list[str]) -> bool:
	"""`courses/<курс>/…`, `batches/<группа>`, `batches/details/<группа>` — не открыты пользователю.

	Карточка анонса открыта: название и короткое описание анонса гость видит
	в каталоге, а цели — в карте курса (`public.course_map`); состав анонса —
	`courses/<курс>/…` дальше карточки — закрыт.
	"""
	if len(части) < 2 or части[1] in ("", "new"):
		return False
	if части[0] == "courses":
		if len(части) == 2 and announcements.анонсирован(части[1]):
			return False
		return not _курс_есть_и_открыт(части[1])
	if части[0] == "batches":
		return not _группа_открыта(части[2] if части[1] == "details" and len(части) > 2 else части[1])
	return False


def _курс_есть_и_открыт(course: str) -> bool:
	return not frappe.db.exists("LMS Course", course) or permissions.курс_открыт(course)


def текст_для_ботов(части: list[str]) -> dict | None:
	"""Текст страницы SPA для тех, кто не исполняет JavaScript (learning-services#903).

	SPA рисует страницу скриптом, и поисковый или ИИ-бот без JavaScript видит в
	ней только серверный блок `#seo-content` шаблона Learning: название и
	описание из мета-тегов. Этого мало, чтобы бот нашёл курсы и понял, чему они
	учат. Блок дополняется разделами `{heading, text, items}`; пункт —
	`{text, href, note}`. Каталог — ссылки на курсы каталога гостя
	(`курсы_каталога`; анонс — с пометкой), карточка — короткое описание и
	цели. Зовётся только для открытой страницы; закрыт гостевой доступ к
	Learning — `None`, как пуст и сам каталог. Подписи — строки интерфейса
	`_()`: бот получает их по-русски, сайт отдаёт Frappe русский язык.
	"""
	if not learning.guest_access_allowed():
		return None
	if части == ["courses"]:
		return _каталог_для_ботов()
	if len(части) == 2 and части[0] == "courses" and frappe.db.exists("LMS Course", части[1]):
		return _карточка_для_ботов(части[1])
	return None


def курсы_каталога() -> list[frappe._dict]:
	"""Курсы каталога гостя — опубликованные, анонсы в их числе, — в порядке
	вкладки каталога; название и короткое описание на языке запроса.

	Общий источник блока для ботов и карты курсов (`www/courses_sitemap.py`):
	оба перечисляют одни и те же курсы. Читает базу сам, а не гостевой метод
	Learning `get_courses`. `Why:` у того ограничение частоты по адресу, и
	страница, позвавшая его при отрисовке, после пятисот открытий за час с
	одного адреса отвечала бы 429 целиком — ревью learning-services#903.
	"""
	if not learning.guest_access_allowed():
		return []
	язык = переводы_курса.язык_запроса()
	курсы = frappe.get_all(
		"LMS Course",
		filters={"published": 1},
		fields=["name", "title", "short_introduction", "upcoming", переводы_курса.ПОЛЕ],
		order_by="featured desc, upcoming asc, enrollments desc, creation asc",
	)
	for курс in курсы:
		перевод = переводы_курса.перевод(курс.pop(переводы_курса.ПОЛЕ), язык)
		курс.title = перевод.get("title") or курс.title
		курс.short_introduction = перевод.get("short_introduction") or курс.short_introduction
	return курсы


def _каталог_для_ботов() -> dict:
	пункты = []
	for курс in курсы_каталога():
		пометка = [_("Upcoming course") + "."] if курс.upcoming else []
		пункты.append(
			{
				"text": курс.title,
				"href": learning.get_lms_route(f"courses/{курс.name}"),
				"note": " ".join([*пометка, курс.short_introduction or ""]).strip(),
			}
		)
	return {"sections": [{"heading": _("Courses"), "items": пункты}]}


def _карточка_для_ботов(course: str) -> dict:
	"""Короткое описание и цели курса; у анонса — пометка, что записаться
	пока нельзя. Описание целиком уже в мета-тегах страницы."""
	курс = frappe.db.get_value(
		"LMS Course", course, ["short_introduction", "upcoming", переводы_курса.ПОЛЕ], as_dict=True
	)
	язык = переводы_курса.язык_запроса()
	перевод = переводы_курса.перевод(курс.get(переводы_курса.ПОЛЕ), язык)
	разделы = []
	if курс.upcoming:
		разделы.append(
			{
				"heading": _("Upcoming course"),
				"text": _("The course is in preparation; enrollment is not open yet."),
			}
		)
	if введение := перевод.get("short_introduction") or курс.short_introduction:
		разделы.append({"heading": _("About this course"), "text": введение})
	if цели := announcements.цели_курса(course, язык):
		разделы.append({"heading": _("Course goals"), "items": [{"text": цель} for цель in цели]})
	return {"sections": разделы}


def _группа_открыта(batch: str) -> bool:
	user = frappe.session.user
	if not frappe.db.exists("LMS Batch", batch) or _персонал_групп(user):
		return True
	if frappe.db.get_value("LMS Batch", batch, "published"):
		return True
	return user != "Guest" and bool(
		frappe.db.exists("LMS Batch Enrollment", {"batch": batch, "member": user})
	)
