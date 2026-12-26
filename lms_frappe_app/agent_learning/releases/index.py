# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Индекс релиза по ключам: запись и чтение (learning-services#500).

Индекс — дочерние таблицы релиза. Читается `frappe.get_all` и
`frappe.db.get_value` по строкам с фильтром `parent`, никогда не
`frappe.get_doc` релиза: он потянул бы все строки разом (у большого курса —
сотни). Ответы квиза — только с явным `с_ответами`: ими сервер сверяет
ответ, к ученику они не уходят (CLAUDE.md §10).

Индекс и снимок есть только у действующей версии курса: прежние публикация
освобождает (`retention`, learning-services#514). Читатели здесь берут
действующий релиз; у освобождённого строк нет, а `снимок` — `ValueError`.

Пакет агента раскладывается при записи (learning-services#506): срез урока —
в строку урока, рамка курса и нити входной проверки — в запись релиза.
Внутри срезов приложение читает только ключи «что выяснять»; остальное
хранит как есть. `Why:` снимок большого курса — мегабайты, и читать его на
каждый вызов агента дорого, а релиз неизменяем: срез, записанный один раз,
со снимком не расходится.

Поля без очистки HTML (`ignore_xss_filter`, learning-services#521) хранят
значение как есть — у любой записи, не только из релиза:
- индекс: описание главы, зачин урока, текст цели, название пункта, текст
  вопроса и пояснение, название и описание раздела;
- проекция: описание главы, зачин урока и обещание курса на записях
  Learning, описание шаблона домашки, назначение схемы документа, название
  и описание блока;
- прохождение урока: тексты целей и названия пунктов.
Так же, как есть, хранятся поля JSON — варианты ответов, колонки разделов и
блоков, домашка, срез пакета агента и цели урока по компетенциям: Frappe не
чистит значение, которое разбирается как JSON.
`Why:` без флага Frappe при сохранении чистит всё, что похоже на HTML: «что
делает тег <role>?» превращается в «что делает тег ?», и ученик получает
искажённый вопрос. Экранирует значение тот, кто выводит его в HTML: кабинет
автора — `| e`, страницы Learning — Vue. В Desk эти поля скрыты из отчётов
и колонок списка (`report_hide`, без `in_list_view`), все, кроме Data и
Code, — и из печати (`print_hide`): печать экранирует только Data и Code;
правило держит `tests.test_unsanitized_fields`.
Названия глав, уроков, домашки и документа — без `<` и `>` (`checks`), и
их Frappe чистит. Карточку курса Learning (название, краткое и полное
описание) Frappe тоже чистит: её выводят шаблоны и письма Learning без
экранирования.
"""

import json

import frappe

from lms_frappe_app.agent_learning.artifacts.schema import из_json
from lms_frappe_app.agent_learning.catalog import read as каталог

РЕЛИЗ = "Agent Course Release"
ГЛАВА = "Agent Release Chapter"
УРОК = "Agent Release Lesson"
ЦЕЛЬ = "Agent Release Objective"
ПУНКТ = "Agent Release Goal"
ВОПРОС = "Agent Release Question"
РАЗДЕЛ = "Agent Release Section"


def в_json(значение) -> str:
	"""Значение JSON-поля индекса — строкой, как его пишет `строки`."""
	return json.dumps(значение, ensure_ascii=False)


#: Части пакета агента, которые относятся к курсу целиком, а не к уроку.
ЧАСТИ_РАМКИ = ("frame", "learn_about_student")


def срезы(релиз: dict) -> tuple[dict, dict[str, dict]]:
	"""Пакет агента релиза по частям: (рамка курса, ключ урока → срез урока).

	Рамка — части `ЧАСТИ_РАМКИ`, какие есть; срез — `agent.lessons.<ключ>`
	для каждого урока релиза. Нет пакета, части или среза — `{}` на его месте.
	"""
	пакет = релиз.get("agent")
	пакет = пакет if isinstance(пакет, dict) else {}
	уроки = пакет.get("lessons")
	уроки = уроки if isinstance(уроки, dict) else {}
	рамка_курса = {часть: пакет[часть] for часть in ЧАСТИ_РАМКИ if часть in пакет}
	return рамка_курса, {у["key"]: _объект(уроки.get(у["key"])) for у in релиз["lessons"]}


def нити_пакета(релиз: dict) -> list:
	"""Нити входной проверки релиза (`agent.entry_check.strands`) — список в порядке автора,
	только нити-объекты; нет или не список — `[]`. Форму нитей при публикации
	проверяет `checks`.

	В рамку курса (`ЧАСТИ_РАМКИ`) нити не входят и лежат в своём поле релиза
	(`agent_entry_check`). `Why:` рамка уходит в каждый старт урока целиком.
	"""
	пакет = _объект(релиз.get("agent"))
	нити = _объект(пакет.get("entry_check")).get("strands")
	return [нить for нить in нити if isinstance(нить, dict)] if isinstance(нити, list) else []


def _объект(значение) -> dict:
	return значение if isinstance(значение, dict) else {}


def строки(релиз: dict, главы: dict[str, str], уроки: dict[str, str]) -> dict:
	"""Дочерние таблицы релиза — в порядке релиза, — рамка пакета агента (`agent_frame`) и нити
	входной проверки (`agent_entry_check`); `главы`, `уроки` — ключ → запись Learning."""
	рамка_курса, срезы_уроков = срезы(релиз)
	таблицы: dict = {
		"chapters": [],
		"lessons": [],
		"objectives": [],
		"goals": [],
		"questions": [],
		"sections": [],
	}
	for г in релиз["chapters"]:
		таблицы["chapters"].append(
			{
				"chapter_key": г["key"],
				"title": г["title"],
				"description": г["description"],
				"chapter": главы[г["key"]],
			}
		)
	for у in релиз["lessons"]:
		таблицы["lessons"].append(
			{
				"lesson_key": у["key"],
				"chapter_key": у["chapter"],
				"title": у["title"],
				"hook": у["hook"],
				"lesson": уроки[у["key"]],
				"pass_percentage": у["quiz"]["pass_percentage"],
				"section_keys": в_json(у["sections"]),
				"homework": в_json(у["homework"]) if у["homework"] else None,
				"agent": в_json(срезы_уроков[у["key"]]),
				"competencies": в_json(_цели_целыми(у.get("competencies") or [])),
			}
		)
		for ц in у["objectives"]:
			таблицы["objectives"].append(
				{"lesson_key": у["key"], "objective_key": ц["key"], "text": ц["text"]}
			)
			for п in ц["goals"]:
				таблицы["goals"].append(
					{
						"lesson_key": у["key"],
						"objective_key": ц["key"],
						"goal_key": п["key"],
						"kind": п["kind"],
						"required": int(п["required"]),
						"title": п["title"],
					}
				)
		for в in у["quiz"]["questions"]:
			ответ = у["quiz"]["answers"][в["key"]]
			таблицы["questions"].append(
				{
					"lesson_key": у["key"],
					"question_key": в["key"],
					"objective_key": в["objective"],
					"text": в["text"],
					"option_list": в_json(в["options"]),
					"correct": ответ["correct"],
					"explanation": ответ["explanation"],
				}
			)
	for с in (релиз["document"] or {}).get("sections", []):
		таблицы["sections"].append(
			{
				"section_key": с["key"],
				"title": с["title"],
				"description": с["description"],
				"rows": с["rows"],
				"columns": в_json(с["columns"]),
				"chain": в_json(с["chain"]) if "chain" in с else None,
				"private": int(с.get("private", False)),
			}
		)
	таблицы["agent_frame"] = в_json(рамка_курса)
	таблицы["agent_entry_check"] = в_json(нити_пакета(релиз))
	таблицы["course_skills"] = в_json(релиз["course"].get("skills") or [])
	таблицы["competency_catalog"] = каталог.имя_выпуска(релиз["catalog"]) if "catalog" in релиз else None
	return таблицы


def _цели_целыми(цели: list[dict]) -> list[dict]:
	"""Цели урока по компетенциям с целыми уровнями: схема принимает `3.0` за целое (learning-services#811)."""
	return [{**ц, **{поле: int(ц[поле]) for поле in ("target", "cap") if поле in ц}} for ц in цели]


def ключи(релиз: str | None) -> dict[str, list[str]]:
	"""Ключи глав и уроков релиза по порядку; нет релиза — пусто."""
	if not релиз:
		return {"chapters": [], "lessons": []}
	фильтр = {"parenttype": РЕЛИЗ, "parent": релиз}
	return {
		"chapters": frappe.get_all(ГЛАВА, filters=фильтр, pluck="chapter_key", order_by="idx asc"),
		"lessons": frappe.get_all(УРОК, filters=фильтр, pluck="lesson_key", order_by="idx asc"),
	}


def уроки_глав(релиз: str) -> dict[str, list[str]]:
	"""Ключи уроков по главам релиза: глава → её уроки; главы по порядку релиза."""
	фильтр = {"parenttype": РЕЛИЗ, "parent": релиз}
	главы: dict[str, list[str]] = {
		к: [] for к in frappe.get_all(ГЛАВА, filters=фильтр, pluck="chapter_key", order_by="idx asc")
	}
	for у in frappe.get_all(УРОК, filters=фильтр, fields=["lesson_key", "chapter_key"], order_by="idx asc"):
		главы[у.chapter_key].append(у.lesson_key)
	return главы


def главы(релиз: str) -> list[dict]:
	"""Главы релиза по порядку: `{key, title, description}`."""
	return [
		{"key": г.chapter_key, "title": г.title, "description": г.description}
		for г in frappe.get_all(
			ГЛАВА,
			filters={"parenttype": РЕЛИЗ, "parent": релиз},
			fields=["chapter_key", "title", "description"],
			order_by="idx asc",
		)
	]


def уроки(релиз: str) -> list[dict]:
	"""Уроки релиза по порядку — те же поля, что у `урок`, одной выборкой."""
	return frappe.get_all(
		УРОК, filters={"parenttype": РЕЛИЗ, "parent": релиз}, fields=ПОЛЯ_УРОКА, order_by="idx asc"
	)


def цели(релиз: str) -> dict[str, list[dict]]:
	"""Цели всех уроков релиза без пунктов: ключ урока → `[{key, text}]` по порядку."""
	итог: dict[str, list[dict]] = {}
	for ц in frappe.get_all(
		ЦЕЛЬ,
		filters={"parenttype": РЕЛИЗ, "parent": релиз},
		fields=["lesson_key", "objective_key", "text"],
		order_by="idx asc",
	):
		итог.setdefault(ц.lesson_key, []).append({"key": ц.objective_key, "text": ц.text})
	return итог


def разделы_документа(релиз: str) -> list[dict]:
	"""Разделы документа релиза по порядку — как в релизе: `{key, title, description, rows,
	columns}`, `chain`, если раздел её задал, и `private`, если раздел для себя."""
	return [
		{
			"key": р.section_key,
			"title": р.title,
			"description": р.description,
			"rows": р.rows,
			"columns": json.loads(р.columns) if р.columns else [],
			**({"chain": из_json(р.chain)} if р.chain else {}),
			**({"private": True} if р.private else {}),
		}
		for р in frappe.get_all(
			РАЗДЕЛ,
			filters={"parenttype": РЕЛИЗ, "parent": релиз},
			fields=["section_key", "title", "description", "rows", "columns", "chain", "private"],
			order_by="idx asc",
		)
	]


def разделы(релиз: str) -> dict[str, dict]:
	"""Разделы документа релиза: ключ → `{key, title, description}`."""
	return {
		р.section_key: {"key": р.section_key, "title": р.title, "description": р.description}
		for р in frappe.get_all(
			РАЗДЕЛ,
			filters={"parenttype": РЕЛИЗ, "parent": релиз},
			fields=["section_key", "title", "description"],
			order_by="idx asc",
		)
	}


#: Поля урока релиза, которые отдают `урок`, `урок_по_записи` и `уроки`.
ПОЛЯ_УРОКА = [
	"lesson_key",
	"chapter_key",
	"title",
	"hook",
	"lesson",
	"pass_percentage",
	"section_keys",
	"homework",
	"competencies",
]


def урок(релиз: str, ключ: str) -> dict | None:
	"""Урок релиза по ключу: его запись Learning, глава, порог квиза, разделы, домашка, цели по
	компетенциям (`competencies`, JSON строкой)."""
	return _урок(релиз, {"lesson_key": ключ})


def урок_по_записи(релиз: str, lesson: str) -> dict | None:
	"""Урок релиза по записи `Course Lesson` — те же поля, что у `урок`, с ключом."""
	return _урок(релиз, {"lesson": lesson})


def _урок(релиз: str, отбор: dict) -> dict | None:
	найдено = frappe.get_all(
		УРОК, filters={"parenttype": РЕЛИЗ, "parent": релиз, **отбор}, fields=ПОЛЯ_УРОКА, limit=1
	)
	return найдено[0] if найдено else None


def есть_урок(релиз: str, ключ: str) -> bool:
	"""Есть ли в релизе урок с этим ключом."""
	return bool(frappe.db.exists(УРОК, {"parenttype": РЕЛИЗ, "parent": релиз, "lesson_key": ключ}))


def ключ_урока(релиз: str, lesson: str) -> str | None:
	"""Ключ урока релиза по записи `Course Lesson` — обратное к `урок`."""
	return frappe.db.get_value(УРОК, {"parenttype": РЕЛИЗ, "parent": релиз, "lesson": lesson}, "lesson_key")


def цели_урока(релиз: str, ключ: str) -> list[dict]:
	"""Цели урока с пунктами целей агента — по порядку релиза."""
	return цели_с_пунктами(релиз, ключ).get(ключ, [])


def цели_с_пунктами(релиз: str, ключ: str | None = None) -> dict[str, list[dict]]:
	"""Цели уроков релиза с пунктами целей агента: ключ урока → `[{key, text, goals}]`
	по порядку релиза; `ключ` — только этого урока. Цели и пункты — каждые одной
	выборкой на релиз, не на урок."""
	фильтр = {"parenttype": РЕЛИЗ, "parent": релиз, **({} if ключ is None else {"lesson_key": ключ})}
	итог: dict[str, list[dict]] = {}
	по_ключу: dict[tuple[str, str], dict] = {}
	for ц in frappe.get_all(
		ЦЕЛЬ, filters=фильтр, fields=["lesson_key", "objective_key", "text"], order_by="idx asc"
	):
		цель = {"key": ц.objective_key, "text": ц.text, "goals": []}
		итог.setdefault(ц.lesson_key, []).append(цель)
		по_ключу[(ц.lesson_key, ц.objective_key)] = цель
	for п in frappe.get_all(
		ПУНКТ,
		filters=фильтр,
		fields=["lesson_key", "objective_key", "goal_key", "kind", "required", "title"],
		order_by="idx asc",
	):
		по_ключу[(п.lesson_key, п.objective_key)]["goals"].append(
			{"key": п.goal_key, "kind": п.kind, "required": bool(п.required), "title": п.title}
		)
	return итог


def название_главы(релиз: str, ключ: str) -> str | None:
	"""Название главы релиза по ключу; нет главы — `None`."""
	return frappe.db.get_value(ГЛАВА, {"parenttype": РЕЛИЗ, "parent": релиз, "chapter_key": ключ}, "title")


def вопросы_урока(релиз: str, ключ: str, *, с_ответами: bool = False) -> list[dict]:
	"""Квиз урока по порядку; верный вариант и пояснение — только с `с_ответами`."""
	return вопросы(релиз, ключ, с_ответами=с_ответами).get(ключ, [])


def вопросы(релиз: str, ключ: str | None = None, *, с_ответами: bool = False) -> dict[str, list[dict]]:
	"""Квизы уроков релиза: ключ урока → вопросы по порядку; `ключ` — только этого урока.
	Верный вариант и пояснение — только с `с_ответами`. Одной выборкой на релиз, не на урок."""
	итог: dict[str, list[dict]] = {}
	for в in frappe.get_all(
		ВОПРОС,
		filters={"parenttype": РЕЛИЗ, "parent": релиз, **({} if ключ is None else {"lesson_key": ключ})},
		fields=_поля_вопроса(с_ответами),
		order_by="idx asc",
	):
		итог.setdefault(в.lesson_key, []).append(_вопрос(в, с_ответами))
	return итог


def вопросы_из_строк(строки: list[dict]) -> dict[str, list[dict]]:
	"""Квизы уроков из строк вопросов, которые пишет `строки` (`["questions"]`), — в форме
	`вопросы(..., с_ответами=True)`: ключ урока → вопросы по порядку. Без обращения к базе."""
	итог: dict[str, list[dict]] = {}
	for в in строки:
		итог.setdefault(в["lesson_key"], []).append(_вопрос(frappe._dict(в), с_ответами=True))
	return итог


def вопросы_релизов(пары: set[tuple[str, str]]) -> dict[tuple[str, str], list[dict]]:
	"""Квизы уроков нескольких релизов с ответами: (релиз, ключ урока) → вопросы по порядку,
	в форме `вопросы(..., с_ответами=True)`.

	Пара без строк вопросов — нет и ключа; освобождённый релиз (пустой
	`snapshot`) — тоже, даже если строки остались. Две выборки на все пары:
	релизы со снимком и вопросы их уроков.
	"""
	релизы = {релиз for релиз, _ in пары if релиз}
	if not релизы:
		return {}
	# `is not null`, а не `("is", "set")`: см. `retention`.
	живые = frappe.db.sql_list(
		f"select name from `tab{РЕЛИЗ}` where name in %(names)s and snapshot is not null",
		{"names": tuple(релизы)},
	)
	if not живые:
		return {}
	итог: dict[tuple[str, str], list[dict]] = {}
	for в in frappe.get_all(
		ВОПРОС,
		filters={
			"parenttype": РЕЛИЗ,
			"parent": ("in", живые),
			"lesson_key": ("in", list({ключ for _, ключ in пары})),
		},
		fields=["parent", *_поля_вопроса(с_ответами=True)],
		order_by="idx asc",
	):
		if (в.parent, в.lesson_key) in пары:
			итог.setdefault((в.parent, в.lesson_key), []).append(_вопрос(в, с_ответами=True))
	return итог


def _поля_вопроса(с_ответами: bool) -> list[str]:
	return ["lesson_key", "question_key", "objective_key", "text", "option_list"] + (
		["correct", "explanation"] if с_ответами else []
	)


def _вопрос(строка, с_ответами: bool) -> dict:
	"""Вопрос из строки индекса: `{key, objective, text, options}`, с ответами — и `correct`, `explanation`."""
	вопрос = {
		"key": строка.question_key,
		"objective": строка.objective_key,
		"text": строка.text,
		"options": json.loads(строка.option_list),
	}
	if с_ответами:
		вопрос.update(correct=строка.correct, explanation=строка.explanation)
	return вопрос


def есть_вопросы(релиз: str, ключ: str) -> bool:
	"""Есть ли у урока релиза квиз — хоть один вопрос."""
	return bool(frappe.db.exists(ВОПРОС, {"parenttype": РЕЛИЗ, "parent": релиз, "lesson_key": ключ}))


def есть_вопрос(релиз: str, ключ_урока: str, ключ_вопроса: str) -> bool:
	"""Есть ли в квизе урока релиза вопрос с этим ключом."""
	return bool(
		frappe.db.exists(
			ВОПРОС,
			{"parenttype": РЕЛИЗ, "parent": релиз, "lesson_key": ключ_урока, "question_key": ключ_вопроса},
		)
	)


def эталон(релиз: str, ключ_урока: str, ключ_вопроса: str) -> dict | None:
	"""Варианты, верный вариант и пояснение вопроса урока: `{options, correct, explanation}`,
	варианты — `{key, text}` по порядку релиза; нет вопроса — `None`."""
	найдено = frappe.get_all(
		ВОПРОС,
		filters={
			"parenttype": РЕЛИЗ,
			"parent": релиз,
			"lesson_key": ключ_урока,
			"question_key": ключ_вопроса,
		},
		fields=["option_list", "correct", "explanation"],
		limit=1,
	)
	if not найдено:
		return None
	строка = найдено[0]
	return frappe._dict(
		options=json.loads(строка.option_list), correct=строка.correct, explanation=строка.explanation
	)


def _из_json(значение) -> dict:
	"""Значение JSON-поля индекса — объект; пусто или не объект — `{}`."""
	if isinstance(значение, str):
		значение = json.loads(значение) if значение else None
	return _объект(значение)


def пакет_урока(релиз: str, ключ: str) -> dict:
	"""Срез пакета агента для урока релиза (`agent.lessons.<ключ>`); нет среза или урока — `{}`."""
	return _из_json(
		frappe.db.get_value(УРОК, {"parenttype": РЕЛИЗ, "parent": релиз, "lesson_key": ключ}, "agent")
	)


def ключи_уроков(релиз: str) -> list[str]:
	"""Ключи уроков релиза по порядку — одной выборкой, без глав."""
	return frappe.get_all(
		УРОК, filters={"parenttype": РЕЛИЗ, "parent": релиз}, pluck="lesson_key", order_by="idx asc"
	)


def цели_уроков(релиз: str) -> dict[str, list[dict]]:
	"""Цели по компетенциям всех уроков релиза одной выборкой: ключ урока → `{competency, target}`;
	уроки без целей не входят (learning-services#810)."""
	return цели_из_строк(
		frappe.get_all(
			УРОК,
			filters={"parenttype": РЕЛИЗ, "parent": релиз},
			fields=["lesson_key", "competencies"],
			order_by="idx asc",
		)
	)


def цели_из_строк(строки: list) -> dict[str, list[dict]]:
	"""`цели_уроков` по уже прочитанным строкам уроков релиза (`уроки` несут `competencies`) —
	без запроса."""
	return {у.lesson_key: цели for у in строки if (цели := _список_json(у.competencies))}


def пакет_и_компетенции_урока(релиз: str, ключ: str) -> tuple[dict, list[dict]]:
	"""Срез пакета агента и цели по компетенциям урока одной выборкой строки урока — для старта
	урока; нет урока — `({}, [])`."""
	строка = frappe.db.get_value(
		УРОК,
		{"parenttype": РЕЛИЗ, "parent": релиз, "lesson_key": ключ},
		["agent", "competencies"],
		as_dict=True,
	)
	if not строка:
		return {}, []
	return _из_json(строка.agent), _список_json(строка.competencies)


def пакеты_уроков(релиз: str, ключи: list[str]) -> dict[str, dict]:
	"""Срезы пакета агента уроков `ключи` релиза — одной выборкой; нет урока — нет и ключа."""
	if not ключи:
		return {}
	return {
		у.lesson_key: _из_json(у.agent)
		for у in frappe.get_all(
			УРОК,
			filters={"parenttype": РЕЛИЗ, "parent": релиз, "lesson_key": ("in", list(set(ключи)))},
			fields=["lesson_key", "agent"],
		)
	}


def _список_json(значение) -> list:
	"""Значение JSON-поля индекса — список; пусто или не список — `[]`."""
	if isinstance(значение, str):
		значение = json.loads(значение) if значение else None
	return значение if isinstance(значение, list) else []


#: Ключ кэша карт компетенций релизов в `frappe.local.request_cache`.
КЭШ_КАРТ = "lms_competency_catalog_maps"


def карта_компетенций(релиз: str) -> list[dict]:
	"""Карта компетенций курса по релизу (learning-services#825): компетенции каталога по целям
	уроков (`catalog.read.карты_по_целям`) — `{key, kind, title, description, parts, classes,
	version, similar, levels}`; у релиза без целей или освобождённой версии — `[]`.

	Выборки делаются один раз на запрос: карта кэшируется в `frappe.local.request_cache` по
	имени релиза, и повторное чтение в том же запросе — без обращений к базе. `Why:` старт
	урока читает карту курса до трёх раз (очередь, компетенции урока, следующий шаг). Кэш
	сбрасывают публикации релиза и каталога (`сбросить_кэш_карт`)."""
	кэш = frappe.local.request_cache[КЭШ_КАРТ]
	if релиз not in кэш:
		кэш[релиз] = каталог.карты_по_целям({релиз: цели_уроков(релиз)}).get(релиз, [])
	return кэш[релиз]


def сбросить_кэш_карт() -> None:
	"""Забыть карты релизов, прочитанные в этом запросе (`карта_компетенций`)."""
	frappe.local.request_cache.pop(КЭШ_КАРТ, None)


def компетенции_урока(релиз: str, ключ: str) -> list[dict]:
	"""Цели урока по компетенциям (`lessons[].competencies`): `{competency, target}` и, если
	автор поставил, `cap` — по порядку релиза; у урока без целей — `[]`."""
	return _список_json(
		frappe.db.get_value(УРОК, {"parenttype": РЕЛИЗ, "parent": релиз, "lesson_key": ключ}, "competencies")
	)


def рамка(релиз: str) -> dict:
	"""Рамка пакета агента релиза: `frame`, `learn_about_student`, какие есть; нет — `{}`."""
	return _из_json(frappe.db.get_value(РЕЛИЗ, релиз, "agent_frame"))


def нити(релиз: str) -> list[dict]:
	"""Нити входной проверки релиза (`нити_пакета`) в порядке автора; нет — `[]`."""
	return _список_json(frappe.db.get_value(РЕЛИЗ, релиз, "agent_entry_check"))


def умения(релиз: str) -> list[dict]:
	"""Крупные умения курса (`course.skills`) в порядке автора; нет — `[]` (learning-services#1007)."""
	return _список_json(frappe.db.get_value(РЕЛИЗ, релиз, "course_skills"))


def нити_и_версия(релиз: str) -> tuple[list[dict], int]:
	"""`нити` и номер версии релиза одной выборкой: итог проверки хранит версию, по которой собран."""
	нити_проверки, версия = frappe.db.get_value(РЕЛИЗ, релиз, ["agent_entry_check", "version"])
	return _список_json(нити_проверки), версия


def рамка_и_нити(релиз: str) -> tuple[dict, list[dict]]:
	"""`рамка` и `нити` релиза одной выборкой: обе нужны каждому старту урока."""
	рамка_курса, нити_проверки = frappe.db.get_value(РЕЛИЗ, релиз, ["agent_frame", "agent_entry_check"])
	return _из_json(рамка_курса), _список_json(нити_проверки)


def ключи_рамки(рамка_курса: dict) -> list[str]:
	"""Ключи «что выяснять об ученике» (`learn_about_student[].key`) по порядку
	пакета — по рамке, уже прочитанной `рамка`.

	Список не тот — пусто; элемент без строкового ключа пропускается: пакет
	собирает компилятор, и его форму приложение не проверяет.
	"""
	что_выяснять = рамка_курса.get("learn_about_student")
	if not isinstance(что_выяснять, list):
		return []
	return [э["key"] for э in что_выяснять if isinstance(э, dict) and _ключ(э.get("key"))]


def _ключ(значение) -> bool:
	return isinstance(значение, str) and bool(значение)


#: Поля записи релиза, которые отдают `сведения` и `история`.
ПОЛЯ_РЕЛИЗА = [
	"name",
	"course_key",
	"version",
	"published_at",
	"published_by",
	"digest",
	"source_commit",
	"document_key",
	"competency_catalog",
]
#: Находки и изменения публикации — JSON строкой; у большой публикации это
#: сотни килобайт, поэтому их читает только тот, кому они нужны.
ПОЛЯ_ПРОВЕРКИ = ["findings", "changes"]


def сведения(релиз: str, *, с_проверкой: bool = False):
	"""Запись релиза без индекса и снимка: версия, кто и когда опубликовал, дайджест,
	коммит источника, документ; `с_проверкой` — и находки и изменения публикации
	(`ПОЛЯ_ПРОВЕРКИ`) той же выборкой."""
	поля = ПОЛЯ_РЕЛИЗА + ПОЛЯ_ПРОВЕРКИ if с_проверкой else ПОЛЯ_РЕЛИЗА
	return frappe.db.get_value(РЕЛИЗ, релиз, поля, as_dict=True)


def история(курс: str) -> list:
	"""Релизы курса — те же поля, что у `сведения`, — свежие вперёд, одной выборкой."""
	return frappe.get_all(РЕЛИЗ, filters={"course": курс}, fields=ПОЛЯ_РЕЛИЗА, order_by="version desc")


def история_со_сводкой(курс: str) -> list:
	"""`история` и сводка проверки публикации у каждой версии — той же выборкой:
	`findings_count` (`None` — находки не переданы), `has_changes`,
	`changes_against`, `changes_count`, `changes_truncated` (JSON-значения
	`against` и `truncated` строкой).

	`Why:` счётчики считает база (`json_length`, `json_extract`): находки и
	пути всех версий курса, прочитанные ради чисел, — мегабайты на вызов.
	"""
	поля = ", ".join(f"`{поле}`" for поле in ПОЛЯ_РЕЛИЗА)
	return frappe.db.sql(
		f"""
		select {поля},
			json_length(`findings`) as findings_count,
			`changes` is not null as has_changes,
			json_extract(`changes`, '$.against') as changes_against,
			json_length(`changes`, '$.paths') as changes_count,
			json_extract(`changes`, '$.truncated') as changes_truncated
		from `tab{РЕЛИЗ}`
		where `course` = %s
		order by `version` desc
		""",
		курс,
		as_dict=True,
	)


def снимок(релиз: str) -> dict:
	"""Релиз целиком, как опубликован: части `agent` и `map` — как есть.
	Содержимое релиза освобождено (`retention`) — `ValueError`."""
	значение = frappe.db.get_value(РЕЛИЗ, релиз, "snapshot")
	if not значение:
		raise ValueError(f"Содержимое релиза {релиз} освобождено")
	return json.loads(значение)
