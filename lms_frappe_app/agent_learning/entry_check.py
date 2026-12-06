# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Входная проверка: когда нужна, какие нити выдать, как разобрать итог (learning-services#871).

Правило держит сервер, а не подсказка агенту: пропуск проверки агентом иначе не отличить от
отказа ученика.
"""

import json

from lms_frappe_app.agent_learning.competencies.evidence import ПРЕДЕЛ_ТЕКСТА

УРОВНИ = ("solid", "partial", "weak", "unchecked")
#: Источники уровня, которые присылает агент; `not_offered` ставит только сервер.
ИСТОЧНИКИ = ("asked", "prior")
СТАТУСЫ = ("done", "declined")
НЕ_ПРОВЕРЕНО = "unchecked"
НЕ_ВЫДАНО = "not_offered"
#: `prior_ref` в схеме — `Data`, то есть varchar(140).
ПРЕДЕЛ_ССЫЛКИ = 140


def состояние(нити: list, ключ_урока: str, первый_ключ: str, записан: bool, курс_начат: bool) -> str:
	"""`none` — проверки нет; `pending` — ждёт итога; `recorded` — итог есть.
	Начавшему курс до появления нитей проверка не нужна."""
	if записан:
		return "recorded"
	if not нити or ключ_урока != первый_ключ or курс_начат:
		return "none"
	return "pending"


def выданные(нити: list, веб: bool, предел: int) -> list[dict]:
	"""Нити для агента в порядке автора; в веб-чате — первые `предел`."""
	return list(нити[:предел] if веб else нити)


def разобрать(нити: list, выдано: list[str], статус: str, итог) -> list[dict]:
	"""Строки итога по всем нитям релиза или `ValueError(<поле>)`.

	`итог` — список `{strand, level, source, prior_ref, note, misconceptions}` или он же
	строкой JSON (тело формы); только по выданным нитям, каждая не больше раза. При `done`
	нужны все выданные; при `declined` пропущенная выданная — `unchecked` от `asked`.
	Невыданная — `unchecked` от `not_offered`.
	"""
	if статус not in СТАТУСЫ:
		raise ValueError("status")
	if isinstance(итог, str):
		try:
			итог = json.loads(итог)
		except ValueError:
			raise ValueError("strands") from None
	if итог is None:
		итог = []
	if not isinstance(итог, list):
		raise ValueError("strands")
	по_ключу = {н["key"]: н for н in нити}
	присланные: dict[str, dict] = {}
	for ответ in итог:
		if not isinstance(ответ, dict):
			raise ValueError("strands")
		ключ = ответ.get("strand")
		if not isinstance(ключ, str) or ключ not in выдано or ключ not in по_ключу or ключ in присланные:
			raise ValueError("strands")
		присланные[ключ] = _строка(по_ключу[ключ], ответ)
	if статус == "done" and set(выдано) - присланные.keys():
		raise ValueError("strands")
	return [
		присланные.get(н["key"]) or _без_ответа(н, "asked" if н["key"] in выдано else НЕ_ВЫДАНО) for н in нити
	]


def _строка(нить: dict, ответ: dict) -> dict:
	ключ = нить["key"]
	уровень, источник = ответ.get("level"), ответ.get("source")
	if уровень not in УРОВНИ:
		raise ValueError(f"strands.{ключ}.level")
	if источник not in ИСТОЧНИКИ:
		raise ValueError(f"strands.{ключ}.source")
	ссылка = _строковое(ответ.get("prior_ref"), f"strands.{ключ}.prior_ref")
	if источник == "prior" and not ссылка:
		raise ValueError(f"strands.{ключ}.prior_ref")
	заблуждения = ответ.get("misconceptions") or []
	допустимые = _заблуждения(нить)
	if not isinstance(заблуждения, list) or not all(
		isinstance(з, str) and з in допустимые for з in заблуждения
	):
		raise ValueError(f"strands.{ключ}.misconceptions")
	return {
		**_без_ответа(нить, источник),
		"level": уровень,
		"prior_ref": ссылка,
		"note": _строковое(ответ.get("note"), f"strands.{ключ}.note"),
		"misconceptions": list(dict.fromkeys(заблуждения)),
	}


def _строковое(значение, поле: str) -> str:
	if значение is None:
		return ""
	if not isinstance(значение, str):
		raise ValueError(поле)
	return значение.strip()


def _заблуждения(нить: dict) -> set:
	"""Ключи заблуждений нити (`weak.misconceptions[].key`)."""
	слабо = нить.get("weak")
	заблуждения = слабо.get("misconceptions") if isinstance(слабо, dict) else None
	return (
		{з.get("key") for з in заблуждения if isinstance(з, dict)} if isinstance(заблуждения, list) else set()
	)


def _без_ответа(нить: dict, источник: str) -> dict:
	return {
		"strand": нить["key"],
		"text": нить.get("text") or "",
		"level": НЕ_ПРОВЕРЕНО,
		"source": источник,
		"prior_ref": "",
		"note": "",
		"misconceptions": [],
	}


def длинное(summary: str, поправка: str, строки: list[dict]) -> tuple[str, int] | None:
	"""Первое поле итога длиннее предела — `(поле, предел)`; все в пределах — `None`."""
	поля = [("summary", summary, ПРЕДЕЛ_ТЕКСТА), ("learner_correction", поправка, ПРЕДЕЛ_ТЕКСТА)]
	for с in строки:
		поля += [
			(f"strands.{с['strand']}.note", с["note"], ПРЕДЕЛ_ТЕКСТА),
			(f"strands.{с['strand']}.prior_ref", с["prior_ref"], ПРЕДЕЛ_ССЫЛКИ),
		]
	return next(((поле, предел) for поле, текст, предел in поля if len(текст) > предел), None)


def блок_ожидания(выдано: list[dict], прошлые: list[dict]) -> dict:
	return {"status": "pending", "strands": выдано, "prior": прошлые}


def блок_итога(запись: dict, строки: list[dict], нити: list, ключ_урока: str) -> dict:
	"""Итог для агента: status (done/declined), recorded_at, release_version, summary, learner_correction,
	strands — строки итога с `this_lesson`: нить действующего релиза с этим ключом указывает текущий урок."""
	уроки = {н["key"]: н.get("lessons") or [] for н in нити}
	return {
		"status": запись["status"],
		"recorded_at": запись["recorded_at"],
		"release_version": запись["release_version"],
		"summary": запись["summary"],
		"learner_correction": запись["learner_correction"],
		"strands": [{**с, "this_lesson": ключ_урока in уроки.get(с["strand"], [])} for с in строки],
	}
