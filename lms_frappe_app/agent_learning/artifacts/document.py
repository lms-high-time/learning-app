# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Документ ученика по схеме курса: данные, заполненность, блоки наружу.

Документ один на «ученик + курс + схема + пространство» и заводится при
первой записи; до неё чтение отдаёт пустые блоки схемы. Права — у
вызывающего: методы API проверяют доступ к курсу и пространство до чтения.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import frappe
from frappe.utils import get_system_timezone, getdate

from lms_frappe_app.agent_learning.artifacts import data, export, fill, schema
from lms_frappe_app.agent_learning.artifacts.course import _действующая_схема, _схемы_курса


def _с_поясом(момент: datetime) -> str:
	"""ISO 8601 со смещением пояса сайта — как время у квиза.

	`Why:` Frappe хранит время наивным, в поясе сайта; браузер прочёл бы
	строку без смещения в своём поясе, и «Мои документы» сдвигали время
	изменения на разницу поясов, а около полуночи — и день
	(learning-services#462).
	"""
	return момент.replace(tzinfo=ZoneInfo(get_system_timezone())).isoformat()


def _экземпляр(ученик: str, course: str, artifact: str, пространство: str | None):
	"""Документ ученика по этой схеме в пространстве (`None` — личное), если он уже заполнялся."""
	имя = frappe.db.get_value(
		"Agent Student Artifact",
		{
			"student": ученик,
			"course": course,
			"artifact": artifact,
			"organization": пространство or ("is", "not set"),
		},
	)
	return frappe.get_doc("Agent Student Artifact", имя) if имя else None


def _данные(экземпляр) -> dict:
	"""Строки и поля документа ученика; нет документа — пустые."""
	return data.данные(экземпляр.data if экземпляр else None)


def _блок_заполнен(блок, данные: dict) -> bool:
	return fill.заполнен(schema.раздел(блок), данные)


def _заполненность(схема, данные: dict | None = None) -> dict:
	"""Сколько блоков у схемы и сколько из них заполнено (`fill.заполнен`)."""
	данные = данные or data.данные(None)
	return {
		"blocks_total": len(схема.blocks),
		"blocks_filled": sum(1 for блок in схема.blocks if _блок_заполнен(блок, данные)),
	}


def состояния_разделов(схема, данные: dict | None = None) -> list[dict]:
	"""Разделы документа по порядку схемы: ключ, название и состояние
	(`fill.состояние`: `done`, `draft` или `empty`)."""
	данные = данные or data.данные(None)
	return [
		{"key": р["key"], "title": р["title"], "state": fill.состояние(р, данные)}
		for р in (schema.раздел(блок) for блок in схема.blocks)
	]


def кратко(схема, блок, данные: dict | None = None) -> dict:
	"""Краткий блок: документ, ключ, название и описание для ученика; с данными
	ученика — ещё `filled`."""
	итог = {
		"artifact": схема.slug,
		"key": блок.block_key,
		"title": блок.title,
		"description": блок.description or None,
	}
	if данные is not None:
		итог["filled"] = _блок_заполнен(блок, данные)
	return итог


def _блок(блок, данные: dict) -> dict:
	"""Блок схемы с данными ученика: колонки, цепочка (`chain`, если задана),
	строки (`items`, у `many`) или поля (`values`, у `one`), заполненность и
	чего не хватает."""
	раздел = schema.раздел(блок)
	итог = {
		"key": раздел["key"],
		"title": раздел["title"],
		"description": раздел["description"],
		"lesson": раздел["lesson"],
		"rows": раздел["rows"],
		"columns": раздел["columns"],
	}
	if "chain" in раздел:
		итог["chain"] = раздел["chain"]
	if раздел["rows"] == schema.МНОГО:
		итог["items"] = data.строки(раздел, данные)
	else:
		итог["values"] = data.поля(раздел, данные)
	итог["filled"] = fill.заполнен(раздел, данные)
	итог["empty_cells"] = fill.пустые_клетки(раздел, данные)
	return итог


def _данные_курса(ученик: str, course: str, пространство: str | None) -> dict[str, dict]:
	"""Данные всех документов ученика по курсу в пространстве — по ключу документа, одним запросом."""
	return {
		запись.artifact: data.данные(запись.data)
		for запись in frappe.get_all(
			"Agent Student Artifact",
			filters={
				"student": ученик,
				"course": course,
				"organization": пространство or ("is", "not set"),
			},
			fields=["artifact", "data"],
		)
	}


def _перечень_артефактов(ученик: str, course: str, пространство: str | None) -> list[dict]:
	записи = frappe.get_all(
		"Agent Student Artifact",
		filters={
			"student": ученик,
			"course": course,
			"organization": пространство or ("is", "not set"),
		},
		fields=["artifact", "data", "modified"],
	)
	данные = {з.artifact: data.данные(з.data) for з in записи}
	# Когда документ менялся — тот же `modified`, что у документа целиком;
	# «Мои документы» показывают его в строке (learning-services#462).
	изменён = {з.artifact: з.modified for з in записи}
	return [
		{
			"artifact": схема.slug,
			"title": схема.title,
			"purpose": схема.purpose or None,
			"modified": _с_поясом(изменён[схема.slug]) if схема.slug in изменён else None,
			**сводка_разделов(схема, данные.get(схема.slug)),
		}
		for схема in _схемы_курса(course)
	]


