# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Документ ученика по схеме курса: данные, заполненность, блоки наружу.

Документ один на «ученик + курс + схема + пространство» и заводится при
первой записи; до неё чтение отдаёт пустые блоки схемы. Права — у
вызывающего: методы API проверяют доступ к курсу и пространство до чтения.
"""

from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import frappe
from frappe.utils import get_datetime, get_system_timezone, getdate, now_datetime

from lms_frappe_app.agent_learning.artifacts import data, edits, export, fill, news, schema
from lms_frappe_app.agent_learning.artifacts.course import (
	_действующая_версия,
	_действующая_схема,
	_схемы_курса,
)


def _с_поясом(момент: datetime) -> str:
	"""ISO 8601 со смещением пояса сайта — как время у квиза.

	`Why:` Frappe хранит время наивным, в поясе сайта; браузер прочёл бы
	строку без смещения в своём поясе, и «Мои документы» сдвигали время
	изменения на разницу поясов, а около полуночи — и день
	(learning-services#462).
	"""
	return момент.replace(tzinfo=ZoneInfo(get_system_timezone())).isoformat()


def _экземпляр(ученик: str, course: str, artifact: str, пространство: str | None, для_записи: bool = False):
	"""Документ ученика по этой схеме в пространстве (`None` — личное), если он уже заполнялся.

	`для_записи` — читается с блокировкой строки до конца транзакции. `Why:`
	запись документа сохраняет его целиком, и прочитанные до неё отметки
	агента и время просмотра (`отметить_просмотренным`) затёрли бы то, что
	успел записать просмотр между чтением и сохранением.
	"""
	имя = frappe.db.get_value(
		"Agent Student Artifact",
		{
			"student": ученик,
			"course": course,
			"artifact": artifact,
			"organization": пространство or ("is", "not set"),
		},
	)
	return frappe.get_doc("Agent Student Artifact", имя, for_update=для_записи) if имя else None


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
	отметка раздела для себя (`private`, если стоит), строки (`items`, у `many`)
	или поля (`values`, у `one`), заполненность и чего не хватает."""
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
	if "private" in раздел:
		итог["private"] = True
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
		slug: data.данные(запись.data) for slug, запись in _записи_курса(ученик, course, пространство).items()
	}


def _записи_курса(
	ученик: str, course: str, пространство: str | None, новое: bool = False
) -> dict[str, frappe._dict]:
	"""Документы ученика по курсу в пространстве — по ключу документа, одним
	запросом; с `новое` — ещё отметки агента для `new_since_visit` (`_новое`)."""
	return {
		запись.artifact: запись
		for запись in frappe.get_all(
			"Agent Student Artifact",
			filters={
				"student": ученик,
				"course": course,
				"organization": пространство or ("is", "not set"),
			},
			fields=["artifact", "data", *(("agent_cells", "seen_at") if новое else ())],
		)
	}


def _перечень_артефактов(
	ученик: str, course: str, пространство: str | None, новое: bool = False
) -> list[dict]:
	"""Документы курса ученика: заполненность и состояние разделов; с
	`новое` — ещё `new_since_visit`, сколько ответов агент записал после
	просмотра на сайте (`news.новое`). Отметки читаются той же выборкой."""
	записи = {
		з.artifact: з
		for з in frappe.get_all(
			"Agent Student Artifact",
			filters={
				"student": ученик,
				"course": course,
				"organization": пространство or ("is", "not set"),
			},
			fields=["artifact", "data", "modified", *(("agent_cells", "seen_at") if новое else ())],
		)
	}
	итог = []
	for схема in _схемы_курса(course):
		запись = записи.get(схема.slug)
		данные = data.данные(запись.data if запись else None)
		документ = {
			"artifact": схема.slug,
			"title": схема.title,
			"purpose": схема.purpose or None,
			# Когда документ менялся — тот же `modified`, что у документа
			# целиком; «Мои документы» показывают его в строке
			# (learning-services#462).
			"modified": _с_поясом(запись.modified) if запись else None,
			**сводка_разделов(схема, данные),
		}
		if новое:
			документ["new_since_visit"] = len(_новое(схема, данные, запись)) if запись else 0
		итог.append(документ)
	return итог


def _новое(схема, данные: dict, запись) -> list[dict]:
	"""Что агент записал в документ после просмотра на сайте (`news.новое`)."""
	return news.новое(
		[schema.раздел(блок) for блок in схема.blocks], данные, запись.agent_cells, запись.seen_at
	)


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


def _артефакт_целиком(
	ученик: str,
	course: str,
	пространство: str | None,
	artifact: str,
	новое: bool = False,
	агент: str | None = None,
) -> dict:
	"""Документ с блоками в порядке схемы и «Коротко» (`summary`, если задано);
	с `новое` — ещё `new_since_visit`: клетки, которые агент записал после
	просмотра на сайте; агенту (`агент` — `oauth_client.агент_запроса`) —
	`changed_by_learner`: что ученик поправил сам с прошлого чтения этим
	агентом, и это чтение запоминается (`_правки_ученика`). Блок или колонка, убранные из схемы, не показываются,
	но данные остаются в базе — вернутся вместе с ними."""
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
	if новое:
		итог["new_since_visit"] = _новое(схема, данные, экземпляр) if экземпляр else []
	if агент and экземпляр and (правки := _правки_ученика(схема, данные, экземпляр, агент)):
		итог["changed_by_learner"] = правки
	if коротко:
		итог["summary"] = коротко
	return итог


