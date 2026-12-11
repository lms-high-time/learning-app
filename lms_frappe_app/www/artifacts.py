# Copyright (c) 2026, NikoMusaev and Contributors
# See license.txt
"""«Мои документы»: переход в SPA и выгрузка документа файлом.

Страница документа живёт в SPA Learning — `/lms/documents` (learning-services
#331): там раздел правится по клеткам. Этот адрес
остаётся ради старых ссылок — из веб-чата, из писем, из закладок — и ведёт
туда же, сохраняя курс и документ.

Выгрузка — здесь: markdown для чтения, xlsx, в котором документ продолжают
вести после курса, и PDF — чтобы переслать. PDF печатается из листа, который
отдаёт `preview`: предпросмотр на странице и файл не расходятся. Права те
же, что у чтения методом; файл собирает
`agent_learning.artifacts.document.выгрузка`, лист — `document.лист`.
"""

from urllib.parse import quote

import frappe
from frappe import _

from lms_frappe_app.agent_learning import spaces as пространства
from lms_frappe_app.agent_learning import write_limits as пределы
from lms_frappe_app.agent_learning.artifacts.codes import НЕИЗВЕСТНЫЙ_ФОРМАТ
from lms_frappe_app.agent_learning.artifacts.document import выгрузка, лист
from lms_frappe_app.agent_learning.errors import Отказ
from lms_frappe_app.api import student, контракт, текущий_пользователь

no_cache = 1

СТРАНИЦА = "/lms/documents"
ФОРМАТЫ = ("md", "xlsx", "pdf")


def адрес_в_spa(course: str | None = None, artifact: str | None = None) -> str:
	if course and artifact:
		return f"{СТРАНИЦА}/{quote(course, safe='')}/{quote(artifact, safe='')}"
	if course:
		return f"{СТРАНИЦА}?course={quote(course, safe='')}"
	return СТРАНИЦА


@frappe.whitelist()
def download(course: str, artifact: str, format: str = "md", space: str | None = None):
	"""Отдаёт документ файлом: markdown, книга Excel или PDF — из пространства `space`."""
	пользователь = текущий_пользователь()
	student._требовать_доступ_к_курсу(пользователь, course)
	if format not in ФОРМАТЫ:
		raise Отказ(НЕИЗВЕСТНЫЙ_ФОРМАТ, _("There's no such format"), format=format, formats=list(ФОРМАТЫ))
	if format == "pdf":
		# Только PDF: его печатает wkhtmltopdf, занимая воркер; markdown и книга дешёвые.
		пределы.учесть("выгрузка", "lms_frappe_app.www.artifacts.download:pdf")
	пространство = пространства.пространство_курса(пользователь, course, space)
	frappe.response["filename"], frappe.response["filecontent"] = выгрузка(
		пользователь, course, пространство, artifact, format
	)
	frappe.response["type"] = "download"


@frappe.whitelist()
@контракт
def preview(course: str, artifact: str, space: str | None = None) -> dict:
	"""Лист документа строкой HTML — тот, из которого печатается PDF.

	Страница показывает его в `<iframe sandbox srcdoc>`, а не рисует лист
	заново. `Why:` два рисунка одного листа разъезжаются, и адресат получил
	бы не то, что ученик видел в предпросмотре. Права — как у `download`.
	"""
	пользователь = текущий_пользователь()
	student._требовать_доступ_к_курсу(пользователь, course)
	пространство = пространства.пространство_курса(пользователь, course, space)
	return {"html": лист(пользователь, course, пространство, artifact)}


def get_context(context):
	frappe.local.flags.redirect_location = адрес_в_spa(
		frappe.form_dict.get("course"), frappe.form_dict.get("artifact")
	)
	raise frappe.Redirect
