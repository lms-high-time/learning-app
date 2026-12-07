# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Карта курсов для поисковых и ИИ-ботов: `/courses-sitemap.xml` (learning-services#903).

Каталог и страницы курсов — SPA Learning, и карте статического сайта они не
известны: курс публикуется и снимается без выкатки сайта. Карта собирается из
базы на каждый запрос: каталог и курсы каталога гостя
(`learning_reads.курсы_каталога` — те же, что в блоке для ботов). Закрыт
гостевой доступ к Learning — карта пуста. Её адрес объявлен в `robots.txt`
сайта (`site/generator.py` в learning-services).

Без `lastmod`: Learning раз в час переписывает `modified` каждого курса
статистикой, и дата изменения у всех была бы сегодняшней — боты учатся такую
не читать.
"""

from frappe.utils import get_url
from lms.lms import utils as learning

from lms_frappe_app.agent_learning.learning_reads import курсы_каталога

no_cache = 1
base_template_path = "www/courses-sitemap.xml"


def get_context(context):
	return {"links": ссылки_курсов()}


def ссылки_курсов() -> list[str]:
	"""Полные адреса каталога и каждого его курса; гостевой доступ закрыт — `[]`."""
	if not learning.guest_access_allowed():
		return []
	пути = ["courses", *(f"courses/{курс.name}" for курс in курсы_каталога())]
	return [get_url(learning.get_lms_route(путь)) for путь in пути]