def сводка_разделов(схема, данные: dict | None = None) -> dict:
	"""Заполненность документа и состояние его разделов — из одного прохода по
	разделам (`состояния_разделов`).

	Состояние разделов — чтобы список рисовал те же сегменты, что голова
	документа, а не «Готово 0 из 6» у исписанного документа
	(learning-services#953)."""
	разделы = состояния_разделов(схема, данные)
	return {
		"blocks_total": len(разделы),
		"blocks_filled": sum(1 for р in разделы if р["state"] == fill.ГОТОВ),
		"blocks": разделы,
	}


def _артефакт_целиком(ученик: str, course: str, пространство: str | None, artifact: str) -> dict:
	"""Документ с блоками в порядке схемы и «Коротко» (`summary`, если задано).
	Блок или колонка, убранные из схемы, не показываются, но данные остаются в
	базе — вернутся вместе с ними."""
	схема = _действующая_схема(course, artifact)
	экземпляр = _экземпляр(ученик, course, схема.slug, пространство)
	данные = _данные(экземпляр)
	коротко = schema.коротко_схемы(схема)
	итог = {
		"course": course,
		"artifact": схема.slug,
		"title": схема.title,
		"purpose": схема.purpose or None,
		# Когда документ менялся и сколько раз сохранялся — по журналу `Version`,
		# который Frappe ведёт у документа ученика (`track_changes`). История
		# наружу не выходит, только её длина (learning-services#342).
		"modified": _с_поясом(экземпляр.modified) if экземпляр else None,
		"version": frappe.db.count(
			"Version", {"ref_doctype": "Agent Student Artifact", "docname": экземпляр.name}
		)
		if экземпляр
		else 0,
		"blocks": [_блок(блок, данные) for блок in схема.blocks],
	}
	if коротко:
		итог["summary"] = коротко
	return итог


def _блоки_урока(ученик: str, курс: str, lesson: str, пространство: str | None) -> list[dict]:
	"""Блоки документов курса, привязанные к уроку, — краткие, с заполненностью ученика."""
	по_схемам = [
		(схема, [блок for блок in схема.blocks if блок.lesson == lesson]) for схема in _схемы_курса(курс)
	]
	# Данные читаются, только если уроку вообще принадлежит хоть один блок.
	данные = _данные_курса(ученик, курс, пространство) if any(свои for _, свои in по_схемам) else {}
	return [
		кратко(схема, блок, данные.get(схема.slug) or data.данные(None))
		for схема, свои in по_схемам
		for блок in свои
	]


def _пустые_блоки_урока(ученик: str, курс: str, lesson: str, пространство: str | None) -> list[dict]:
	"""Блоки документа, которые собирают на этом уроке, а они не заполнены.

	Предупреждение, а не отказ: урок засчитывает квиз, а не документ
	(решение владельца, learning-services#296).
	"""
	return [блок for блок in _блоки_урока(ученик, курс, lesson, пространство) if not блок["filled"]]


def выгрузка(
	ученик: str, course: str, пространство: str | None, artifact: str, формат: str, язык: str | None = None
) -> tuple[str, bytes | str]:
	"""Документ файлом — имя и содержимое: markdown (`md`), книга Excel
	(`xlsx`) или PDF листа (`pdf`, из того же HTML, что `лист`).

	`язык` — подписей выгрузки (`export`); без него — язык запроса. Формат
	проверяет вызывающий: здесь неизвестный — ошибка кода, а не отказ."""
	схема = _действующая_схема(course, artifact)
	экземпляр = _экземпляр(ученик, course, схема.slug, пространство)
	данные = _данные(экземпляр)
	разделы = [schema.раздел(блок) for блок in схема.blocks]
	if формат == "xlsx":
		return f"{схема.slug}.xlsx", export.книга_xlsx(разделы, данные, язык)
	if формат == "pdf":
		from frappe.utils.pdf import get_pdf

		html = _html_листа(ученик, course, схема, экземпляр, разделы, данные, язык)
		return f"{схема.slug}.pdf", get_pdf(html, dict(export.ПАРАМЕТРЫ_PDF))
	if формат == "md":
		return f"{схема.slug}.md", export.собрать_markdown(схема.title, разделы, данные, язык)
	raise ValueError(f"Неизвестный формат выгрузки: {формат}")


def лист(ученик: str, course: str, пространство: str | None, artifact: str, язык: str | None = None) -> str:
	"""Документ листом — страница HTML, из которой собирается и PDF
	(`export.собрать_html`): предпросмотр показывает ровно то, что получит адресат."""
	схема = _действующая_схема(course, artifact)
	экземпляр = _экземпляр(ученик, course, схема.slug, пространство)
	разделы = [schema.раздел(блок) for блок in схема.blocks]
	return _html_листа(ученик, course, схема, экземпляр, разделы, _данные(экземпляр), язык)


def _html_листа(ученик: str, course: str, схема, экземпляр, разделы: list[dict], данные: dict, язык) -> str:
	"""Лист документа: автор — полное имя ученика, дата — когда документ менялся.

	`Why:` дата изменения, а не выгрузки: она говорит адресату, насколько
	свежи ответы, и не меняет лист, пока не меняется документ, — предпросмотр
	сегодня и PDF завтра совпадают. Документа ещё нет — сегодняшняя дата.
	"""
	return export.собрать_html(
		схема.title,
		разделы,
		данные,
		автор=frappe.db.get_value("User", ученик, "full_name"),
		дата=getdate(экземпляр.modified if экземпляр else None),
		курс=frappe.db.get_value("LMS Course", course, "title"),
		коротко=schema.коротко_схемы(схема),
		язык=язык,
	)
