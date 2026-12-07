# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Карта курсов для поисковых и ИИ-ботов: `/courses-sitemap.xml` (learning-services#903).

Страницы курсов — SPA Learning, и карте статического сайта они не известны:
курс публикуется и снимается без выкатки сайта. Карта собирается из базы на
каждый запрос — те же курсы, что видит гость в каталоге: опубликованные, анонсы
в их числе (их карточка открыта, `learning_reads._страница_закрыта`). Закрыт
гостевой доступ к Learning — карта пуста, как и каталог. Её адрес объявлен в
`robots.txt` сайта (`site/generator.py` в learning-services).
"""

import frappe
from frappe.utils import get_url
from lms.lms import utils as learning

no_cache = 1
base_template_path = "www/courses-sitemap.xml"


def get_context(context):
	return {"links": ссылки_курсов()}


def ссылки_курсов() -> list[dict]:
	"""`{loc, lastmod}` каждого курса каталога гостя."""
	if not learning.guest_access_allowed():
		return []
	return [
		{
			"loc": get_url(learning.get_lms_route(f"courses/{курс.name}")),
			"lastmod": f"{курс.modified:%Y-%m-%d}",
		}
		for курс in frappe.get_all(
			"LMS Course", filters={"published": 1}, fields=["name", "modified"], order_by="creation asc"
		)
	]