def _правки_ученика(схема, данные: dict, экземпляр, агент: str) -> list[dict]:
	"""Что ученик поправил с прошлого чтения этим агентом (`edits`); чтение
	запоминается. Первое чтение — сравнивать не с чем, пусто.

	Время чтения — `modified` прочитанного, а не часы: правка, записанная,
	пока ответ шёл к агенту, остаётся новой. Строка блокируется, поля
	перечитываются: одновременные чтения двух агентов и запись с сайта не
	затирают друг друга. Без `modified` и `save()` — как у просмотра
	(`отметить_просмотренным`).
	"""
	прежнее = news.время(news.отметки(экземпляр.agent_reads).get(агент))
	прочитано = get_datetime(экземпляр.modified)
	if прежнее and прежнее >= прочитано:
		return []
	запись = frappe.db.get_value(
		"Agent Student Artifact",
		{"name": экземпляр.name, "student": экземпляр.student},
		["agent_reads", "learner_cells"],
		as_dict=True,
		for_update=True,
	)
	if not запись:
		return []
	чтения, отметки = edits.прочитано(запись.agent_reads, запись.learner_cells, агент, прочитано)
	frappe.db.set_value(
		"Agent Student Artifact",
		экземпляр.name,
		{
			"agent_reads": json.dumps(чтения, ensure_ascii=False),
			"learner_cells": json.dumps(отметки, ensure_ascii=False),
		},
		update_modified=False,
	)
	if not прежнее:
		return []
	разделы = [schema.раздел(блок) for блок in схема.blocks]
	return edits.с_прошлого_чтения(разделы, данные, экземпляр.learner_cells, прежнее)


def отметить_просмотренным(
	ученик: str, course: str, пространство: str | None, artifact: str, показан: datetime | None = None
) -> tuple:
	"""Ученик посмотрел записанное агентом: `seen_at` — `modified` документа,
	который показала страница (`показан`; без него — сейчас), просмотренные
	отметки подрезаются (`news.подрезать`). Время просмотра назад не идёт и не
	уходит дальше «сейчас». Возвращает ключ документа и время просмотра;
	документа ещё нет — время `None`, и ничего не заводится.

	`Why:` по `modified` показанного, а не по часам сервера: агент мог
	записать между чтением страницы и нажатием кнопки, и ученик этого не
	видел. Отметка агента несёт `modified` своей записи (`write._отметить`) —
	записанное позже показанного остаётся новым.

	`Why:` `frappe.db.set_value` без `modified`, а не `save()`: сохранение
	добавило бы запись в журнал `Version` (`version` документа), сдвинуло бы
	«изменён» в списке и разослало бы `artifact_updated` — а страница
	показала бы «Агент дописал» на собственный просмотр.
	"""
	_, ключ = _действующая_версия(course, artifact)
	чей = {
		"student": ученик,
		"course": course,
		"artifact": ключ,
		"organization": пространство or ("is", "not set"),
	}
	имя = frappe.db.get_value("Agent Student Artifact", чей)
	# Блокировка — по ключу найденной строки, как у записи
	# (`_экземпляр(для_записи=True)`): иначе отметка агента, записанная между
	# чтением и записью просмотра, пропала бы вместе с подрезкой. `Why:` не
	# выборкой по одному условию: та блокировала бы по вторичному индексу
	# документы ученика во всех пространствах, а без документа — промежуток
	# индекса. Условие повторяется рядом с ключом: строку, которую между двумя
	# чтениями отвязали от ученика (`reset_student_progress` в архив), просмотр
	# не трогает.
	запись = (
		frappe.db.get_value(
			"Agent Student Artifact",
			{"name": имя, **чей},
			["name", "agent_cells", "seen_at"],
			as_dict=True,
			for_update=True,
		)
		if имя
		else None
	)
	if not запись:
		return ключ, None
	сейчас = now_datetime()
	просмотрено = min(показан, сейчас) if показан else сейчас
	if запись.seen_at:
		просмотрено = max(просмотрено, запись.seen_at)
	frappe.db.set_value(
		"Agent Student Artifact",
		запись.name,
		{
			"seen_at": просмотрено,
			"agent_cells": json.dumps(news.подрезать(запись.agent_cells, просмотрено), ensure_ascii=False),
		},
		update_modified=False,
	)
	return ключ, просмотрено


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

		html = _html_листа(ученик, course, схема, экземпляр, разделы, данные, язык, pdf=True)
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


def _html_листа(
	ученик: str, course: str, схема, экземпляр, разделы: list[dict], данные: dict, язык, pdf: bool = False
) -> str:
	"""Лист документа: автор — полное имя ученика, дата — когда документ менялся.
	`pdf` — лист для печати: шрифт внутри страницы (`export.собрать_html`).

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
		pdf=pdf,
	)
