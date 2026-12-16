# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""«Новое от агента»: какие клетки документа записал агент и что из этого
ученик ещё не видел на сайте (learning-services#953).

Отметки живут у документа ученика в поле `agent_cells` — словарь «ключ
клетки (`data.клетка`) → когда агент её записал» (ISO 8601, время сайта);
когда ученик отметил записанное просмотренным — в поле `seen_at`. Здесь —
только словари и время, без базы: обновить отметки после записи, отобрать
новое для страницы, подрезать просмотренное.
"""

from __future__ import annotations

import json
from datetime import datetime

from lms_frappe_app.agent_learning.artifacts import data
from lms_frappe_app.agent_learning.artifacts.schema import МНОГО
from lms_frappe_app.agent_learning.artifacts.values import пусто


def отметки(сырые) -> dict[str, str]:
	"""Поле `agent_cells` — словарём; пустое или испорченное — пустой."""
	if isinstance(сырые, str):
		try:
			сырые = json.loads(сырые) if сырые.strip() else {}
		except ValueError:
			сырые = {}
	if not isinstance(сырые, dict):
		return {}
	return {str(к): str(в) for к, в in сырые.items() if isinstance(в, str)}


def обновить(
	прежние: dict[str, str], записанные: list[str], опустевшие: list[str], агент: bool, когда: str
) -> dict[str, str]:
	"""Отметки после записи (`data.изменённые_клетки`).

	Агент отмечает записанные клетки временем `когда`; запись с сайта снимает
	отметку с клеток, которые изменила. Опустевшая клетка теряет отметку при
	любой записи: нового в ней нет.
	"""
	итог = dict(прежние)
	for ключ in опустевшие:
		итог.pop(ключ, None)
	for ключ in записанные:
		if агент:
			итог[ключ] = когда
		else:
			итог.pop(ключ, None)
	return итог


def время(значение: str | None) -> datetime | None:
	"""Время отметки; не время — `None`."""
	try:
		return datetime.fromisoformat(значение)
	except (TypeError, ValueError):
		return None


def _новее(значение: str, порог: datetime | None) -> bool:
	момент = время(значение)
	return момент is not None and (порог is None or момент > порог)


def новое(разделы: list[dict], д: dict, сырые, просмотрено: datetime | None) -> list[dict]:
	"""Клетки, которые агент записал после просмотра (`просмотрено`; не было
	просмотра — все отмеченные): `{block, row, column}` в порядке документа —
	разделы и колонки по схеме, строки по порядку. У раздела `one` `row` —
	`null`.

	Только непустые клетки разделов и колонок действующей схемы: убранная из
	схемы колонка не показывается, и метку ставить некуда.
	"""
	свежие = {к for к, в in отметки(сырые).items() if _новее(в, просмотрено)}
	if not свежие:
		return []
	итог = []
	for раздел in разделы:
		ряды = (
			[(с["id"], с) for с in data.строки(раздел, д)]
			if раздел["rows"] == МНОГО
			else [(None, data.поля(раздел, д))]
		)
		for id_строки, значения in ряды:
			итог += [
				{"block": раздел["key"], "row": id_строки, "column": к["key"]}
				for к in раздел["columns"]
				if data.клетка(раздел["key"], id_строки, к["key"]) in свежие
				and not пусто(значения.get(к["key"]))
			]
	return итог


def подрезать(сырые, до: datetime) -> dict[str, str]:
	"""Отметки новее `до`: просмотренное ученику больше не нужно.

	`Why:` дизайну нужна не история «кто что писал», а что нового с
	последнего просмотра; без подрезки поле росло бы с каждой записью агента.
	Отметка, записанная позже просмотра (агент писал, пока ученик нажимал
	кнопку), остаётся.
	"""
	return {к: в for к, в in отметки(сырые).items() if _новее(в, до)}
