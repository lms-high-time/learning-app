# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Проверки релиза сверх схемы: то, на чём держатся правила сервера (learning-services#500).

Схема проверяет форму; здесь — ключи уникальны в своих пространствах, ссылки
сходятся (и у вида документа: «Коротко» — на раздел и его колонку, цепочка —
на колонку своего раздела), и ключи пакета агента — тоже, у вопроса ровно
один верный вариант и он из его вариантов, тексты вариантов вопроса
различны, документ ложится на движок документов, названия влезают
в поля Learning, годятся в имена записей и в названия, которые Desk выводит
без экранирования, в пакете агента нет ответов квиза, схемы уроков
работают в окне без сети (`releases.diagrams`), цели уроков по компетенциям —
только у релиза на каталоге компетенций. Коды — как у валидатора компилятора
курса: автор видит одну беду одним именем с обеих сторон.
Содержание текстов не проверяется: это методика, её держит компилятор.
"""

from lms_frappe_app.agent_learning.artifacts.schema import КЛЮЧ
from lms_frappe_app.agent_learning.errors import НАЗВАНИЕ_С_УГЛОВЫМИ, УГЛОВЫЕ
from lms_frappe_app.agent_learning.releases import diagrams as схемы

ДЛИНА_DATA = 140
#: Имя главы и урока Learning — `{####} {название}`: на номер и пробел уходит
#: пять знаков.
ДЛИНА_С_НОМЕРОМ = ДЛИНА_DATA - 5
#: Знаки, которых не бывает в названиях глав, уроков, домашек и документа.
#: `Why:` у глав и уроков Frappe не принимает их в имени записи
#: (`frappe.model.naming.validate_name`): имя главы и урока Learning — номер и
#: название, и такое название роняло публикацию необработанным `NameError`
#: посреди записи, а не отказом по контракту. Прочие правила `validate_name`
#: названию не грозят: имя с номером впереди не пусто, не совпадает с именем
#: доктайпа и не начинается с `New <доктайп>`. У домашки и документа — см.
#: `errors.запретить_угловые`.
ЗАПРЕЩЕНО_В_НАЗВАНИИ = УГЛОВЫЕ
#: Ключи ответов квиза (`lessons[].quiz.answers`): в пакете агента их быть не может.
КЛЮЧИ_ОТВЕТОВ = frozenset({"answers", "correct"})


def проблемы(релиз: dict) -> tuple[list[dict], list[dict]]:
	"""(критичные, предупреждения) — списки `{code, where, …}`. Релиз уже прошёл схему."""
	критичные: list[dict] = []
	предупреждения: list[dict] = []
	_ключи(релиз, критичные)
	_ссылки(релиз, критичные)
	_порядок_глав(релиз, критичные)
	_квиз(релиз, критичные, предупреждения)
	_документ(релиз, критичные)
	_компетенции(релиз, критичные)
	_длины(релиз, критичные)
	_названия(релиз, критичные)
	критичные.extend(ответы_в_пакете(релиз.get("agent", {})))
	критичные.extend(_схемы(релиз))
	_пустые_тексты(релиз, предупреждения)
	_карточка_курса(релиз, предупреждения)
	_неполный_перевод(релиз, предупреждения)
	return критичные, предупреждения


def _повторы(ключи: list[str], где: str, найдено: list) -> None:
	видел: set[str] = set()
	for ключ in ключи:
		if ключ in видел:
			найдено.append({"code": "duplicate_key", "where": где, "key": ключ})
		видел.add(ключ)


def _ключи(р: dict, к: list) -> None:
	уроки = р["lessons"]
	_повторы([г["key"] for г in р["chapters"]], "chapters", к)
	_повторы([у["key"] for у in уроки], "lessons", к)
	_повторы([ц["key"] for у in уроки for ц in у["objectives"]], "objectives", к)
	_повторы([в["key"] for у in уроки for в in у["quiz"]["questions"]], "questions", к)
	_повторы([т["key"] for т in р["course"]["glossary"]], "course.glossary", к)
	# Компетенция входит в одно умение: иначе страница показала бы её дважды.
	_повторы([ключ for у in р["course"].get("skills") or [] for ключ in у["parts"]], "course.skills", к)
	for у in уроки:
		# Пространство пункта — урок: одно заблуждение бывает пунктом в нескольких уроках.
		_повторы([п["key"] for ц in у["objectives"] for п in ц["goals"]], f"lessons[{у['key']}].goals", к)
		for в in у["quiz"]["questions"]:
			_повторы([о["key"] for о in в["options"]], f"questions[{в['key']}].options", к)
	if р["document"]:
		_повторы([с["key"] for с in р["document"]["sections"]], "document.sections", к)
		for с in р["document"]["sections"]:
			_повторы([кол["key"] for кол in с["columns"]], f"sections[{с['key']}].columns", к)


def _ссылка(к: list, где: str, ключ: str) -> None:
	к.append({"code": "broken_ref", "where": где, "key": ключ})


def _ссылки(р: dict, к: list) -> None:
	главы = {г["key"]: г for г in р["chapters"]}
	разделы = {с["key"]: с for с in (р["document"] or {}).get("sections", [])}
	уроки = {у["key"] for у in р["lessons"]}
	for г in р["chapters"]:
		for ключ in г["lessons"]:
			if ключ not in уроки:
				_ссылка(к, f"chapters[{г['key']}].lessons", ключ)
	for у in р["lessons"]:
		if у["chapter"] not in главы:
			_ссылка(к, f"lessons[{у['key']}].chapter", у["chapter"])
		elif у["key"] not in главы[у["chapter"]]["lessons"]:
			_ссылка(к, f"chapters[{у['chapter']}].lessons", у["key"])
		for раздел in у["sections"]:
			if раздел not in разделы:
				_ссылка(к, f"lessons[{у['key']}].sections", раздел)
		цели = {ц["key"] for ц in у["objectives"]}
		вопросы = {в["key"] for в in у["quiz"]["questions"]}
		for в in у["quiz"]["questions"]:
			if в["objective"] not in цели:
				_ссылка(к, f"questions[{в['key']}].objective", в["objective"])
		for лишний in sorted(set(у["quiz"]["answers"]) - вопросы):
			_ссылка(к, f"lessons[{у['key']}].quiz.answers", лишний)
	for с in разделы.values():
		колонки = {кол["key"] for кол in с["columns"]}
		for кол in с["columns"]:
			if isinstance(кол["required"], dict) and кол["required"]["if_column"] not in колонки:
				_ссылка(
					к, f"sections[{с['key']}].columns[{кол['key']}].required", кол["required"]["if_column"]
				)
		if "chain" in с and с["chain"]["who"] not in колонки:
			_ссылка(к, f"sections[{с['key']}].chain.who", с["chain"]["who"])
	for пункт in (р["document"] or {}).get("summary") or []:
		if пункт["section"] not in разделы:
			_ссылка(к, "document.summary", пункт["section"])
		elif пункт["column"] not in {кол["key"] for кол in разделы[пункт["section"]]["columns"]}:
			_ссылка(к, "document.summary", f"{пункт['section']}.{пункт['column']}")
	_ссылки_пакета(р, к)


def _ссылки_пакета(р: dict, к: list) -> None:
	"""Ключи пакета агента — из публичной части: срез `agent.lessons.<урок>` —
	урока релиза, его `items` — пунктов целей этого урока, `sections` —
	разделов документа, `competencies` — компетенций карты курса: у релиза на
	каталоге их сверяет публикация по базе (`catalog.read.проблемы_релиза`), у
	релиза без каталога карты нет и любой ключ — битая ссылка. Нити входной
	проверки — `_нити_проверки`.

	Пакет непрозрачен (схема его не описывает): сверяются только ключи и
	только там, где часть — объект; тексты не читаются. Полноты сервер не
	требует — урок без среза и пункт или раздел без записи в срезе не ошибка.

	`Why:` срез урока ложится в строку урока индекса, запись пункта отдаётся
	по ключу урока и пункта, запись раздела называет раздел документа, нить —
	уроки, которые она покрывает. Ключ, которого нет в публичной части, лёг бы
	в неизменяемый релиз ссылкой в никуда.
	"""
	уроки = {у["key"]: у for у in р["lessons"]}
	_нити_проверки(р, уроки, к)
	пакет = р.get("agent")
	срезы = пакет.get("lessons") if isinstance(пакет, dict) else None
	if not isinstance(срезы, dict):
		return
	разделы = {с["key"] for с in (р["document"] or {}).get("sections", [])}
	на_каталоге = "catalog" in р
	for ключ, срез in срезы.items():
		урок = уроки.get(ключ)
		if урок is None:
			_ссылка(к, "agent.lessons", ключ)
			continue
		if not isinstance(срез, dict):
			continue
		свои = {
			"items": {п["key"] for ц in урок["objectives"] for п in ц["goals"]},
			"sections": разделы,
			**({} if на_каталоге else {"competencies": set()}),
		}
		for часть, ключи in свои.items():
			if isinstance(срез.get(часть), dict):
				for лишний in срез[часть]:
					if лишний not in ключи:
						_ссылка(к, f"agent.lessons.{ключ}.{часть}", лишний)


#: Место нитей входной проверки в релизе.
НИТИ_ПРОВЕРКИ = "agent.entry_check.strands"


def _нити_проверки(р: dict, уроки: dict, к: list) -> None:
	"""Нити входной проверки (`agent.entry_check.strands`, список): нить — объект с
	непустым строковым `key`, ключи нитей без повторов, уроки нити (`lessons`) —
	уроки релиза. Нить иной формы — `entry_check_shape` с номером в списке, её
	уроки не сверяются. Части, где нитей нет или они не список, не проверяются.

	`Why:` нить называется ключом в итоге проверки ученика; нить без ключа
	или с ключом соседа легла бы в неизменяемый релиз неотличимой.
	"""
	пакет = р.get("agent")
	проверка = пакет.get("entry_check") if isinstance(пакет, dict) else None
	нити = проверка.get("strands") if isinstance(проверка, dict) else None
	if not isinstance(нити, list):
		return
	ключи: list[str] = []
	for номер, нить in enumerate(нити):
		if not (isinstance(нить, dict) and isinstance(нить.get("key"), str) and нить["key"]):
			к.append({"code": "entry_check_shape", "where": НИТИ_ПРОВЕРКИ, "index": номер})
			continue
		ключи.append(нить["key"])
		if isinstance(нить.get("lessons"), list):
			for ключ in нить["lessons"]:
				if not (isinstance(ключ, str) and ключ in уроки):
					_ссылка(к, f"{НИТИ_ПРОВЕРКИ}[{нить['key']}].lessons", ключ)
	_повторы(ключи, НИТИ_ПРОВЕРКИ, к)


def _компетенции(р: dict, к: list) -> None:
	"""Цели уроков по компетенциям (learning-services#802): в уроке без повторов, и только у
	релиза на каталоге (`catalog`, learning-services#825) — у релиза без каталога карты
	компетенций нет, и цель — битая ссылка. Что слаг цели — компетенция опубликованного
	каталога, проверяет публикация по базе (`catalog.read.проблемы_релиза`).

	`Why:` по целям уроков сервер проверяет закрытие урока и открывает уровни
	(learning-services#803); ссылка в никуда легла бы в неизменяемый релиз.
	"""
	на_каталоге = "catalog" in р
	for у in р["lessons"]:
		где = f"lessons[{у['key']}].competencies"
		свои = [ц["competency"] for ц in у.get("competencies") or []]
		_повторы(свои, где, к)
		if not на_каталоге:
			for ключ in свои:
				_ссылка(к, где, ключ)


def _схемы(р: dict) -> list[dict]:
	"""Схемы уроков в пакете агента (`releases.diagrams`): срез — объект, схемы — список."""
	пакет = р.get("agent")
	срезы = пакет.get("lessons") if isinstance(пакет, dict) else None
	return схемы.проблемы(срезы) if isinstance(срезы, dict) else []


def _порядок_глав(р: dict, к: list) -> None:
	по_главам = [ключ for г in р["chapters"] for ключ in г["lessons"]]
	по_урокам = [у["key"] for у in р["lessons"]]
	if по_главам != по_урокам:
		к.append({"code": "chapter_order", "where": "chapters", "expected": по_урокам, "received": по_главам})


def _квиз(р: dict, к: list, п: list) -> None:
	for у in р["lessons"]:
		ответы = у["quiz"]["answers"]
		for в in у["quiz"]["questions"]:
			где = f"questions[{в['key']}]"
			# Как сверка ответа (`quiz._привести`): без регистра и лишних пробелов.
			тексты = [" ".join(о["text"].lower().split()) for о in в["options"]]
			if len(set(тексты)) != len(тексты):
				# Why: ответ текстом и ключ варианта попытки находятся по тексту
				# варианта (`release_quiz.варианты_попытки`) — повтор их путает.
				к.append({"code": "duplicate_option_text", "where": f"{где}.options"})
			ответ = ответы.get(в["key"])
			if not ответ:
				к.append({"code": "quiz_correct", "where": где, "message": "нет ответа"})
			elif ответ["correct"] not in {о["key"] for о in в["options"]}:
				к.append(
					{"code": "quiz_correct", "where": где, "message": "верный — не вариант этого вопроса"}
				)
			elif not ответ["explanation"].strip():
				п.append({"code": "explanation_missing", "where": где})


def _документ(р: dict, к: list) -> None:
	"""Документ ложится на движок документов: ключи — `artifacts.schema.КЛЮЧ`,
	поля разделов `one` не совпадают друг с другом и с колонками разделов `many`,
	цепочка — только у раздела `many` (`document_chain`), группа и короткая
	подпись колонки и подпись пункта «Коротко» — не из одних пробелов
	(`document_label_empty`).

	`Why:` схема релиза требует у них только непустую строку, а движок
	документов хранит их без пробелов по краям и пустую не принимает: такой
	релиз иначе падал бы посреди публикации, а не проблемой проверки."""
	д = р["document"]
	if not д:
		return
	if not КЛЮЧ.match(д["key"]):
		к.append({"code": "document_key", "where": "document.key", "key": д["key"]})
	поля: list[str] = []
	колонки: set[str] = set()
	for с in д["sections"]:
		if not КЛЮЧ.match(с["key"]):
			к.append({"code": "document_key", "where": f"sections[{с['key']}]", "key": с["key"]})
		if "chain" in с and с["rows"] != "many":
			к.append({"code": "document_chain", "where": f"sections[{с['key']}].chain"})
		for кол in с["columns"]:
			if not КЛЮЧ.match(кол["key"]) or кол["key"] == "id":
				к.append(
					{"code": "document_key", "where": f"sections[{с['key']}].columns", "key": кол["key"]}
				)
			if с["rows"] == "one":
				поля.append(кол["key"])
			else:
				колонки.add(кол["key"])
			for поле in ("group", "short"):
				if поле in кол and not кол[поле].strip():
					к.append(
						{
							"code": "document_label_empty",
							"where": f"sections[{с['key']}].columns[{кол['key']}].{поле}",
						}
					)
	for номер, пункт in enumerate(д.get("summary") or []):
		if not пункт["label"].strip():
			к.append({"code": "document_label_empty", "where": f"document.summary[{номер}].label"})
	for ключ in sorted({имя for имя in поля if поля.count(имя) > 1} | (set(поля) & колонки)):
		к.append(
			{
				"code": "document_key",
				"where": "document.sections",
				"key": ключ,
				"message": "ключ поля занят другим полем или колонкой",
			}
		)


def _длины(р: dict, к: list) -> None:
	def длинно(текст: str, предел: int, где: str) -> None:
		if len(текст) > предел:
			к.append({"code": "text_too_long", "where": где, "limit": предел, "length": len(текст)})

	длинно(р["course"]["title"], ДЛИНА_DATA, "course.title")
	for язык, тексты in _переводы(р).items():
		длинно(тексты["title"], ДЛИНА_DATA, f"course.translations.{язык}.title")
	for г in р["chapters"]:
		длинно(г["title"], ДЛИНА_С_НОМЕРОМ, f"chapters[{г['key']}].title")
	for у in р["lessons"]:
		длинно(у["title"], ДЛИНА_С_НОМЕРОМ, f"lessons[{у['key']}].title")
		if у["homework"]:
			длинно(у["homework"]["title"], ДЛИНА_DATA, f"lessons[{у['key']}].homework.title")
	if р["document"]:
		длинно(р["document"]["title"], ДЛИНА_DATA, "document.title")
		for с in р["document"]["sections"]:
			длинно(с["title"], ДЛИНА_DATA, f"sections[{с['key']}].title")


def _названия(р: dict, к: list) -> None:
	"""Названия без `<` и `>`: глав и уроков — имена записей Learning, домашек и
	документа — `title_field` шаблона домашки и схемы документа."""

	def проверить(название: str, где: str) -> None:
		знаки = [з for з in ЗАПРЕЩЕНО_В_НАЗВАНИИ if з in название]
		if знаки:
			к.append({"code": НАЗВАНИЕ_С_УГЛОВЫМИ, "where": где, "chars": знаки})

	for г in р["chapters"]:
		проверить(г["title"], f"chapters[{г['key']}].title")
	for у in р["lessons"]:
		проверить(у["title"], f"lessons[{у['key']}].title")
		if у["homework"]:
			проверить(у["homework"]["title"], f"lessons[{у['key']}].homework.title")
	if р["document"]:
		проверить(р["document"]["title"], "document.title")


def ответы_в_пакете(пакет) -> list[dict]:
	"""Ключи `answers` и `correct` на любой глубине пакета агента — проблемы `agent_leak`.

	Порядок — порядок пакета; `where` — путь до ключа от `agent`. Ключ, уже
	пойманный, вглубь не разбирается: одна беда — одна проблема. Обход — своим
	стеком: пакет приходит снаружи, и его глубину ничто не ограничивает.

	`Why:` пакет агента уходит токену ученика (агентские методы), и правило
	«эталонов нет ни в одном ответе» держится здесь, а не только в валидаторе
	компилятора (CLAUDE.md §10).
	"""
	найдено: list[dict] = []
	# (значение, путь, утечка): утечка — ключ ответов, о котором надо сообщить.
	стек: list[tuple] = [(пакет, "agent", False)]
	while стек:
		значение, путь, утечка = стек.pop()
		if утечка:
			найдено.append({"code": "agent_leak", "where": путь})
			continue
		if isinstance(значение, dict):
			вложенные = [(в, f"{путь}.{к}", к in КЛЮЧИ_ОТВЕТОВ) for к, в in значение.items()]
		elif isinstance(значение, list):
			вложенные = [(в, f"{путь}[{н}]", False) for н, в in enumerate(значение)]
		else:
			continue
		# Стек берёт с конца: вложенные кладутся задом наперёд, чтобы выйти по порядку.
		стек.extend(reversed(вложенные))
	return найдено


def _пустые_тексты(р: dict, п: list) -> None:
	def пусто(текст: str, где: str) -> None:
		if not текст.strip():
			п.append({"code": "public_text_empty", "where": где})

	пусто(р["course"]["summary"], "course.summary")
	пусто(р["course"]["description"], "course.description")
	for номер, у in enumerate(р["course"].get("skills") or []):
		пусто(у["text"], f"course.skills[{номер}].text")
		for язык, тексты in (у.get("translations") or {}).items():
			if "text" in тексты:
				пусто(тексты["text"], f"course.skills[{номер}].translations.{язык}.text")
	for г in р["chapters"]:
		пусто(г["description"], f"chapters[{г['key']}].description")
	if р["document"]:
		пусто(р["document"]["purpose"], "document.purpose")
		for с in р["document"]["sections"]:
			пусто(с["description"], f"sections[{с['key']}].description")


def _карточка_курса(р: dict, п: list) -> None:
	"""`<` или `>` в названии или карточке курса и в их переводах, в переводе
	названия главы — предупреждение `course_card_markup`.

	`Why:` карточку курса Learning выводят шаблоны и письма Learning без
	экранирования, и при записи в ней чистится HTML (`html_text`): разметка
	может быть вырезана, а `<`, с которого тег не сложился, становится `&lt;`
	— «тег <role>» станет «тег &lt;role>». Отказ закрыл бы курсу такие тексты
	целиком, а предупреждение говорит автору, что они могут дойти не как
	написаны. Переводы карточки и цели анонса из переведённых названий глав
	чистятся так же (`course_translations`).
	"""

	def проверить(текст: str, где: str) -> None:
		if знаки := [з for з in УГЛОВЫЕ if з in текст]:
			п.append({"code": "course_card_markup", "where": где, "chars": знаки})

	for поле in ("title", "summary", "description"):
		проверить(р["course"][поле], f"course.{поле}")
	for язык, тексты in _переводы(р).items():
		for поле in ("title", "summary", "description"):
			if поле in тексты:
				проверить(тексты[поле], f"course.translations.{язык}.{поле}")
	for г in р["chapters"]:
		for язык, тексты in (г.get("translations") or {}).items():
			проверить(тексты["title"], f"chapters[{г['key']}].translations.{язык}.title")


def _переводы(р: dict) -> dict:
	"""Переводы карточки курса (`course.translations`): язык → тексты; нет — `{}`."""
	return р["course"].get("translations") or {}


def _неполный_перевод(р: dict, п: list) -> None:
	"""Язык карточки курса, на который переведены не все главы, —
	предупреждение `translation_partial` (`lang`, `keys` — главы без перевода).

	Цель анонса у главы без перевода на этот язык показывается по-русски
	(`service.переводы_карточки`)."""
	for язык in _переводы(р):
		без_перевода = [г["key"] for г in р["chapters"] if язык not in (г.get("translations") or {})]
		if без_перевода:
			п.append({"code": "translation_partial", "where": "chapters", "lang": язык, "keys": без_перевода})
