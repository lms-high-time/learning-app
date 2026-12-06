# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Входная проверка: когда нужна, какие нити выдать, как разобрать итог (learning-services#871).

Правило держит сервер, а не подсказка агенту: пропуск проверки агентом иначе не отличить от
отказа ученика.
"""

import json

import frappe

ПРОВЕРКА = "Agent Entry Check"
НИТЬ = "Agent Entry Check Strand"

УРОВНИ = ("solid", "partial", "weak", "unchecked")
#: Источники уровня, которые присылает агент; `not_offered` ставит только сервер.
ИСТОЧНИКИ = ("asked", "prior")
СТАТУСЫ = ("done", "declined")
НЕ_ПРОВЕРЕНО = "unchecked"
НЕ_ВЫДАНО = "not_offered"
#: Предел длины свободного текста итога: `summary`, `learner_correction`, `note`.
ПРЕДЕЛ_ТЕКСТА = 1000
#: `prior_ref` в схеме — `Data`, то есть varchar(140).
ПРЕДЕЛ_ССЫЛКИ = 140


def состояние(нити: list, записан: bool, курс_начат: bool) -> str:
	"""`none` — проверки нет; `pending` — ждёт итога; `recorded` — итог есть.

	Проверка ждёт итога, пока курс не начат и итога нет, — на любом уроке курса; итог — по любому
	открытому занятию курса.
	`Why:` порядок уроков внутри курса сервер не держит; проверка только на первом уроке
	обходилась бы отметкой во втором. Начавшему курс до появления нитей проверка не нужна.
	"""
	if записан:
		return "recorded"
	if not нити or курс_начат:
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
	ссылка = текст(ответ.get("prior_ref"), f"strands.{ключ}.prior_ref")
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
		"note": текст(ответ.get("note"), f"strands.{ключ}.note"),
		"misconceptions": list(dict.fromkeys(заблуждения)),
	}


def текст(значение, поле: str) -> str:
	"""Свободный текст итога без краевых пробелов; не передан — пустая строка; не строка —
	`ValueError(поле)`."""
	if значение is None:
		return ""
	if not isinstance(значение, str):
		raise ValueError(поле)
	return значение.strip()


def _заблуждения(нить: dict) -> set:
	"""Ключи заблуждений нити (`weak.misconceptions[].key`)."""
	return set(_заблуждения_по_порядку(нить))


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


def итог(ученик: str, курс: str) -> tuple[dict, list[dict]] | None:
	"""Записанный итог ученика по курсу и его строки по порядку; нет — `None`. Архивный итог не
	находится: ученик у него стёрт."""
	запись = frappe.db.get_value(
		ПРОВЕРКА,
		{"student": ученик, "course": курс},
		["name", "status", "recorded_at", "release_version", "summary", "learner_correction"],
		as_dict=True,
	)
	if not запись:
		return None
	строки = frappe.get_all(
		НИТЬ,
		filters={"parenttype": ПРОВЕРКА, "parent": запись.name},
		fields=["strand", "text", "level", "source", "prior_ref", "note", "misconceptions"],
		order_by="idx asc",
	)
	return (
		{
			"status": запись.status,
			"recorded_at": _дата(запись.recorded_at),
			"release_version": запись.release_version,
			"summary": запись.summary or "",
			"learner_correction": запись.learner_correction or "",
		},
		[
			{
				"strand": с.strand,
				"text": с.text or "",
				"level": с.level,
				"source": с.source,
				"prior_ref": с.prior_ref or "",
				"note": с.note or "",
				"misconceptions": _список(с.misconceptions),
			}
			for с in строки
		],
	)


def записать(
	занятие, релиз: str, версия: int, статус: str, summary: str, поправка: str, строки: list[dict]
) -> None:
	"""Итог проверки по занятию — строками `разобрать`, с версией релиза и отметкой веб-чата."""
	frappe.get_doc(
		{
			"doctype": ПРОВЕРКА,
			"student": занятие.student,
			"course": занятие.course,
			"session": занятие.name,
			"release": релиз,
			"release_version": версия,
			"status": статус,
			"web_chat": 1 if занятие.web_chat else 0,
			"summary": summary,
			"learner_correction": поправка,
			"strands": [{**с, "misconceptions": json.dumps(с["misconceptions"])} for с in строки],
		}
	).insert(ignore_permissions=True)


def записан(ученик: str, курс: str) -> bool:
	return bool(frappe.db.exists(ПРОВЕРКА, {"student": ученик, "course": курс}))


def курс_начат(ученик: str, курс: str) -> bool:
	"""Есть урок курса с отметкой или пройденный: `started_at` прохождения ставит первая отметка
	не `open`, а не старт урока; `passed_at` — зачёт урока, и без отметок тоже. Одна выборка."""
	return bool(
		frappe.get_all(
			"Agent Lesson Run",
			filters={"student": ученик, "course": курс},
			or_filters={"started_at": ("is", "set"), "passed_at": ("is", "set")},
			pluck="name",
			limit=1,
		)
	)


#: Сколько итогов других курсов уходит в блок ожидания. `Why:` блок едет в каждый старт урока,
#: пока проверка ждёт итога; без предела он рос бы с числом курсов ученика.
ПРОШЛЫХ = 5


def прошлые(ученик: str, курс: str) -> list[dict]:
	"""Итоги ученика по другим курсам — `ПРОШЛЫХ` последних, свежие вперёд: `{course, course_title, recorded_at, status,
	summary, strands: [{text, level, note}]}`. Строки и названия курсов — по выборке на все итоги."""
	записи = frappe.get_all(
		ПРОВЕРКА,
		filters={"student": ученик, "course": ("!=", курс)},
		fields=["name", "course", "recorded_at", "status", "summary"],
		order_by="recorded_at desc, name desc",
		limit=ПРОШЛЫХ,
	)
	if not записи:
		return []
	строки: dict[str, list[dict]] = {}
	for с in frappe.get_all(
		НИТЬ,
		filters={"parenttype": ПРОВЕРКА, "parent": ("in", [з.name for з in записи])},
		fields=["parent", "text", "level", "note"],
		order_by="parent asc, idx asc",
	):
		строки.setdefault(с.parent, []).append({"text": с.text or "", "level": с.level, "note": с.note or ""})
	названия = dict(
		frappe.get_all(
			"LMS Course",
			filters={"name": ("in", list({з.course for з in записи}))},
			fields=["name", "title"],
			as_list=True,
		)
	)
	return [
		{
			"course": з.course,
			"course_title": названия.get(з.course),
			"recorded_at": _дата(з.recorded_at),
			"status": з.status,
			"summary": з.summary or "",
			"strands": строки.get(з.name, []),
		}
		for з in записи
	]


def _дата(значение) -> str | None:
	return значение.isoformat() if значение else None


def _список(значение) -> list:
	"""JSON-поле строкой или уже разобранное; не список — `[]`."""
	if isinstance(значение, str):
		try:
			значение = json.loads(значение)
		except ValueError:
			return []
	return значение if isinstance(значение, list) else []


def сводка(итоги: list[dict], строки: list[dict], нити: list) -> dict:
	"""Сводка итогов курса без учеников — только счёт: `records`, `declined` и по нитям действующего
	релиза в порядке автора — сколько строк на каждом уровне и сколько раз отмечено каждое
	заблуждение нити. Строки нитей и заблуждений, которых в релизе уже нет, в разбивку не идут.

	`итоги` — `{name, status}`, `строки` — `{strand, level, misconceptions}` этих итогов.
	"""
	по_нитям = {}
	for н in нити:
		по_нитям[н["key"]] = {
			"key": н["key"],
			"text": н.get("text") or "",
			**dict.fromkeys(УРОВНИ, 0),
			"misconceptions": {з: 0 for з in _заблуждения_по_порядку(н)},
		}
	for с in строки:
		if not (нить := по_нитям.get(с["strand"])) or с["level"] not in УРОВНИ:
			continue
		нить[с["level"]] += 1
		for з in с["misconceptions"]:
			if isinstance(з, str) and з in нить["misconceptions"]:
				нить["misconceptions"][з] += 1
	return {
		"records": len(итоги),
		"declined": sum(1 for и in итоги if и["status"] == "declined"),
		"strands": [
			{**н, "misconceptions": [{"key": з, "count": счёт} for з, счёт in н["misconceptions"].items()]}
			for н in по_нитям.values()
		],
	}


def _заблуждения_по_порядку(нить: dict) -> list[str]:
	"""Ключи заблуждений нити в порядке автора."""
	слабо = нить.get("weak")
	заблуждения = слабо.get("misconceptions") if isinstance(слабо, dict) else None
	if not isinstance(заблуждения, list):
		return []
	return [з["key"] for з in заблуждения if isinstance(з, dict) and isinstance(з.get("key"), str)]


def итоги_курса(курс: str) -> tuple[list[dict], list[dict]]:
	"""Итоги курса для `сводка`: живые итоги (`name`, `status`) и строки их нитей (`strand`, `level`,
	`misconceptions`) — по выборке. Архивные (после сброса прогресса, ученик стёрт) не входят: они
	относятся к прохождению курса, которое начато заново."""
	итоги = frappe.get_all(
		ПРОВЕРКА, filters={"course": курс, "student": ("is", "set")}, fields=["name", "status"]
	)
	if not итоги:
		return [], []
	строки = frappe.get_all(
		НИТЬ,
		filters={"parenttype": ПРОВЕРКА, "parent": ("in", [и.name for и in итоги])},
		fields=["strand", "level", "misconceptions"],
	)
	return итоги, [{**с, "misconceptions": _список(с.misconceptions)} for с in строки]
