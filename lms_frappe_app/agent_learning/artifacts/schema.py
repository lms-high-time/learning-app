# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Схема документа: раздел релиза — блок документа.

Раздел — `{key, title, description, lesson, rows, columns}`, та же форма,
что у раздела документа в релизе. `rows` — `one` (раздел заполняется один
раз, его колонки — поля документа) или `many` (строки). Колонка —
`{key, title, required}`: `required` — `true`, `false` или
`{"if_column": <колонка того же раздела>}` — обязательна, когда та непуста.
Значение клетки и поля — текст.

Вид документа (learning-services#940) — необязательные ключи, каждый есть,
только когда задан: у колонки `group` — название группы, в которую автор
поместил колонку, — и `short` — её короткая подпись; у раздела `many` —
`chain: {who: <колонка>}`: колонка, где записано, кто действует в строке,
строки раздела по порядку составляют цепочку; у документа — «Коротко»
(`проверить_коротко`).

`private: true` у раздела (learning-services#969) — раздел для себя: в лист,
который уходит получателю, он не попадает (`export.собрать_html`).
"""

from __future__ import annotations

import json
import re

from lms_frappe_app.agent_learning.artifacts.codes import НЕВЕРНАЯ_СХЕМА
from lms_frappe_app.agent_learning.errors import Отказ

ОДИН = "one"
МНОГО = "many"
ВИДЫ_РАЗДЕЛОВ = (ОДИН, МНОГО)

#: Ключ документа, раздела и колонки. `Why:` его же читает проверка релиза
#: (`releases.checks`) и компилятор курса — разбором этого модуля, поэтому
#: присваивание верхнего уровня и литерал.
КЛЮЧ = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
#: Предел названия группы колонок — тот же, что `maxLength` у `group` в схеме релиза.
ДЛИНА_ГРУППЫ = 60
#: Пунктов «Коротко» не больше — тот же предел, что `maxItems` у `summary` в схеме релиза.
ПУНКТОВ_КОРОТКО = 5


def из_json(сырое):
	"""Поле JSON схемы: в базе — строкой, из релиза — значением. Пусто или не
	JSON — `None`."""
	if isinstance(сырое, str):
		try:
			return json.loads(сырое) if сырое.strip() else None
		except ValueError:
			return None
	return сырое


def колонки(блок) -> list[dict]:
	"""Колонки блока схемы списком; в базе они JSON-строкой."""
	сырое = из_json(блок.get("columns") if isinstance(блок, dict) else getattr(блок, "columns", None))
	return [dict(к) for к in сырое or [] if isinstance(к, dict)] if isinstance(сырое, list) else []


def раздел(блок) -> dict:
	"""Блок схемы (строка базы или словарь) — разделом; `chain` — только у
	раздела с цепочкой, `private` — только у раздела для себя."""
	поле = блок.get if isinstance(блок, dict) else lambda имя: getattr(блок, имя, None)
	итог = {
		"key": поле("block_key") or поле("key"),
		"title": поле("title"),
		"description": поле("description") or None,
		"lesson": поле("lesson") or None,
		"rows": поле("rows"),
		"columns": колонки(блок),
	}
	цепочка = из_json(поле("chain"))
	if isinstance(цепочка, dict):
		итог["chain"] = цепочка
	if поле("private"):
		итог["private"] = True
	return итог


def коротко_схемы(схема) -> list[dict] | None:
	"""«Коротко» схемы документа (строки базы или словаря) списком; не задано — `None`."""
	сырое = из_json(схема.get("summary") if isinstance(схема, dict) else getattr(схема, "summary", None))
	return сырое if isinstance(сырое, list) and сырое else None


def проверить_раздел(описание) -> dict:
	"""Раздел от публикации — в каноническом виде; неверный — отказ.

	Проверяется форма одного раздела. Что поля разделов `one` не столкнулись
	между собой и с колонками, — `проверить_документ`.
	"""
	if not isinstance(описание, dict):
		raise Отказ(НЕВЕРНАЯ_СХЕМА, "Раздел — объект")
	ключ = str(описание.get("key") or "").strip().lower()
	if not КЛЮЧ.match(ключ):
		raise Отказ(НЕВЕРНАЯ_СХЕМА, "Ключ раздела — латиница в нижнем регистре", key=ключ)
	if описание.get("rows") not in ВИДЫ_РАЗДЕЛОВ:
		raise Отказ(НЕВЕРНАЯ_СХЕМА, "rows раздела: " + ", ".join(ВИДЫ_РАЗДЕЛОВ), key=ключ)
	сырые = описание.get("columns") or []
	if isinstance(сырые, str):
		сырые = колонки({"columns": сырые})
	if not isinstance(сырые, list):
		raise Отказ(НЕВЕРНАЯ_СХЕМА, "Колонки раздела — список", key=ключ)
	колонки_раздела = [_колонка(к, ключ) for к in сырые]
	ключи = [к["key"] for к in колонки_раздела]
	for колонка in колонки_раздела:
		if ключи.count(колонка["key"]) > 1:
			raise Отказ(НЕВЕРНАЯ_СХЕМА, "Колонка с таким ключом уже есть", key=ключ, column=колонка["key"])
		условие = колонка["required"]
		if isinstance(условие, dict) and (
			условие["if_column"] not in ключи or условие["if_column"] == колонка["key"]
		):
			raise Отказ(
				НЕВЕРНАЯ_СХЕМА,
				"Условие обязательности — другая колонка того же раздела",
				key=ключ,
				column=колонка["key"],
			)
	итог = {
		"key": ключ,
		"title": str(описание.get("title") or "").strip() or ключ,
		"description": str(описание.get("description") or "").strip() or None,
		"lesson": описание.get("lesson") or None,
		"rows": описание["rows"],
		"columns": колонки_раздела,
	}
	цепочка = описание.get("chain")
	if цепочка is not None:
		итог["chain"] = _цепочка(цепочка, итог["rows"], ключи, ключ)
	для_себя = описание.get("private")
	if для_себя is not None and not isinstance(для_себя, bool):
		raise Отказ(НЕВЕРНАЯ_СХЕМА, "private раздела — true или false", key=ключ)
	if для_себя:
		итог["private"] = True
	return итог


def _цепочка(цепочка, rows: str, ключи: list[str], ключ: str) -> dict:
	"""Цепочка раздела — `{who}`: у раздела `many`, `who` — его колонка."""
	if rows != МНОГО:
		raise Отказ(НЕВЕРНАЯ_СХЕМА, "Цепочка — только у раздела many", key=ключ)
	if not isinstance(цепочка, dict) or set(цепочка) != {"who"}:
		raise Отказ(НЕВЕРНАЯ_СХЕМА, "Цепочка — объект {who}", key=ключ)
	if not isinstance(цепочка["who"], str) or цепочка["who"] not in ключи:
		raise Отказ(НЕВЕРНАЯ_СХЕМА, "chain.who — колонка того же раздела", key=ключ, column=цепочка["who"])
	return {"who": цепочка["who"]}


def _колонка(описание, ключ: str) -> dict:
	if not isinstance(описание, dict):
		raise Отказ(НЕВЕРНАЯ_СХЕМА, "Колонка — объект", key=ключ)
	имя = str(описание.get("key") or "")
	if not КЛЮЧ.match(имя) or имя == "id":
		raise Отказ(
			НЕВЕРНАЯ_СХЕМА, "Ключ колонки — латиница в нижнем регистре, не «id»", key=ключ, column=имя
		)
	обязательна = описание.get("required")
	if isinstance(обязательна, dict):
		условие = обязательна.get("if_column")
		if set(обязательна) != {"if_column"} or not isinstance(условие, str):
			raise Отказ(НЕВЕРНАЯ_СХЕМА, "required — true, false или {if_column}", key=ключ, column=имя)
		обязательна = {"if_column": условие}
	elif обязательна in (None, False, True):
		обязательна = bool(обязательна)
	else:
		raise Отказ(НЕВЕРНАЯ_СХЕМА, "required — true, false или {if_column}", key=ключ, column=имя)
	итог = {"key": имя, "title": str(описание.get("title") or "").strip() or имя, "required": обязательна}
	for поле, предел in (("group", ДЛИНА_ГРУППЫ), ("short", None)):
		значение = описание.get(поле)
		if значение is None:
			continue
		текст = значение.strip() if isinstance(значение, str) else ""
		if not текст or (предел and len(текст) > предел):
			raise Отказ(
				НЕВЕРНАЯ_СХЕМА,
				f"{поле} колонки — непустая строка" + (f" до {предел} знаков" if предел else ""),
				key=ключ,
				column=имя,
			)
		итог[поле] = текст
	return итог


def проверить_документ(разделы: list[dict]) -> None:
	"""Схема документа целиком: ключи разделов не повторяются; ключ поля раздела
	`one` не совпадает с другим полем и с колонкой.

	`Why:` поля всех разделов `one` лежат в документе ученика одним словарем
	`fields` — два поля с одним ключом делили бы одно значение.
	"""
	видел: set[str] = set()
	for р in разделы:
		if р["key"] in видел:
			raise Отказ(НЕВЕРНАЯ_СХЕМА, "Раздел с таким ключом уже есть", key=р["key"])
		видел.add(р["key"])
	поля = [к["key"] for р in разделы if р["rows"] == ОДИН for к in р["columns"]]
	колонки_строк = {к["key"] for р in разделы if р["rows"] == МНОГО for к in р["columns"]}
	for р in разделы:
		if р["rows"] != ОДИН:
			continue
		for к in р["columns"]:
			if поля.count(к["key"]) > 1 or к["key"] in колонки_строк:
				raise Отказ(
					НЕВЕРНАЯ_СХЕМА,
					"Ключ поля занят другим полем или колонкой",
					key=р["key"],
					field=к["key"],
				)


def проверить_коротко(пункты, разделы: list[dict]) -> list[dict] | None:
	"""«Коротко» документа — в каноническом виде; неверное — отказ; нет пунктов — `None`.

	Пункт — `{label, section, column}`: подпись и значение колонки раздела —
	у раздела `many` в первой строке, у раздела `one` его поле. `разделы` —
	проверенные (`проверить_раздел`).
	"""
	if пункты is None or пункты == []:
		return None
	if not isinstance(пункты, list) or len(пункты) > ПУНКТОВ_КОРОТКО:
		raise Отказ(НЕВЕРНАЯ_СХЕМА, f"«Коротко» — список до {ПУНКТОВ_КОРОТКО} пунктов")
	колонки_разделов = {р["key"]: {к["key"] for к in р["columns"]} for р in разделы}
	итог = []
	for пункт in пункты:
		if not isinstance(пункт, dict) or set(пункт) != {"label", "section", "column"}:
			raise Отказ(НЕВЕРНАЯ_СХЕМА, "Пункт «Коротко» — объект {label, section, column}")
		подпись = пункт["label"].strip() if isinstance(пункт["label"], str) else ""
		if not подпись:
			raise Отказ(НЕВЕРНАЯ_СХЕМА, "Подпись пункта «Коротко» — непустая строка")
		if not isinstance(пункт["section"], str) or пункт["section"] not in колонки_разделов:
			raise Отказ(НЕВЕРНАЯ_СХЕМА, "Раздела пункта «Коротко» нет в документе", key=пункт["section"])
		if not isinstance(пункт["column"], str) or пункт["column"] not in колонки_разделов[пункт["section"]]:
			raise Отказ(
				НЕВЕРНАЯ_СХЕМА,
				"Колонки пункта «Коротко» нет в разделе",
				key=пункт["section"],
				column=пункт["column"],
			)
		итог.append({"label": подпись, "section": пункт["section"], "column": пункт["column"]})
	return итог
