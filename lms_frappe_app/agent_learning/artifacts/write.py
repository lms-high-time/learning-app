# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Запись в документ ученика: строки и поля раздела, очистка раздела.

Права — у вызывающего: методы API проверяют доступ к курсу и пространство до
записи.
"""

from __future__ import annotations

import json

import frappe
from frappe import _
from frappe.utils import get_datetime

from lms_frappe_app.agent_learning.artifacts import data, edits, fill, news, schema
from lms_frappe_app.agent_learning.artifacts.codes import ОЧИСТКА_С_ЗАПИСЬЮ, ПРАВКА_ЗАПОЛНЕННОГО
from lms_frappe_app.agent_learning.artifacts.course import _блок_схемы
from lms_frappe_app.agent_learning.artifacts.document import _данные, _заполненность, _экземпляр
from lms_frappe_app.agent_learning.errors import Отказ
from lms_frappe_app.agent_learning.oauth_client import агент_запроса


def записать_блок(
	ученик: str,
	course: str,
	пространство: str | None,
	artifact: str,
	key: str,
	rows=None,
	delete_rows=None,
	fields=None,
	clear=False,
	fill_only=False,
	агент: bool | None = None,
) -> dict:
	"""Строки или поля раздела документа ученика — или очистка раздела.

	`fill_only` — только дописать: новые строки и пустые клетки. Удаление,
	очистка и правка заполненного тогда — отказ `artifact_overwrite` со
	списком того, что запись изменила бы (`touched`).

	`агент` — кто пишет (`api.запрос_агента`): `True` — агент, его
	записанные клетки получают отметку «новое от агента» (`news`); `False` —
	сайт, затронутые клетки отметку теряют; `None` — вне запроса, отметки не
	трогаются. Правки ученика для агента (`edits`) — наоборот: их отмечает сайт.

	Контракт — у `api.student.update_artifact`; доступ к курсу и пространство
	проверяет он. Ответ: заполненность документа, чего не хватает разделу
	(`empty_cells`) и ID строк, которые завела запись (`created`).
	"""
	схема, блок = _блок_схемы(course, artifact, key)
	раздел = schema.раздел(блок)
	документ = _экземпляр(ученик, course, схема.slug, пространство, для_записи=True)
	прежние = _данные(документ)
	# Флаги приходят и булевыми из JSON, и строкой из формы.
	очистка = clear in (True, 1, "1", "true")
	только_дописать = fill_only in (True, 1, "1", "true")
	if очистка and только_дописать:
		raise Отказ(
			ПРАВКА_ЗАПОЛНЕННОГО,
			_("Clearing a section isn't allowed in fill-only mode"),
			artifact=схема.slug,
			key=раздел["key"],
			touched=["clear"],
		)
	if очистка:
		if any(значение not in (None, "", [], {}) for значение in (rows, delete_rows, fields)):
			raise Отказ(
				ОЧИСТКА_С_ЗАПИСЬЮ,
				_("Clearing a section takes no values: pass either rows, delete_rows, fields, or clear"),
				artifact=схема.slug,
				key=раздел["key"],
			)
		новые = data.очистить(раздел, прежние)
		созданы = []
	else:
		новые = data.записать(раздел, прежние, rows=rows, delete_rows=delete_rows, fields=fields)
		if только_дописать and (затронуто := data.затронутое(раздел, прежние, новые)):
			raise Отказ(
				ПРАВКА_ЗАПОЛНЕННОГО,
				_("This write changes filled-in values or deletes rows — that's an edit, not fill-only"),
				artifact=схема.slug,
				key=раздел["key"],
				touched=затронуто,
			)
		было = {с["id"] for с in прежние["tables"].get(раздел["key"]) or []}
		созданы = [с["id"] for с in новые["tables"].get(раздел["key"]) or [] if с["id"] not in было]

	# Очистка раздела в документе, которого ещё нет, документ не заводит:
	# результат тот же, что после очистки.
	if документ or not очистка:
		документ = документ or _новый_документ(ученик, course, схема, пространство)
		# Автор для события `artifact_updated`: вне запроса (`None`) — тоже `site`.
		документ.flags.artifact_source = "agent" if агент else "site"
		документ.data = json.dumps(новые, ensure_ascii=False)
		документ.schema_version = схема.name
		документ.save(ignore_permissions=True)
		_отметить(документ, раздел, прежние, новые, агент)
	return {
		"artifact": схема.slug,
		"key": раздел["key"],
		**_заполненность(схема, новые),
		"empty_cells": fill.пустые_клетки(раздел, новые),
		"created": созданы,
	}


def _отметить(документ, раздел: dict, прежние: dict, новые: dict, агент: bool | None) -> None:
	"""Отметки «новое от агента» и правок ученика после записи. Вне запроса (`агент` — `None`:
	консоль, патч) отметки не трогаются: автора у записи нет.

	`Why:` `frappe.db.set_value` после сохранения, а не полем в `save()`:
	изменённое при сохранении поле попадает в журнал `Version`, а журнал
	Frappe отдаёт каждому, кто читает документ (`frappe.desk.form.load.getdoc`,
	`docinfo.versions`), — руководитель увидел бы, что писал агент, мимо
	`permlevel` поля. Строка документа уже заблокирована чтением
	(`_экземпляр(для_записи=True)`), запрос — только когда отметки меняются.

	Время отметки — `modified` этой записи: страница отмечает просмотренным
	документ, который показала, по его `modified` (`отметить_просмотренным`),
	и записанное позже остаётся новым.
	"""
	if агент is None:
		return
	когда = get_datetime(документ.modified).isoformat()
	прежде = {
		поле: news.отметки(документ.get(поле)) for поле in ("agent_cells", "learner_cells", "agent_reads")
	}
	стало = {
		"agent_cells": news.обновить(
			прежде["agent_cells"], *data.изменённые_клетки(раздел, прежние, новые), агент, когда
		)
	}
	# Отсчёт агента начинает и первая его запись. `Why:` документ заводится
	# при записи, и чтение до неё запомнить негде: правки ученика к первому
	# документу курса агент в новом чате пропустил бы. Дальше отсчёт двигает
	# только чтение: запись об остальных правках агенту не говорит.
	if агент and (имя := агент_запроса()):
		стало["agent_reads"] = {имя: когда, **прежде["agent_reads"]}
	# Пока документ не видел ни один агент, отмечать правки не для кого.
	if прежде["agent_reads"]:
		стало["learner_cells"] = edits.обновить(прежде["learner_cells"], раздел, прежние, новые, агент, когда)
	if изменилось := {поле: з for поле, з in стало.items() if з != прежде[поле]}:
		frappe.db.set_value(
			"Agent Student Artifact",
			документ.name,
			{поле: json.dumps(з, ensure_ascii=False) for поле, з in изменилось.items()},
			update_modified=False,
		)


def _новый_документ(ученик: str, course: str, схема, пространство: str | None):
	return frappe.get_doc(
		{
			"doctype": "Agent Student Artifact",
			"student": ученик,
			"course": course,
			"artifact": схема.slug,
			"organization": пространство,
		}
	)
