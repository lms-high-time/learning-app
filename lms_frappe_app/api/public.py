# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Витрина курса — методы, которые зовут страницы Learning, а не агент.

`Why:` карту курса показывают и гостю, которому курс открывают до
регистрации. Прочие методы ученика требуют входа: у них есть ученик, чьи
данные они отдают, а здесь наружу идёт только состав курса, цели его уроков
и то, куда вести ученика с урока.
"""

from collections.abc import Collection
from urllib.parse import quote

import frappe
from frappe import _

from lms_frappe_app.agent_learning import announcements, permissions, testers
from lms_frappe_app.agent_learning import course_translations as переводы_курса
from lms_frappe_app.agent_learning import programs as программы
from lms_frappe_app.agent_learning import spaces as пространства
from lms_frappe_app.agent_learning.artifacts import data, fill, schema
from lms_frappe_app.agent_learning.artifacts.course import _схемы_курса
from lms_frappe_app.agent_learning.artifacts.document import (
	_записи_курса,
	_новое,
	кратко,
	сводка_разделов,
)
from lms_frappe_app.agent_learning.catalog import read as каталог
from lms_frappe_app.agent_learning.competencies import evidence
from lms_frappe_app.agent_learning.competencies import views as представления
from lms_frappe_app.agent_learning.constants import ПРОЙДЕН
from lms_frappe_app.agent_learning.doctype.agent_learning_settings.agent_learning_settings import (
	ПУТЬ_ЧАТА,
	адрес_сервиса,
	веб_уроки_ученика,
	пробных_уроков,
)
from lms_frappe_app.agent_learning.errors import КУРС_НЕ_НАЙДЕН, УРОК_НЕ_НАЙДЕН, Отказ
from lms_frappe_app.agent_learning.releases import index
from lms_frappe_app.agent_learning.runs import service as прохождения
from lms_frappe_app.agent_learning.structure import уроки_курса, уроки_по_главам
from lms_frappe_app.api import запрос_агента, контракт, текущий_пользователь
from lms_frappe_app.api.student import _пройденные, _следующий_урок

#: Куда вести ученика, когда веб-чат недоступен: там шаги подключения агента.
СТРАНИЦА_АГЕНТА = "/lms/agent"


@frappe.whitelist(allow_guest=True, methods=["GET"])
@контракт
def course_map(course: str, space: str | None = None) -> dict:
	"""Карта курса: главы, уроки, цели уроков и покрытие целей.

	Покрытие приходит только зачисленному на курс из релиза и только его
	собственное, из прохождений уроков: у начатой цели появляется поле
	`status`. Прочим поля нет вовсе — `null` был бы неотличим от «цель не
	разобрана», а отсутствие ключа спутать не с чем.

	Цели урока курса из релиза — тексты целей релиза, без пунктов. У курса
	без релиза целей у уроков нет — пустые списки.

	Зачин урока (`hook`) обращён к ученику и виден всем. Зачисленному — ещё
	пройденность урока (`completed`) и следующий незакрытый урок курса
	(`next_lesson`): из них страница курса рисует программу с отметкой статуса
	(learning-services#322). Прочим этих ключей нет — по тому же правилу, что
	у `status` цели.

	`documents` — документы курса, которые ученик собирает по ходу, и у урока
	`blocks` — какие их блоки собирают на нём (learning-services#340). Видны
	всем: что курс оставит после себя, — его обещание; у блока — описание
	для ученика. Зачисленному — ещё заполненность документа и блока. У документа —
	`purpose`, зачем он ученику (`null`, если автор не написал), и `blocks`: все его разделы по порядку, `key` и `title`, зачисленному — и
	`filled` (learning-services#856). Зачисленному на сайте у документа — ещё
	`new_since_visit`, сколько ответов агент записал после просмотра, как в
	перечне у `artifact`; агенту по Bearer ключа нет (learning-services#953).

	У главы — описание из действующего релиза; зачисленному — ещё прогресс
	главы, как у `course_outline` (learning-services#547).

	`competencies` — компетенции курса на каталоге для вкладки «Умения»
	(learning-services#843, #854): интегративные карты курса со своими
	составляющими, за ними базовые вне интегративных (`views.для_витрины`).
	Видны всем; у курса без релиза, без каталога или без целей по
	компетенциям — пустой список. У компетенции и у каждой её составляющей —
	`target`, цель курса: наивысшая цель среди уроков релиза, у компетенции без
	своих целей (составляющая, которую курс отдельно не ведёт) — `null`.
	Зачисленному у компетенций с целью — ещё его `status` (`locked` — курс её
	ещё не открыл, `no_info` — открыта, свидетельств нет, `level`) и `level`
	(1–4 или `null`), как у `my_competencies` (learning-services#857); у
	компетенции без цели и у прочих этих ключей нет.

	`skills` — крупные умения курса, `{title, text, parts}`: их автор пишет для
	страницы курса, `parts` — те же компетенции с целью и уровнем. Нет в
	релизе — пустой список (learning-services#1007).

	Название курса, умения и цели анонса — на языке запроса, если у курса есть их
	перевод (learning-services#738); главы, уроки, цели уроков и компетенции —
	русские.
	"""
	зачислен = _зачислен(course)
	открыт = зачислен or permissions.курс_открыт(course)
	if not открыт and not frappe.db.get_value("LMS Course", course, "published"):
		# Непубликованный курс для постороннего не существует. Отказ доменный,
		# а не 404: тем же кодом отвечают методы авторинга на чужой курс.
		raise Отказ(КУРС_НЕ_НАЙДЕН, _("Course not found"), id=course)
	if not открыт and announcements.анонсирован(course):
		return _анонс(course)

	структура = уроки_по_главам(course)
	порядок = [урок for глава in структура for урок in глава["lessons"]]
	названия = _названия(порядок)
	зачины = _зачины(порядок)
	релиз = прохождения.действующий(course)
	уроки_релиза = index.уроки(релиз) if релиз else []
	цели_уроков = _цели_уроков(course, порядок, frappe.session.user if зачислен else None, релиз, уроки_релиза)
	ученик = frappe.session.user if зачислен else None
	# Статусы уроков нужны и прогрессу глав, и уровням компетенций — одна выборка на обе.
	статусы = прохождения.статусы_уроков(ученик, course) if ученик and релиз else {}
	главы = _главы_карты(course, структура, релиз, уроки_релиза, ученик, статусы)
	# Карта курса — краткая, без похожих и классов, и только при целях по компетенциям: их
	# несут уже прочитанные уроки релиза, и курс без целей не платит за неё ни запроса.
	цели_компетенций = index.цели_из_строк(уроки_релиза)
	компетенции = (
		_компетенции_карты(
			course,
			каталог.карты_по_целям({релиз: цели_компетенций}, кратко=True)[релиз],
			цели_компетенций,
			ученик,
			статусы,
		)
		if цели_компетенций
		else []
	)
	# Умение складывается из компетенций карты: нет их — нечего и читать.
	умения = _умения_курса(релиз, компетенции) if компетенции else []
	номера = {урок: номер for номер, урок in enumerate(порядок, start=1)}
	документы, блоки_уроков = _документы_курса(
		course, frappe.session.user if зачислен else None, space, новое=not запрос_агента()
	)
	ученику = {}
	if зачислен:
		пройдены = _пройденные(frappe.session.user, course)
		следующий = _следующий_урок(frappe.session.user, course)
		ученику = {"next_lesson": следующий["id"] if следующий else None}
		# Тестер проверяет курс до публикации: страница говорит ему об этом
		# (learning-services#393). У остальных ключа нет.
		if testers.тестер(frappe.session.user, course):
			ученику["tester"] = True

	def _урок(урок: str) -> dict:
		данные = {
			"id": урок,
			"number": номера[урок],
			"title": названия.get(урок),
			"hook": зачины.get(урок),
			"objectives": цели_уроков.get(урок, []),
			"blocks": блоки_уроков.get(урок, []),
		}
		if зачислен:
			данные["completed"] = урок in пройдены
		return данные

	return {
		"course": course,
		"title": _название(course),
		**ученику,
		"documents": документы,
		"competencies": компетенции,
		"skills": умения,
		"chapters": [
			{
				"title": глава["title"],
				**главы[глава["name"]],
				"lessons": [_урок(урок) for урок in глава["lessons"]],
			}
			for глава in структура
		],
	}


@frappe.whitelist(allow_guest=True, methods=["GET"])
@контракт
def course_programs(course: str) -> dict:
	"""В какие программы входит курс и заперт ли он программой (learning-services#405).

	Зовёт страница курса: «курс 2 из 3 программы …», а у запертого курса —
	«сначала пройдите …» вместо записи. Видны опубликованные программы и те,
	где вызывающий участник. `locked_by` — курс, который пройти раньше: только
	участнику программы с обязательным порядком, пока предыдущий курс не
	пройден целиком; прочим — `null`.
	"""
	if not _зачислен(course) and not frappe.db.get_value("LMS Course", course, "published"):
		raise Отказ(КУРС_НЕ_НАЙДЕН, _("Course not found"), id=course)
	return {"course": course, "programs": программы.программы_курса(course, frappe.session.user)}


@frappe.whitelist(methods=["GET"])
@контракт
def lesson_entry(lesson: str | None = None, course: str | None = None, space: str | None = None) -> dict:
	"""Вход в урок: зачин, пройден ли урок и куда вести на занятие.

	Зовёт страница урока в браузере. Урок проходится с агентом, а не
	чтением, поэтому страница показывает не материал, а дорогу на занятие:
	в веб-чат на этот урок, пока у ученика остались пробные уроки, иначе — на
	страницу подключения своего агента.

	Только `course` — вход в следующий незакрытый урок этого курса: так кнопка
	«Продолжить» на странице курса ведёт прямо на занятие
	(learning-services#301). `Why:` «текущий урок» Learning двигает таймер
	просмотра, а его мы отключили (#305), и по нему кнопка всегда вела бы на
	первый урок. Курс пройден целиком — первый урок, для повтора.

	Материал и директива сюда не выходят: материал написан для агента, а зачин
	(`lesson_hook`) — единственное в уроке, что обращено к ученику. Цели урока
	— как у урока в `course_map` (learning-services#547).

	Урок курса вне витрины — неопубликованного или анонса — существует только
	для того, кому курс открыт (`permissions.курс_открыт`), как курс в
	`course_map` (learning-services#692).
	"""
	ученик = текущий_пользователь()
	if not lesson and course:
		lesson = _урок_для_продолжения(ученик, course)
	урок = lesson and frappe.db.get_value(
		"Course Lesson", lesson, ["name", "title", "course", "lesson_hook"], as_dict=True
	)
	зачислен = bool(урок) and _зачислен(урок.course)
	if not урок or not (зачислен or permissions.курс_открыт(урок.course)):
		raise Отказ(УРОК_НЕ_НАЙДЕН, _("Lesson not found"), id=lesson or course)

	пройден = frappe.db.exists(
		"LMS Course Progress", {"member": ученик, "lesson": lesson, "status": ПРОЙДЕН}
	)
	return {
		"lesson": урок.name,
		"course": урок.course,
		"title": урок.title,
		"hook": (урок.lesson_hook or "").strip() or None,
		"completed": bool(пройден),
		# Цели урока — как у урока в `course_map`: статус только зачисленному.
		"objectives": _цели_уроков(урок.course, [урок.name], ученик if зачислен else None)[урок.name],
		"study": _куда_на_занятие(ученик, lesson),
		# Курс заперт программой — страница урока ведёт к предыдущему курсу, а
		# не на занятие, которое откажет (#405).
		"program_lock": программы.замок(ученик, урок.course),
		# Что из документа курса собирают на этом занятии (#340); ученику
		# курса — с отметкой, готов ли блок.
		"blocks": _документы_курса(урок.course, ученик if зачислен else None, space)[1].get(
			урок.name, []
		),
	}


def _урок_для_продолжения(ученик: str, course: str) -> str | None:
	"""Первый незакрытый урок курса, а у пройденного курса — первый урок."""
	следующий = _следующий_урок(ученик, course)
	if следующий:
		return следующий["id"]
	уроки = уроки_курса(course)
	return уроки[0] if уроки else None


def _куда_на_занятие(ученик: str, lesson: str) -> dict:
	"""Веб-чат на урок, если он ответит, иначе страница подключения агента (`дорога_на_занятие`)."""
	сервис = адрес_сервиса()
	использовано = веб_уроки_ученика(ученик)
	return дорога_на_занятие(lesson, сервис, использовано, пробных_уроков())


def дорога_на_занятие(lesson: str, сервис: str, использовано: Collection[str], пробных: int) -> dict:
	"""`{channel, url, demo_left}` — без базы.

	`сервис` — адрес сервиса агента (`адрес_сервиса`, пусто — сервиса нет),
	`использовано` — уроки, начатые в веб-чате, `пробных` — число пробных
	уроков. Веб-чат — когда сервис есть и урок уже начат в чате или пробные
	остались. Урок, уже начатый в веб-чате, пробного не тратит — туда чат
	пустит всегда, тем же правилом, что и `start_lesson` с каналом `web`.
	"""
	осталось = max(пробных - len(использовано), 0)
	if сервис and (lesson in использовано or осталось):
		return {
			"channel": "web",
			"url": f"{сервис}{ПУТЬ_ЧАТА}?lesson={quote(lesson, safe='')}",
			"demo_left": осталось,
		}
	return {"channel": "agent", "url": СТРАНИЦА_АГЕНТА, "demo_left": осталось}


def _зачислен(course: str) -> bool:
	"""Записан ли вызывающий на курс. Гость — никогда."""
	пользователь = frappe.session.user
	if not пользователь or пользователь == "Guest":
		return False
	return bool(frappe.db.exists("LMS Enrollment", {"member": пользователь, "course": course}))


def _названия(уроки: list[str]) -> dict[str, str]:
	"""Названия уроков одним запросом на весь курс."""
	if not уроки:
		return {}
	return {
		урок.name: урок.title
		for урок in frappe.get_all(
			"Course Lesson", filters={"name": ("in", уроки)}, fields=["name", "title"]
		)
	}


def _зачины(уроки: list[str]) -> dict[str, str | None]:
	"""Зачины уроков одним запросом; пустой — `None`, как у `lesson_entry`."""
	if not уроки:
		return {}
	return {
		урок.name: (урок.lesson_hook or "").strip() or None
		for урок in frappe.get_all(
			"Course Lesson", filters={"name": ("in", уроки)}, fields=["name", "lesson_hook"]
		)
	}


def _название(course: str) -> str:
	"""Название курса на языке запроса: перевод карточки, а без него — русское
	(learning-services#738)."""
	название, переводы = frappe.db.get_value("LMS Course", course, ["title", переводы_курса.ПОЛЕ])
	return переводы_курса.перевод(переводы, переводы_курса.язык_запроса()).get("title") or название


def _анонс(course: str) -> dict:
	"""Карта анонсированного курса: только цели курса, без программы.

	Главы, уроки, документы и компетенции анонса остаются закрытыми: курс ещё
	собирается, и его состав меняется (learning-services#389). `notify` — подписан ли
	вызывающий на письмо о выходе; гостю ключа нет, как `status` у цели.
	"""
	данные = {
		"course": course,
		"title": _название(course),
		"upcoming": True,
		"objectives": announcements.цели_курса(course, переводы_курса.язык_запроса()),
		"documents": [],
		"competencies": [],
		"skills": [],
		"chapters": [],
	}
	if frappe.session.user != "Guest":
		данные["notify"] = announcements.подписан(frappe.session.user, course)
	return данные


def _главы_карты(
	course: str,
	структура: list[dict],
	релиз: str | None,
	уроки_релиза: list,
	ученик: str | None,
	статусы: dict[str, str],
) -> dict[str, dict]:
	"""Глава карты → `{description}` из индекса действующего релиза; `ученик`
	(зачисленный) получает ещё `status`, `lessons_total` и `lessons_passed` —
	те же, что у `course_outline` (`runs.прогресс_глав`).

	Глава записи узнаётся по своему ключу (`Course Chapter.chapter_key`,
	learning-services#514) — одной выборкой на курс. Курс без релиза —
	`description: null`, без прогресса: его считают прохождения уроков релиза.
	"""
	if not релиз:
		return {глава["name"]: {"description": None} for глава in структура}
	ключ_главы = dict(
		frappe.get_all(
			"Course Chapter",
			filters={"name": ("in", [г["name"] for г in структура] or [""])},
			fields=["name", "chapter_key"],
			as_list=True,
		)
	)
	главы_релиза = {г["key"]: г for г in index.главы(релиз)}
	прогресс = {}
	if ученик:
		уроки_глав = {ключ: [] for ключ in главы_релиза}
		for у in уроки_релиза:
			уроки_глав.setdefault(у.chapter_key, []).append(у.lesson_key)
		прогресс = {
			п["key"]: {к: п[к] for к in ("status", "lessons_total", "lessons_passed")}
			for п in прохождения.прогресс_глав(уроки_глав, статусы)
		}
	итог = {}
	for глава in структура:
		ключ = ключ_главы.get(глава["name"])
		описание = (главы_релиза.get(ключ) or {}).get("description")
		итог[глава["name"]] = {"description": описание or None, **прогресс.get(ключ, {})}
	return итог


#: Действующий релиз ещё не прочитан: `None` у релиза — «у курса его нет».
_НЕ_ПРОЧИТАН = object()


def _цели_уроков(
	course: str,
	уроки: list[str],
	ученик: str | None,
	релиз=_НЕ_ПРОЧИТАН,
	уроки_релиза: list | None = None,
) -> dict[str, list[dict]]:
	"""Цели уроков карты: урок → `[{text, status?}]`.

	Курс из релиза — цели уроков действующего релиза; `ученик` (зачисленный)
	получает `status` у цели, начатой в его прохождении (`touched`,
	`covered`): не начатая приходит без ключа, как «не дошли». Статусы —
	сохранённые, простым чтением, без сверки (`runs.статусы_целей`).

	Курс без релиза — пустые списки: цели урока задаёт только релиз.
	`релиз` и `уроки_релиза` — когда вызывающий их уже прочёл.
	"""
	if релиз is _НЕ_ПРОЧИТАН:
		релиз = прохождения.действующий(course)
	if not релиз:
		return {урок: [] for урок in уроки}
	if уроки_релиза is None:
		уроки_релиза = index.уроки(релиз)
	ключи = {у.lesson: у.lesson_key for у in уроки_релиза}
	цели = index.цели(релиз)
	статусы = прохождения.статусы_целей(ученик, course) if ученик else {}
	итог = {}
	for урок in уроки:
		ключ = ключи.get(урок)
		итог[урок] = []
		for цель in цели.get(ключ, []):
			статус = статусы.get((ключ, цель["key"]), прохождения.НЕ_НАЧАТО)
			if статус == прохождения.НЕ_НАЧАТО:
				итог[урок].append({"text": цель["text"]})
			else:
				итог[урок].append({"text": цель["text"], "status": статус})
	return итог


def _компетенции_карты(
	course: str,
	карта: list[dict],
	цели_уроков: dict[str, list[dict]],
	ученик: str | None,
	статусы: dict[str, str],
) -> list[dict]:
	"""Компетенции витрины (`views.для_витрины`) с целью курса и, если есть ученик, его уровнем.

	Цель курса — наивысшая цель компетенции среди уроков релиза. Уровни — по той же карте и тем
	же целям, что `views.для_ученика`, но без основания: журнал читается без текстов, а карта и
	цели уже прочитаны (learning-services#857).
	"""
	цели: dict[str, int] = {}
	for список in цели_уроков.values():
		for ц in список:
			цели[ц["competency"]] = max(цели.get(ц["competency"], 0), ц["target"])
	уровни = (
		{
			у["key"]: у
			for у in представления.уровни_по_данным(
				карта,
				цели_уроков,
				статусы,
				evidence._записи(ученик, course, по_всем_курсам=[к["key"] for к in карта]),
			)
		}
		# Пустая карта (слагов нет в каталоге) — ни статусов, ни журнала: с пустым списком
		# компетенций журнал читался бы по курсу целиком и впустую.
		if ученик and карта
		else {}
	)

	def _с_уровнем(компетенция: dict) -> dict:
		итог = {**компетенция, "target": цели.get(компетенция["key"])}
		if итог["target"] and (у := уровни.get(компетенция["key"])):
			итог["status"] = у["status"]
			итог["level"] = у["level"]
		return итог

	return [
		{**_с_уровнем(к), **({"parts": [_с_уровнем(ч) for ч in к["parts"]]} if "parts" in к else {})}
		for к in представления.для_витрины(карта)
	]


def _умения_курса(релиз: str, компетенции: list[dict]) -> list[dict]:
	"""Крупные умения курса (`course.skills` релиза) на языке запроса (learning-services#1007).

	`parts` — компетенции витрины (`_компетенции_карты`) с целью и уровнем ученика, без вложенных
	частей. Ключ, которого в карте курса нет, пропускается: каталог мог измениться после релиза.
	"""
	по_ключу = {}
	for к in компетенции:
		for ч in (к, *к.get("parts", [])):
			по_ключу.setdefault(ч["key"], {поле: з for поле, з in ч.items() if поле != "parts"})
	язык = переводы_курса.язык_запроса()
	итог = []
	for у in index.умения(релиз):
		тексты = (у.get("translations") or {}).get(язык) or у
		итог.append(
			{
				"title": тексты["title"],
				"text": тексты["text"],
				"parts": [по_ключу[ключ] for ключ in у["parts"] if ключ in по_ключу],
			}
		)
	return итог


def _документы_курса(
	course: str, ученик: str | None, space: str | None, новое: bool = False
) -> tuple[list[dict], dict[str, list[dict]]]:
	"""Документы курса и их блоки по урокам; ученику — с заполненностью в пространстве.

	Один проход на курс: схемы документов и, если есть ученик, его данные
	по всем документам сразу — так же, как перечень у `artifact`. `space` —
	чей документ показывать; без него — по правилу `spaces.пространство_курса`.
	С `новое` ученику — ещё `new_since_visit`, как в перечне у `artifact`:
	отметки агента читаются той же выборкой.
	"""
	схемы = _схемы_курса(course)
	if not схемы:
		return [], {}
	записи = (
		_записи_курса(ученик, course, пространства.пространство_курса(ученик, course, space), новое)
		if ученик
		else {}
	)
	данные = {slug: data.данные(запись.data) for slug, запись in записи.items()}
	документы: list[dict] = []
	по_урокам: dict[str, list[dict]] = {}
	for схема in схемы:
		# Назначение документа — вместо общей фразы на странице курса (learning-services#1007).
		документ = {"artifact": схема.slug, "title": схема.title, "purpose": схема.purpose or None}
		свои = (данные.get(схема.slug) or data.данные(None)) if ученик else None
		# Разделы документа — что именно в нём окажется (learning-services#856): ключ и
		# название по порядку схемы; зачисленному — ещё заполненность, как у блока урока,
		# и состояние раздела, как в перечне документов (`fill.состояние`, learning-services#953).
		if ученик:
			сводка = сводка_разделов(схема, свои)
			сводка["blocks"] = [{**р, "filled": р["state"] == fill.ГОТОВ} for р in сводка["blocks"]]
			документ.update(сводка)
			if новое:
				запись = записи.get(схема.slug)
				документ["new_since_visit"] = len(_новое(схема, свои, запись)) if запись else 0
		else:
			документ["blocks"] = [
				{"key": р["key"], "title": р["title"]} for р in map(schema.раздел, схема.blocks)
			]
		документы.append(документ)
		for блок in схема.blocks:
			if блок.lesson:
				по_урокам.setdefault(блок.lesson, []).append(кратко(схема, блок, свои))
	return документы, по_урокам
