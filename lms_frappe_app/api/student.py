# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Методы учебного потока.

Спроектированы вокруг занятия, а не вокруг таблиц: универсального доступа к
записям здесь нет и не будет — иначе агент начнёт изобретать собственные
сценарии в обход педагогики и прав.
"""

import json
import re
from collections.abc import Callable
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.model.delete_doc import delete_dynamic_links
from frappe.query_builder import Order
from frappe.utils import get_system_timezone, getdate, now_datetime, nowdate

from lms_frappe_app.agent_learning import announcements, entry_check, html_text, quiz, release_quiz
from lms_frappe_app.agent_learning import homework as домашка
from lms_frappe_app.agent_learning import signals as сигналы
from lms_frappe_app.agent_learning.access import (
	НЕ_ЗАЧИСЛЕН,
	организация_приостановлена,
	доступен_курс,
	ОРГАНИЗАЦИЯ_ПРИОСТАНОВЛЕНА,
	курсы_ученика,
	назначения_ученика,
	политика_квиза_для_курса,
)
from lms_frappe_app.agent_learning.artifacts.document import (
	_артефакт_целиком,
	_блоки_урока,
	_перечень_артефактов,
	_пустые_блоки_урока,
	_с_поясом,
	отметить_просмотренным,
)
from lms_frappe_app.agent_learning.artifacts.codes import НЕВЕРНОЕ_ЗНАЧЕНИЕ
from lms_frappe_app.agent_learning.consent import от_имени
from lms_frappe_app.agent_learning.artifacts.write import записать_блок
# Функцией, а не модулем: параметр `files` в `submit_homework` затеняет имя.
from lms_frappe_app.agent_learning.oauth_client import агент_запроса
from lms_frappe_app.agent_learning.uploads import из_base64
from lms_frappe_app.agent_learning.write_limits import частота
from lms_frappe_app.agent_learning import programs as программы
from lms_frappe_app.agent_learning import spaces as пространства
from lms_frappe_app.agent_learning.constants import (
	ВИДЫ_ЗАМЕТОК,
	ВИДЫ_РЕПОРТОВ,
	ЗАВЕРШЁННЫЕ,
	ЗАКРЫТЫЕ_РЕПОРТЫ,
	ЗАМЕТКА_НАБЛЮДЕНИЕ,
	ЗАМЕТКА_ПРОЕКТ,
	ЗАМЕТКА_ФАКТ,
	ЗАМЕТКИ_КУРСА,
	ЗАНЯТИЕ_ЗАВЕРШЕНО,
	ИМЯ_ВИДА_РЕПОРТА,
	ИМЯ_СТАТУСА_РЕПОРТА,
	ОТКРЫТЫЕ,
	ПРОЙДЕН,
	СОБЫТИЕ_ВЕРДИКТ,
	ЧЛЕНСТВО_ДЕЙСТВУЕТ,
	СОБЫТИЕ_ДИРЕКТИВА_ВЫДАНА,
	СОБЫТИЕ_ЗАКРЫТИЕ_ОТКАЗАНО,
	СОБЫТИЕ_ОЧЕРЕДЬ_ПРЕДЛОЖЕНА,
	СОБЫТИЕ_ЦЕЛЬ_ЗАСЧИТАНА,
	СТАТУСЫ_РЕПОРТОВ,
)
from lms_frappe_app.agent_learning.doctype.agent_learning_session.agent_learning_session import (
	курс_урока,
)
from lms_frappe_app.agent_learning.doctype.agent_learning_settings.agent_learning_settings import (
	ПУТЬ_ЧАТА,
	адрес_сервиса,
	настройка,
	пробные_уроки_ученика,
	пробных_уроков,
	веб_уроки_ученика,
	нитей_в_вебе,
)
from lms_frappe_app.agent_learning.errors import (
	ЗАНЯТО,
	КУРС_НЕ_В_РЕЛИЗЕ,
	НЕИЗВЕСТНЫЙ_ВИД_РЕПОРТА,
	Отказ,
	УРОК_НЕ_НАЙДЕН,
	ЧУЖОЕ_ЗАНЯТИЕ,
)
from lms_frappe_app.agent_learning.competencies import closing as закрытие_по_компетенциям
from lms_frappe_app.agent_learning.competencies import cross as сквозные_компетенции
from lms_frappe_app.agent_learning.competencies import evidence as свидетельства
from lms_frappe_app.agent_learning.competencies import lesson as компетенции_урока
from lms_frappe_app.agent_learning.competencies import queue as очередь_компетенций
from lms_frappe_app.agent_learning.competencies import views as представления_карты
from lms_frappe_app.agent_learning.releases import diagrams as схемы
from lms_frappe_app.agent_learning.releases import index
from lms_frappe_app.agent_learning.releases import items as пункты_пакета
from lms_frappe_app.agent_learning.runs import service as прохождения
from lms_frappe_app.agent_learning.permissions import видит_всё
from lms_frappe_app.agent_learning.profile import КЛЮЧИ_ПРОФИЛЯ, заполненность, профиль
from lms_frappe_app.agent_learning.structure import уроки_курса
from lms_frappe_app.api import запрос_агента, контракт, текущий_пользователь

НЕЧЕГО_УЧИТЬ = "nothing_to_study"
#: Схемы с этим ключом нет в уроке занятия (`lesson_diagram`).
СХЕМА_НЕИЗВЕСТНА = "diagram_unknown"
НУЖЕН_КВИЗ = "quiz_required"
#: Входная проверка в начале курса (learning-services#871).
ПРОВЕРКА_НЕ_ПРОВЕДЕНА = "entry_check_pending"
ПРОВЕРКА_ЗАПИСАНА = "entry_check_recorded"
ПРОВЕРКА_НЕ_НУЖНА = "entry_check_not_needed"
ПРОВЕРКА_НЕВЕРНА = "entry_check_invalid"
#: Урок с картой компетенций без квиза (learning-services#809).
КВИЗА_НЕТ = "quiz_not_used"
КОМПЕТЕНЦИИ_НЕ_ПРОВЕРЕНЫ = "competencies_open"
ОЧЕРЕДЬ_НЕ_ПУСТА = "course_queue_open"
ПУНКТЫ_ОТКРЫТЫ = "goals_open"
ЧУЖОЙ_ПРОФИЛЬ = "not_your_profile"
#: Просмотр документа отмечает только страница, сессией (`artifact_seen`).
ПРОСМОТР_НА_САЙТЕ = "artifact_seen_on_site_only"
ПОЛЬЗОВАТЕЛЬ_НЕ_НАЙДЕН = "user_not_found"
ЗАНЯТИЕ_ЗАКРЫТО = "session_closed"
НЕВЕРНОЕ_СОСТОЯНИЕ = "invalid_chat_state"
НЕВЕРНЫЙ_КЛЮЧ_СЦЕНАРИЯ = "invalid_scenario_key"
ДЕМО_ИСЧЕРПАНО = "web_demo_exhausted"
КУРС_НЕ_АНОНС = "course_not_upcoming"
НЕИЗВЕСТНЫЙ_КАНАЛ = "unknown_channel"

#: Откуда пришёл вызов: свой агент ученика или веб-чат платформы. Канал `web`
#: только ограничивает передавшего — подделывать его незачем.
КАНАЛЫ = ("agent", "web")

ПЕРЕПОЛНЕНО = "note_limit_reached"
ЗАМЕТКА_НЕ_НАЙДЕНА = "note_not_found"
НЕИЗВЕСТНЫЙ_ВИД = "unknown_note_kind"
ПУСТОЙ_КЛЮЧ = "note_key_required"
#: Заметка с этим ключом уже есть, а запись просили только новую (`new_only`).
ЗАМЕТКА_ЕСТЬ = "note_exists"

#: Сколько ключей помещается в один набор (`facts`, `observations`) — запасное
#: значение для настройки `student_notes_limit`. Упор в предел — отказ
#: `note_limit_reached`; запись по существующему ключу замещается и предела не
#: двигает.
ЛИМИТ_ЗАМЕТОК = 20


def лимит_заметок() -> int:
	"""Предел заметок из настроек платформы; при пустой настройке — запасной."""
	return настройка("student_notes_limit", ЛИМИТ_ЗАМЕТОК)


ДЛИННАЯ_ЗАМЕТКА = "note_too_long"
ДЛИННЫЙ_КЛЮЧ = "note_key_too_long"
#: Длина текста заметки. `Why:` заметки приходят агенту в каждом `start_lesson`
#: (`history.notes`) — это память о человеке, а не конспект занятия; страница
#: текста вмещает любой факт или наблюдение.
ДЛИНА_ЗАМЕТКИ = 2000
#: Длина ключа заметки — длина поля `Data` в базе.
ДЛИНА_КЛЮЧА = 140


ПУСТОЙ_РЕПОРТ = "report_text_required"


#: Сколько влезает в репорт. `Why:` `objective` в схеме — `Data`, то есть
#: varchar(140), а цель присылает агент, и длина её ничем не ограничена:
#: длинная цель уезжала агенту ошибкой базы мимо контракта, да ещё с
#: присланным текстом в сообщении. Обрезка, а не отказ: и цель, и описание —
#: слова агента о проблеме, и терять сам сигнал из-за длины незачем.
ДЛИНА_ЦЕЛИ = 140
#: Предел описания базой не продиктован: `text` в схеме — `Small Text`, куда
#: влезет и весь разговор. Он про читателя: репорты разбирает человек списком,
#: а пишет их агент, которому ничто не мешает вывалить туда занятие целиком.
#: Две тысячи — примерно страница: хватает объяснить, что не так, и не хватает
#: пересказать урок.
ДЛИНА_ОПИСАНИЯ = 2000
#: Сколько своих репортов ученик получает за раз, свежие сверху. Предел — не
#: про читателя, а про выборку: без него она однажды поднимет всё, что
#: ученик когда-либо писал.
РЕПОРТОВ_УЧЕНИКА = 50


@frappe.whitelist()
@контракт
def list_my_courses(space: str | None = None) -> dict:
	"""Курсы пространства с прогрессом, дедлайнами и просрочками.

	`space` — организация или `personal`; без него — выбранное пространство.
	В личном — все курсы человека, в организации — её (learning-services#346).
	`programs` — программы курса: место в цепочке и что пройти раньше
	(learning-services#405).
	"""
	ученик = текущий_пользователь()
	организация = _названное_или_текущее(ученик, space)
	записи = пространства.курсы(ученик, организация)
	по_программам = программы.программы_курсов([запись["course"] for запись in записи], ученик)
	курсы = []
	for запись in записи:
		# Уроки и пройденное читаются один раз на курс: прежняя редакция
		# строила их заново для прогресса и для следующего урока.
		уроки = уроки_курса(запись["course"])
		пройдены = _пройденные(ученик, запись["course"])
		пройдено = len([урок for урок in уроки if урок in пройдены])
		всего = len(уроки)
		следующий = _первый_непройденный(уроки, пройдены)
		курсы.append(
			{
				"id": запись["course"],
				"title": frappe.db.get_value("LMS Course", запись["course"], "title"),
				"organization": запись["organization"],
				"mandatory": запись["mandatory"],
				"deadline": запись["deadline"],
				"overdue": запись["overdue"],
				"progress": {"lessons_total": всего, "lessons_completed": пройдено},
				"next_lesson": следующий,
				"programs": по_программам.get(запись["course"], []),
			}
		)
	return {"space": пространства.наружу(организация), "courses": курсы}


@frappe.whitelist()
@контракт
def list_catalog(space: str | None = None) -> dict:
	"""Курсы, на которые можно записаться в пространстве: в личном — весь каталог,
	в организации — открытые ею. У курса — его программы (learning-services#405):
	агент предлагает цепочку и не зовёт на курс, запертый порядком."""
	ученик = текущий_пользователь()
	организация = _названное_или_текущее(ученик, space)
	курсы = пространства.каталог(ученик, организация)
	по_программам = программы.программы_курсов([курс["id"] for курс in курсы], ученик)
	return {
		"space": пространства.наружу(организация),
		"courses": [{**курс, "programs": по_программам.get(курс["id"], [])} for курс in курсы],
	}


@frappe.whitelist(methods=["POST"])
@частота("запись")
@контракт
def enroll(course: str, space: str | None = None) -> dict:
	"""Записывает ученика на курс из каталога пространства.

	В организации запись — её назначение по выбору ученика: курс попадает в её
	пространство и отчёт.
	"""
	ученик = текущий_пользователь()
	организация = _названное_или_текущее(ученик, space)
	можно, причина = пространства.можно_записаться(ученик, course, организация)
	if not можно:
		raise Отказ(причина, _("You can't enroll in this course"), course=course)
	# Участник программы с обязательным порядком не записывается через голову
	# предыдущего курса (learning-services#405).
	программы.требовать_порядок(ученик, course)
	пространства.записать(ученик, course, организация)

	return {
		"space": пространства.наружу(организация),
		"course": course,
		"title": frappe.db.get_value("LMS Course", course, "title"),
		"first_lesson": _следующий_урок(ученик, course),
	}


@frappe.whitelist(methods=["POST"])
@частота("запись")
@контракт
def notify_when_released(course: str, notify: bool | int | str = True) -> dict:
	"""Подписывает ученика на письмо о выходе анонсированного курса — или,
	с `notify=false`, снимает подписку.

	На анонс записаться нельзя (`enroll` отказывает `course_upcoming`), и это
	то, что можно сделать вместо записи. Повторный вызов ничего не меняет.
	Письмо уходит, когда куратор открывает курс (learning-services#389).
	Отписаться можно и от курса, который уже не анонс: подписка без анонса
	никому не нужна (learning-services#391).
	"""
	ученик = текущий_пользователь()
	подписать = notify not in (False, 0, "0", "false", "False")
	if подписать:
		if not announcements.анонсирован(course):
			raise Отказ(КУРС_НЕ_АНОНС, _("This course isn't coming soon"), course=course)
		announcements.подписать(ученик, course)
	else:
		announcements.отписать(ученик, course)
	return {
		"course": course,
		"title": frappe.db.get_value("LMS Course", course, "title"),
		"notify": подписать,
	}


@frappe.whitelist()
@контракт
def course_outline(course: str) -> dict:
	"""Дерево курса из релиза: главы с прогрессом, уроки с целями, разделами документа и домашкой.

	`Why:` без этого агент видит только следующий незакрытый урок и не может
	вернуться к пройденному — идентификатор взять неоткуда.

	Только чтение: статусы — сохранённые в прохождениях ученика, без
	блокировки и сверки (`runs.прогресс_глав`); прохождений метод не заводит.
	Цели — уровень, который видит ученик: без пунктов и свидетельств. Порядок —
	действующего релиза.
	"""
	ученик = текущий_пользователь()
	_требовать_доступ_к_курсу(ученик, course)
	релиз = прохождения.действующий(course)
	if not релиз:
		raise Отказ(КУРС_НЕ_В_РЕЛИЗЕ, "У курса нет действующего релиза", course=course)

	главы = index.главы(релиз)
	уроки = index.уроки(релиз)
	цели = index.цели(релиз)
	разделы = index.разделы(релиз)
	статус_урока = прохождения.статусы_уроков(ученик, course)
	статус_цели = прохождения.статусы_целей(ученик, course)
	уроки_глав: dict[str, list[dict]] = {г["key"]: [] for г in главы}
	текущий = next(
		(у.lesson_key for у in уроки if статус_урока.get(у.lesson_key) != прохождения.ПРОЙДЕН), None
	)
	for у in уроки:
		домашка = json.loads(у.homework) if у.homework else None
		уроки_глав[у.chapter_key].append(
			{
				"id": у.lesson,
				"key": у.lesson_key,
				"title": у.title,
				"hook": у.hook or None,
				"completed": статус_урока.get(у.lesson_key) == прохождения.ПРОЙДЕН,
				"current": у.lesson_key == текущий,
				"objectives": [
					{**ц, "status": статус_цели.get((у.lesson_key, ц["key"]), прохождения.НЕ_НАЧАТО)}
					for ц in цели.get(у.lesson_key, [])
				],
				"sections": [разделы[к] for к in json.loads(у.section_keys or "[]") if к in разделы],
				"homework": {"title": домашка["title"]} if домашка else None,
			}
		)
	прогресс = прохождения.прогресс_глав(
		{к: [у["key"] for у in свои] for к, свои in уроки_глав.items()}, статус_урока
	)
	return {
		"course": course,
		# `прогресс_глав` идёт в порядке `уроки_глав`, то есть глав релиза.
		"chapters": [
			{**г, **п, "lessons": уроки_глав[г["key"]]} for г, п in zip(главы, прогресс)
		],
		# Место курса в программах — агент видит цепочку и из программы курса
		# (learning-services#405).
		"programs": программы.программы_курса(course, ученик),
	}


@frappe.whitelist(methods=["POST"])
@частота("запись")
@контракт
def start_lesson(
	lesson: str | None = None,
	course: str | None = None,
	space: str | None = None,
	channel: str = "agent",
	frame: bool | int | str = True,
) -> dict:
	"""Начинает занятие по уроку курса из релиза: прохождение, занятие и пакет агента.

	`course` без `lesson` — следующий незакрытый урок этого курса. `Why:`
	без него выбор шёл по всем курсам ученика, и «продолжим Lean Canvas»
	открывало урок другого курса (lms-platform#337). `lesson` важнее.

	`channel` — `web`, когда урок идёт в веб-чате платформы: там модель
	оплачивает платформа, и число уроков ограничено настройкой.

	`space` — пространство, в чей документ пишет занятие (организация или
	`personal`). Без него — пространство открытого занятия по курсу, иначе
	выбранное, если курс в нём есть, иначе личное (learning-services#346).

	`frame` — отдать рамку курса. `Why:` протокол MCP сессий не хранит, и
	сервер не знает, видел ли агент рамку в этом разговоре: агент просит её
	сам, один раз (learning-services#506).

	Все отказы — до первой записи: отказ уходит успешным ответом, и
	транзакция коммитится. Блокировки — прохождение, затем занятие, как у
	квиза и закрытия урока.
	"""
	ученик = текущий_пользователь()
	if channel not in КАНАЛЫ:
		raise Отказ(НЕИЗВЕСТНЫЙ_КАНАЛ, _("The lesson channel must be agent or web"), channel=channel)
	lesson = lesson or (
		_выбрать_урок_курса(ученик, course)
		if course
		else _выбрать_урок(ученик, _названное_или_текущее(ученик, space))
	)

	курс = _курс_урока(lesson)
	# Назначения читаются один раз на вызов: они нужны и списку курсов, и
	# политике квиза ниже, а прежде каждый спрашивал их у базы сам.
	назначения = назначения_ученика(ученик)
	# Один обход вместо трёх: доступ, сведения о курсе и просрочка берутся
	# из одного и того же списка.
	доступные = {
		запись["course"]: запись for запись in курсы_ученика(ученик, назначения)
	}
	if курс not in доступные:
		причина = (
			ОРГАНИЗАЦИЯ_ПРИОСТАНОВЛЕНА
			if frappe.db.exists("LMS Enrollment", {"member": ученик, "course": курс})
			else НЕ_ЗАЧИСЛЕН
		)
		raise Отказ(причина, _("This course isn't available right now"), course=курс)
	# Запись могла появиться раньше вступления в программу: порядок
	# проверяется и на занятии, а не только при записи (#405).
	программы.требовать_порядок(ученик, курс)

	релиз = прохождения.действующий(курс)
	урок = index.урок_по_записи(релиз, lesson) if релиз else None
	if not урок:
		raise Отказ(
			КУРС_НЕ_В_РЕЛИЗЕ,
			_("This lesson isn't in the course's current release"),
			course=курс,
			lesson=lesson,
		)
	ключ = урок.lesson_key

	if channel == "web":
		_проверить_пробные_уроки(ученик, lesson)

	# Одно на вызов: оно же нужно блокам документа в ответе ниже.
	пространство = пространства.пространство_курса(ученик, курс, space)
	try:
		run, занятие = _прохождение_и_занятие(ученик, курс, ключ, lesson, пространство)
	except frappe.QueryDeadlockError:
		# Why: прохождение читается с блокировкой, а его же сверяет фоновая
		# задача после публикации релиза и параллельные вызовы агента. Гонку
		# MariaDB стенда отдаёт взаимоблокировкой (снимочная изоляция), и
		# транзакция уже испорчена — откат и отказ «повторите», а не 500.
		frappe.db.rollback()
		raise Отказ(
			ЗАНЯТО, _("Another request is changing this lesson right now. Please try again."), lesson=lesson
		)

	# Отметка при любом веб-вызове, а не только при создании: иначе урок,
	# начатый своим агентом, продолжался бы в веб-чате вне счёта.
	if channel == "web" and not занятие.web_chat:
		занятие.db_set("web_chat", 1)
	занятие.записать_событие(СОБЫТИЕ_ДИРЕКТИВА_ВЫДАНА, f"урок {lesson}")

	политика = политика_квиза_для_курса(ученик, курс, назначения)
	сведения = доступные[курс]
	пакет, цели_компетенций = index.пакет_и_компетенции_урока(релиз, ключ)
	карта_ученика = очередь_компетенций.карта_ученика(ученик, курс, релиз, ключ, с_похожими=True)
	# В уроке с картой компетенций квиза нет: урок закрывается по свидетельствам
	# (learning-services#809).
	есть_квиз = index.есть_вопросы(релиз, ключ) and not цели_компетенций
	квиз_обязателен = bool(есть_квиз and политика["quiz_required"])
	рамка, нити = index.рамка_и_нити(релиз)
	история = прохождения.история(ученик, курс, ключ, глубина_переноса())
	# Итоги репортов — только новые: показанный итог второй раз не приходит.
	итоги = _репорты_ученика(ученик, course=курс, только_новые_итоги=True)
	блоки = _блоки_урока(ученик, курс, lesson, пространство)

	ответ = {
		"session": занятие.name,
		"space": пространства.наружу(пространство),
		"lesson": {
			"id": lesson,
			"key": ключ,
			"title": урок.title,
			"hook": урок.hook or None,
			"chapter": {"key": урок.chapter_key, "title": index.название_главы(релиз, урок.chapter_key)},
			"course": курс,
			"overdue": bool(сведения.get("overdue")),
		},
		"course_promise": frappe.db.get_value("LMS Course", курс, "course_promise") or None,
		"start": _состояние_старта(
			ученик, курс, lesson, занятие.name, any(у["objectives_open"] for у in история)
		),
		"lesson_map": прохождения.карта(run),
		"next_step": _шаг_с_компетенциями(
			прохождения.следующий_шаг(run, квиз_обязателен), ученик, курс, релиз, ключ, цели_компетенций
		),
		"resume_from": run.resume_from or None,
		"directive": _текст_пакета(пакет.get("directive")),
		"material": _текст_пакета(пакет.get("material")),
		"section_hints": _подсказки_разделов(пакет),
		# Без HTML: его отдаёт `lesson_diagram` по ключу (learning-services#644).
		"diagrams": схемы.список(пакет),
		# Компетенции урока с целью и составляющие его интегративных — с состоянием у ученика
		# и открытым уровнем; у урока без карты — [] (learning-services#807, #810).
		"competencies": _компетенции_старта(релиз, курс, ключ, цели_компетенций, пакет, карта_ученика),
		# Что стоит посмотреть по курсу при естественном поводе (learning-services#810).
		"competency_queue": карта_ученика["queue"] if карта_ученика else [],
		"history": {
			"lessons": история,
			"notes": _заметки_по_ключам(ученик, курс, index.ключи_рамки(рамка)),
		},
		"closed_reports": итоги,
		# Подсказка «сегодня собираем этот раздел», а не ограничение:
		# update_artifact принимает любой ключ, и ученик волен забежать вперёд.
		"artifact_blocks": блоки,
		"quiz": {
			"required": квиз_обязателен,
			# Доля, как в итоге квиза: `pass_percentage` урока в релизе — проценты. У урока с
			# картой компетенций квиза нет — порога тоже (learning-services#809).
			"pass_threshold": float(урок.pass_percentage or 0) / 100 if not цели_компетенций else None,
			"attempts_left": (
				quiz.осталось_попыток(quiz.попытки_урока(ученик, курс, ключ), политика)
				if есть_квиз
				else None
			),
		},
		# Выводы сервера из истории ученика — коды, фразы складывает сервис
		# (learning-services#416).
		"signals": _сигналы_старта(ученик, курс, lesson, занятие, сведения, run, блоки),
		# Задание урока — целиком; по прошлому — статус и комментарий куратора,
		# ответ ученика — `my_homework(lesson=…)` (learning-services#439).
		**домашка.для_старта(ученик, lesson, курс, пространство, назначения),
	}
	if _флаг(frame):
		ответ["course_frame"] = рамка
	if нити and (проверка := _входная_проверка(занятие, ключ, нити)):
		ответ["entry_check"] = проверка
		if проверка["status"] == "pending":
			ответ["next_step"] = {"kind": "entry_check"}
	if channel == "web":
		# Шапке веб-чата — место урока в курсе и остаток пробы
		# (learning-services#404). Своему агенту — нет: пробы у него не
		# считаются, а порядок уроков стоит запросов на каждую главу, и платить
		# за них на каждом старте незачем.
		ответ["lesson"].update(_место_урока(lesson, курс), web_demo=пробные_уроки_ученика(ученик))
	# Отметка — после сборки ответа: упади она раньше, итог пропал бы для
	# ученика, так и не дойдя до агента.
	_отметить_показанные(итоги)
	return ответ


def _входная_проверка(занятие, ключ: str, нити: list) -> dict | None:
	"""Блок `entry_check` старта (learning-services#871): нити и прошлые итоги, пока курс не начат и
	итога нет, — на любом уроке курса; записанный итог — на каждом уроке курса; проверки нет — `None`.

	Нити выдаются по отметке веб-чата на занятии, а не по каналу вызова: по ней же
	`record_entry_check` решает, какие нити были выданы.
	"""
	итог = entry_check.итог(занятие.student, занятие.course)
	состояние = _состояние_проверки(занятие, нити, итог is not None)
	if состояние == "recorded":
		return entry_check.блок_итога(*итог, нити, ключ)
	if состояние == "pending":
		return entry_check.блок_ожидания(
			entry_check.выданные(нити, bool(занятие.web_chat), нитей_в_вебе()),
			entry_check.прошлые(занятие.student, занятие.course),
		)
	return None


def _состояние_проверки(занятие, нити: list, записан: bool) -> str:
	"""`entry_check.состояние` курса занятия. Начат ли курс, читается, только когда решает ответ."""
	начат = bool(нити) and not записан and entry_check.курс_начат(занятие.student, занятие.course)
	return entry_check.состояние(нити, записан, начат)


def _требовать_проверку(занятие, релиз: str) -> None:
	"""Отказ `entry_check_pending` на любом уроке курса, пока курс не начат и итога входной проверки
	нет (learning-services#871). Отказ — до записи. У релиза без нитей — одна выборка.
	"""
	if not (нити := index.нити(релиз)):
		return
	if _состояние_проверки(занятие, нити, entry_check.записан(занятие.student, занятие.course)) == "pending":
		raise Отказ(
			ПРОВЕРКА_НЕ_ПРОВЕДЕНА,
			"Сначала входная проверка по entry_check из start_lesson; если ученик отказался — "
			"record_entry_check со status: declined",
			session=занятие.name,
		)


def _компетенции_старта(
	релиз: str, курс: str, ключ: str, цели: list[dict], пакет: dict, карта_ученика: dict | None
) -> list[dict]:
	"""Компетенции урока для старта (`competencies.lesson`) с `state` — подтверждённый уровень и
	последний исход у ученика — и `open_level` — до какого уровня курс их открыл (дизайн §4, §7);
	с лучшим подтверждением, похожими и засчётом цели (`competencies.cross.для_старта`,
	learning-services#827)."""
	компетенции = компетенции_урока.для_старта(релиз, цели, пакет)
	if карта_ученика:
		for к in компетенции:
			к["state"] = карта_ученика["state"].get(к["key"], свидетельства.ПУСТО)
			к["open_level"] = карта_ученика["open_levels"].get(к["key"], 0)
		сквозные_компетенции.для_старта(
			компетенции, index.карта_компетенций(релиз), карта_ученика["records"], курс, ключ, цели
		)
	return компетенции


def _прохождение_и_занятие(ученик: str, курс: str, ключ: str, lesson: str, пространство: str | None):
	"""Прохождение урока (с блокировкой), затем занятие по нему — найденное или новое.

	`accepted_at` ставится при первом старте. Незакрытое занятие того же урока
	в том же пространстве переиспользуется: иначе на один урок копились бы
	сессии, которые потом закрывает фоновая задача. Занятие того же урока в
	другом пространстве — другое: оно пишет в другой документ. Занятие,
	открытое без прохождения, получает его.
	"""
	run = прохождения.прохождение(ученик, курс, ключ)
	if not run.accepted_at:
		run.db_set("accepted_at", now_datetime(), update_modified=False)
	занятие = _текущее_занятие(ученик, lesson, пространство)
	if not занятие:
		занятие = frappe.get_doc(
			{
				"doctype": "Agent Learning Session",
				"student": ученик,
				"lesson": lesson,
				"course": курс,
				"organization": пространство,
				"run": run.name,
				"via_trusted_service": 1,
			}
		).insert(ignore_permissions=True)
	elif занятие.run != run.name:
		занятие.db_set("run", run.name, update_modified=False)
	return run, занятие


def _текст_пакета(значение) -> str:
	"""Текст из среза пакета агента: нет или не строка — пустая строка."""
	return значение if isinstance(значение, str) else ""


def _подсказки_разделов(пакет: dict) -> dict[str, str]:
	"""Подсказки агенту по разделам документа из среза урока (`sections`):
	ключ раздела → текст; пустые и не строки не выходят.

	Ключи — разделы документа того же релиза: их сверила публикация
	(`releases.checks._ссылки_пакета`), поэтому отдельной выборки разделов нет.
	"""
	разделы = пакет.get("sections")
	if not isinstance(разделы, dict):
		return {}
	return {ключ: текст for ключ, значение in разделы.items() if (текст := _текст_пакета(значение).strip())}


def _заметки_по_ключам(ученик: str, курс: str, ключи: list[str]) -> dict:
	"""Заметки об ученике для `history`: по ключам «что выяснять» и прочие.

	`by_key` — ключ «что выяснять» → текст самой свежей заметки с этим ключом
	(факт, наблюдение или проект этого курса). `other` — остальные заметки с
	видом и датой; проекты других курсов — пока у этого курса своего нет, с
	курсом. Объём держит предел заметок (`student_notes_limit`).
	"""
	заметки = _заметки(ученик, курс)
	искомые = set(ключи)
	по_ключам: dict[str, str] = {}
	прочие = []
	for поле, вид in (("facts", "fact"), ("observations", "observation"), ("project", "project")):
		for з in заметки[поле]:
			if з["key"] in искомые:
				по_ключам.setdefault(з["key"], з["text"])
			else:
				прочие.append({"key": з["key"], "kind": вид, "text": з["text"], "updated": з["updated"]})
	for з in заметки["projects_elsewhere"]:
		прочие.append(
			{
				"key": з["key"],
				"kind": "project",
				"text": з["text"],
				"updated": з["updated"],
				"course": з["course"],
				"course_title": з["course_title"],
			}
		)
	return {"by_key": {к: по_ключам[к] for к in ключи if к in по_ключам}, "other": прочие}


@frappe.whitelist()
@контракт
def lesson_item(session: str, goal: str) -> dict:
	"""Подробности пункта урока по занятию: вид, обязательность, название, статус и текст пакета агента.

	Только чтение: статус — сохранённый в прохождении ученика, без блокировки
	и сверки (`runs.статус_пункта`); прохождения ещё нет — `open`. Пункт и его
	поля — из действующего релиза, текст — из `items` среза пакета урока; пункту,
	который ситуацию только называет, добавлены её условия (`releases.items`).
	Свидетельства в ответе нет. Урок прохождения занятия снят из действующего
	релиза — отказ `lesson_not_in_release`.
	"""
	занятие = _своё_занятие(session)
	релиз, ключ = _урок_занятия(занятие)
	_требовать_доступ_к_курсу(занятие.student, занятие.course)
	if not index.урок(релиз, ключ):
		raise прохождения.урок_не_в_релизе(занятие.course, ключ, релиз)
	пункты = [п for цель in index.цели_урока(релиз, ключ) for п in цель["goals"]]
	пункт = next((п for п in пункты if п["key"] == goal), None)
	if not пункт:
		raise Отказ(
			прохождения.ПУНКТ_НЕИЗВЕСТЕН,
			"В уроке нет такого пункта",
			goal=goal,
			goals=[п["key"] for п in пункты],
		)
	return {
		"goal": {
			**пункт,
			"status": прохождения.статус_пункта(занятие.student, занятие.course, ключ, goal),
		},
		"details": пункты_пакета.подробности(index.пакет_урока(релиз, ключ).get("items"), goal),
	}


@frappe.whitelist()
@контракт
def lesson_diagram(session: str, key: str) -> dict:
	"""Схема урока по занятию — с HTML, для окна (learning-services#644).

	Только чтение. Схема — из среза пакета агента урока в действующем релизе;
	проверки доступа — как у `lesson_item`.
	"""
	занятие = _своё_занятие(session)
	релиз, урок = _урок_занятия(занятие)
	_требовать_доступ_к_курсу(занятие.student, занятие.course)
	if not index.урок(релиз, урок):
		raise прохождения.урок_не_в_релизе(занятие.course, урок, релиз)
	пакет = index.пакет_урока(релиз, урок)
	схема = схемы.схема(пакет, key)
	if not схема:
		raise Отказ(
			СХЕМА_НЕИЗВЕСТНА,
			"В уроке нет такой схемы",
			key=key,
			diagrams=[с["key"] for с in схемы.список(пакет)],
		)
	return {"diagram": схема}


@frappe.whitelist(methods=["POST"])
@частота("запись")
@контракт
def mark_goal(
	session: str,
	goal: str,
	status: str,
	evidence: str | None = "",
	resume_from: str | None = "",
) -> dict:
	"""Отметка пункта урока по занятию (`runs.отметить`) и активность занятия.

	`resume_from` — заметка «с чего продолжить»: пишется в прохождение тем же
	сохранением, что и отметка; пустая прежнюю не трогает. Занятие без
	прохождения получает его.

	`Why:` отметка двигает активность занятия: иначе фоновая задача бросила бы
	занятие, где агент только отмечает пункты, — других записей в нём нет.

	Отказы — до первой записи, кроме отметки на прохождении: сверка
	прохождения с релизом сохраняется и при отказе отметке (`runs.отметить`).
	Блокировки — прохождение, затем занятие.
	"""
	занятие = _своё_занятие(session)
	релиз, ключ = _открытое_занятие(занятие)
	_требовать_проверку(занятие, релиз)
	прохождения.форма_отметки(status, evidence, resume_from)
	квиз_обязателен = _квиз_обязателен(занятие.student, занятие.course, релиз, ключ)
	try:
		run = занятие.run or _прохождение_занятия(занятие, ключ).name
		ответ, статусы_целей = прохождения.отметить_с_целями(
			run,
			goal,
			status,
			evidence,
			занятие.name,
			квиз_обязателен=квиз_обязателен,
			продолжить=resume_from,
		)
		ответ["next_step"] = _шаг_с_компетенциями(
			ответ["next_step"], занятие.student, занятие.course, релиз, ключ
		)
		занятие.отметить_активность()
		# Сигнал пишет показанное в занятие — внутри той же защиты от гонки.
		ответ["signals"] = _сигналы_отметки(занятие, ответ, статусы_целей)
	except frappe.QueryDeadlockError:
		# Why: как у `start_lesson` — прохождение читается с блокировкой, а
		# гонку MariaDB стенда отдаёт взаимоблокировкой; транзакция испорчена.
		frappe.db.rollback()
		raise Отказ(ЗАНЯТО, "Урок сейчас меняет другой запрос — повторите", session=session)
	return ответ


@frappe.whitelist(methods=["POST"])
@частота("запись")
@контракт
def record_entry_check(
	session: str,
	status: str,
	strands=None,
	summary: str | None = "",
	learner_correction: str | None = "",
) -> dict:
	"""Итог входной проверки — один раз на курс (learning-services#871). Проверка ждёт итога, пока
	курс не начат и итога нет, — на любом уроке курса; итог — по любому открытому занятию курса.

	Правила итога — `entry_check.разобрать`; нити, не выданные агенту (веб-чат), сервер
	дописывает `unchecked`. Двигает активность занятия, как `mark_goal`, и отдаёт его же
	следующий шаг. Отказы — до записи. Блокировки — прохождение, затем занятие.
	"""
	занятие = _своё_занятие(session)
	релиз, ключ = _открытое_занятие(занятие)
	нити, версия = index.нити_и_версия(релиз)
	состояние = _состояние_проверки(занятие, нити, entry_check.записан(занятие.student, занятие.course))
	if состояние == "recorded":
		raise _итог_уже_записан(session)
	if состояние == "none":
		raise Отказ(ПРОВЕРКА_НЕ_НУЖНА, "В этом курсе входной проверки нет", session=session)
	выдано = [н["key"] for н in entry_check.выданные(нити, bool(занятие.web_chat), нитей_в_вебе())]
	try:
		строки = entry_check.разобрать(нити, выдано, status, strands)
		summary = entry_check.текст(summary, "summary")
		поправка = entry_check.текст(learner_correction, "learner_correction")
	except ValueError as ошибка:
		поле = str(ошибка)
		# Нитей не хватает или лишние — агенту список выданных.
		подробности = {"strands": выдано} if поле == "strands" else {}
		raise Отказ(
			ПРОВЕРКА_НЕВЕРНА,
			"Итог проверки не сходится с выданными нитями курса",
			field=поле,
			session=session,
			**подробности,
		) from None
	if status == "done" and not summary:
		raise Отказ(
			ПРОВЕРКА_НЕВЕРНА, "Нужен summary — итог, как его услышал ученик", field="summary", session=session
		)
	if длинное := entry_check.длинное(summary, поправка, строки):
		поле, предел = длинное
		raise Отказ(
			ПРОВЕРКА_НЕВЕРНА,
			f"Итог проверки — компактная запись: {поле} не длиннее {предел} знаков",
			field=поле,
			limit=предел,
			session=session,
		)
	# Сообщение Frappe «must be unique» ложится в журнал до исключения; в ответ с отказом оно не идёт.
	сообщений = len(frappe.local.message_log)
	try:
		run = _прохождение_занятия(занятие, ключ)
		entry_check.записать(занятие, релиз, версия, status, summary, поправка, строки)
		шаг = _шаг_с_компетенциями(
			прохождения.следующий_шаг(run, _квиз_обязателен(занятие.student, занятие.course, релиз, ключ)),
			занятие.student,
			занятие.course,
			релиз,
			ключ,
		)
		занятие.отметить_активность()
	except frappe.QueryDeadlockError:
		# Why: как у `mark_goal` — прохождение читается с блокировкой, гонку MariaDB стенда
		# отдаёт взаимоблокировкой; транзакция испорчена.
		frappe.db.rollback()
		frappe.local.message_log = frappe.local.message_log[:сообщений]
		raise Отказ(ЗАНЯТО, "Урок сейчас меняет другой запрос — повторите", session=session) from None
	except (frappe.UniqueValidationError, frappe.DuplicateEntryError):
		# Why: второй итог по курсу, записанный одновременным вызовом, держит только уникальный
		# индекс (`install.обеспечить_индекс_проверок`).
		frappe.db.rollback()
		frappe.local.message_log = frappe.local.message_log[:сообщений]
		raise _итог_уже_записан(session) from None
	return {"status": status, "strands": строки, "next_step": шаг}


def _итог_уже_записан(session: str) -> Отказ:
	return Отказ(
		ПРОВЕРКА_ЗАПИСАНА, "Итог входной проверки уже записан; поправку ученика — remember", session=session
	)


def _урок_занятия(занятие) -> tuple[str, str]:
	"""Действующий релиз курса занятия и ключ урока занятия — или отказ `course_not_released`.

	Ключ — из прохождения занятия, у занятия без прохождения — урока занятия в
	действующем релизе.
	"""
	релиз = прохождения.действующий(занятие.course)
	if релиз:
		ключ = (
			frappe.db.get_value(прохождения.ПРОХОЖДЕНИЕ, занятие.run, "lesson_key")
			if занятие.run
			else index.ключ_урока(релиз, занятие.lesson)
		)
		if ключ:
			return релиз, ключ
	raise Отказ(
		КУРС_НЕ_В_РЕЛИЗЕ,
		"Урок не из действующего релиза курса",
		course=занятие.course,
		lesson=занятие.lesson,
	)


def _прохождение_занятия(занятие, ключ: str):
	"""Прохождение занятия — с блокировкой и сверкой; занятие без прохождения получает найденное или новое.

	Архивное прохождение занятия — отказ `run_archived` (`runs.по_имени`).
	"""
	if занятие.run:
		return прохождения.по_имени(занятие.run)
	run = прохождения.прохождение(занятие.student, занятие.course, ключ)
	занятие.db_set("run", run.name, update_modified=False)
	return run


def _квиз_обязателен(ученик: str, курс: str, релиз: str, ключ: str) -> bool:
	"""У урока релиза есть вопросы, политика требует квиз, и у урока нет карты компетенций:
	урок с картой закрывается по свидетельствам (learning-services#809). Карту читает последней —
	только у урока, где квиз иначе был бы обязателен."""
	return bool(
		index.есть_вопросы(релиз, ключ)
		and политика_квиза_для_курса(ученик, курс)["quiz_required"]
		and not index.компетенции_урока(релиз, ключ)
	)


def _требовать_закрытые_пункты(run) -> None:
	"""Отказ `goals_open` со списком, пока у урока есть открытые обязательные пункты."""
	if открытые := прохождения.открытые_обязательные(run):
		raise Отказ(
			ПУНКТЫ_ОТКРЫТЫ, "Сначала разберите обязательные пункты урока: mark_goal", goals=открытые
		)


@frappe.whitelist(methods=["POST"])
@частота("запись")
@контракт
def remember(kind: str, key: str, text: str, session: str | None = None, new_only: bool = False) -> dict:
	"""Записывает об ученике то, что пригодится на следующих занятиях.

	Ключ короткий и повторяемый: запись по существующему ключу замещает
	текст. `new_only` — только новая заметка: ключ уже есть — отказ
	`note_exists` с прежними текстом и видом. `Why:` замена записанного о
	человеке и новая запись — разные по риску действия, и клиенту нужно
	знать, когда спрашивать подтверждение (learning-services#614). Факт живёт у ученика целиком — роль и отрасль от предмета не
	зависят. Наблюдение и проект привязываются к курсу занятия: учебный
	сценарий одного курса не должен молча приходить в другой (#408).
	"""
	ученик = текущий_пользователь()
	вид = ВИДЫ_ЗАМЕТОК.get((kind or "").strip().lower())
	if not вид:
		raise Отказ(НЕИЗВЕСТНЫЙ_ВИД, _("The note kind must be fact, observation, or project"), kind=kind)

	# Пустая строка, а не None: ею Frappe хранит незаполненный Link, и фильтр
	# по None искал бы `course is null`, не находя ни одной записи.
	курс = ""
	занятие = None
	if вид in ЗАМЕТКИ_КУРСА:
		if not session:
			raise Отказ(
				ЧУЖОЕ_ЗАНЯТИЕ,
				_("Observations and projects are recorded within a session: pass session"),
			)
		занятие = _своё_занятие(session)
		курс = занятие.course

	# Ключ — каким его сохранит запись: с `<` хук экранирует скобку (#527).
	ключ = html_text.очищенный((key or "").strip().lower())
	if not ключ:
		# Свой код, а не «неизвестный вид»: вид к этому месту уже распознан,
		# и агент, ветвящийся по коду, стал бы подставлять другой вид вместо
		# того, чтобы дать ключ (lms-platform#209).
		raise Отказ(ПУСТОЙ_КЛЮЧ, _("A note key is required"), key=key)
	if len(ключ) > ДЛИНА_КЛЮЧА:
		raise Отказ(ДЛИННЫЙ_КЛЮЧ, _("The note key is too long"), limit=ДЛИНА_КЛЮЧА, length=len(ключ))
	if len(text or "") > ДЛИНА_ЗАМЕТКИ:
		raise Отказ(ДЛИННАЯ_ЗАМЕТКА, _("The note is too long"), limit=ДЛИНА_ЗАМЕТКИ, length=len(text))

	существующая = frappe.db.exists(
		"Agent Student Note", {"student": ученик, "course": курс, "note_key": ключ}
	)
	if существующая and new_only in (True, 1, "1", "true"):
		прежняя = frappe.db.get_value("Agent Student Note", существующая, ["text", "kind"], as_dict=True)
		raise Отказ(
			ЗАМЕТКА_ЕСТЬ,
			_("A note with this key already exists: replace it with a separate call without new_only"),
			key=ключ,
			text=прежняя.text,
			# Вид — потому что ключ один на курс: проект может упереться в
			# наблюдение с тем же ключом, и замена молча сменила бы вид.
			kind=next(
				(внешний for внешний, свой in ВИДЫ_ЗАМЕТОК.items() if свой == прежняя.kind), прежняя.kind
			),
		)
	# Ключи профиля в предел не входят ни сами, ни в счёте прочих. `Why:`
	# ученик с полным набором прочих фактов иначе не смог бы заполнить профиль
	# (learning-services#463). Набор фиксирован, так что предел остаётся
	# конечным: прочие плюс ключи профиля.
	профильный = вид == ЗАМЕТКА_ФАКТ and ключ in КЛЮЧИ_ПРОФИЛЯ
	if not существующая and not профильный:
		try:
			_заблокировать_ученика(ученик)
			сколько = _заметок_набора(ученик, курс, вид)
		except frappe.QueryDeadlockError:
			frappe.db.rollback()
			raise Отказ(ЗАНЯТО, _("Another request is writing notes right now — please try again"), key=ключ)
		предел = лимит_заметок()
		if сколько >= предел:
			raise Отказ(
				ПЕРЕПОЛНЕНО,
				_("The note limit has been reached: replace a note under an existing key"),
				limit=предел,
			)

	значения = {
		"text": text,
		"kind": вид,
		"source_session": занятие.name if занятие else None,
	}
	if существующая:
		запись = frappe.get_doc("Agent Student Note", существующая)
		запись.update(значения)
		запись.save(ignore_permissions=True)
	else:
		try:
			запись = frappe.get_doc(
				{
					"doctype": "Agent Student Note",
					"student": ученик,
					"course": курс,
					"note_key": ключ,
					**значения,
				}
			).insert(ignore_permissions=True)
		except frappe.QueryDeadlockError:
			frappe.db.rollback()
			raise Отказ(ЗАНЯТО, _("Another request is writing notes right now — please try again"), key=ключ)

	ответ = {"key": запись.note_key, "kind": kind}
	# Запоминают посреди занятия — там же напоминание, где урок по целям (#409).
	if занятие is not None and занятие.status not in ЗАВЕРШЁННЫЕ:
		if (прогресс := _цели_занятия(занятие)) is not None:
			ответ["objectives_progress"] = прогресс
	return ответ


def _заблокировать_ученика(ученик: str) -> None:
	"""Блокировка строки ученика до конца транзакции: записи одного ученика,
	которые считают перед вставкой, идут по одной."""
	frappe.db.get_value("User", ученик, "name", for_update=True)


def _заметок_набора(ученик: str, курс: str, вид: str) -> int:
	"""Сколько заметок в наборе — блокирующим чтением, после `_заблокировать_ученика`.

	`Why:` предел считается по последнему зафиксированному, а не по снимку
	начала транзакции — вызовы одного ученика друг за другом видят записи
	друг друга. Гонку, которую ловит снимочная изоляция MariaDB, `remember`
	отдаёт как `busy`.
	"""
	профильные = ""
	значения: list = [ученик, курс, вид]
	if вид == ЗАМЕТКА_ФАКТ:
		профильные = " and note_key not in %s"
		значения.append(tuple(КЛЮЧИ_ПРОФИЛЯ))
	[(сколько,)] = frappe.db.sql(
		"select count(*) from `tabAgent Student Note`"
		f" where student = %s and course = %s and kind = %s{профильные} for update",
		значения,
	)
	return сколько


@frappe.whitelist(methods=["POST"])
@частота("запись")
@контракт
def forget(key: str, course: str | None = None) -> dict:
	"""Удаляет заметку об ученике по ключу.

	Ученик вправе стереть о себе всё: заметки ведутся о нём и доступны ему.
	Удаление — без копии в корзине (Deleted Document) и вместе с историей правок
	(Version). `Why:` обычное удаление оставляло полный текст заметки в корзине,
	где его видит администратор, а политика конфиденциальности обещает удаление
	(learning-services#578). Историю `frappe.delete_doc` убирает задачей в
	очереди после коммита (`delete_dynamic_links`), без повтора: упади воркер —
	прежние тексты остались бы навсегда. Поэтому метод зовёт её сам, сразу, а
	задача из очереди потом ничего не находит.
	"""
	ключ = html_text.очищенный((key or "").strip().lower())
	условие = {"student": текущий_пользователь(), "note_key": ключ}
	имя = frappe.db.exists("Agent Student Note", {**условие, "course": course or ""})
	if not имя and course and frappe.db.exists("Agent Student Note", {**условие, "course": ""}):
		# Факт живёт без курса, а агент в уроке передаёт `course` и для него. Стирать факт
		# вместо заметки курса нельзя: повтор вызова после потерянного ответа стёр бы уже
		# другую заметку с тем же ключом. Отказ только сообщает о факте: стирать ли его,
		# решает агент по просьбе ученика.
		raise Отказ(
			ЗАМЕТКА_НЕ_НАЙДЕНА,
			_("There's no such note in this course: there is a fact with this key"),
			key=key,
			fact=True,
		)
	if not имя:
		raise Отказ(ЗАМЕТКА_НЕ_НАЙДЕНА, _("There's no such note"), key=key)
	frappe.delete_doc("Agent Student Note", имя, ignore_permissions=True, delete_permanently=True)
	delete_dynamic_links("Agent Student Note", имя)
	return {"key": key}


@frappe.whitelist()
@контракт
def my_spaces() -> dict:
	"""Пространства ученика — личное и организаций — и какое выбрано.

	`Why:` прогресс у человека один, а документы и курсы — у пространства;
	переключатель интерфейса и агент должны знать, между чем выбирать
	(learning-services#346).
	"""
	ученик = текущий_пользователь()
	свои = пространства.пространства(ученик)
	return {
		"current": пространства.наружу(пространства.текущее(ученик, свои)),
		"spaces": [
			{
				"id": пространства.ЛИЧНОЕ,
				"title": None,
				"role": None,
				"suspended": False,
				"documents_visible_to": "only_me",
			},
			*свои,
		],
	}


@frappe.whitelist(methods=["POST"])
@частота("запись")
@контракт
def set_space(space: str) -> dict:
	"""Выбирает пространство: организацию, в которой ученик состоит, или `personal`."""
	ученик = текущий_пользователь()
	return {"current": пространства.наружу(пространства.выбрать(ученик, space))}


@frappe.whitelist()
@контракт
def whoami() -> dict:
	"""Под какой учётной записью вошёл ученик и в каких он организациях.

	`Why:` пустой список курсов сам по себе ничего не объясняет — вошли не
	тем аккаунтом или тем, но без зачислений, выглядит одинаково. Наружу идут
	только собственные данные ученика: своё имя он и так знает. Ролей Frappe
	здесь нет — это устройство платформы, а не сведения о человеке.
	"""
	ученик = текущий_пользователь()
	организации = []
	for членство in frappe.get_all(
		"Organization Membership",
		filters={"user": ученик, "status": ЧЛЕНСТВО_ДЕЙСТВУЕТ},
		fields=["organization", "role"],
		ignore_permissions=True,
	):
		организации.append(
			{
				"id": членство.organization,
				"title": frappe.db.get_value(
					"Learning Organization", членство.organization, "organization_name"
				),
				"role": членство.role,
				# Приостановленная организация закрывает доступ к своим курсам,
				# и без этого признака пустой каталог необъясним.
				"suspended": организация_приостановлена(членство.organization),
			}
		)
	return {
		"login": ученик,
		"full_name": frappe.db.get_value("User", ученик, "full_name"),
		"organizations": организации,
		# Выбранное пространство: без `space` методы работают в нём.
		"space": пространства.наружу(пространства.текущее(ученик)),
	}


@frappe.whitelist()
@контракт
def my_notes(course: str | None = None) -> dict:
	"""Что агент запомнил об ученике. Ученик вправе это видеть."""
	return _заметки(текущий_пользователь(), course)


@frappe.whitelist()
@контракт
def my_profile(user: str | None = None, summary: int | str | None = None) -> dict:
	"""Профиль ученика: факты агента по блокам и заполненность.

	Чужой профиль — только ролям, которые видят заметки (`ВСЕВИДЯЩИЕ_РОЛИ`).
	`Why:` руководитель организации и автор курса заметок не видят (дизайн
	памяти, «Границы приватности»), и профиль эту границу не сдвигает.
	"""
	кто = текущий_пользователь()
	чей = user or кто
	if чей != кто:
		if not видит_всё(кто):
			# Несуществующий логин отклоняется так же: иначе отказ
			# подтверждал бы, есть ли такой человек на платформе.
			raise Отказ(ЧУЖОЙ_ПРОФИЛЬ, _("You can't view someone else's profile"), user=user)
		if not frappe.db.exists("User", чей):
			raise Отказ(ПОЛЬЗОВАТЕЛЬ_НЕ_НАЙДЕН, _("There's no such user"), user=user)

	# Интервью ведётся только о себе: команда платформы смотрит чужой
	# профиль, но не заполняет его за ученика.
	сервис = адрес_сервиса()
	интервью = f"{сервис}{ПУТЬ_ЧАТА}?mode=profile" if сервис and чей == кто else None
	if _флаг(summary):
		return {**заполненность(чей), "interview_url": интервью}

	человек = frappe.db.get_value("User", чей, ["full_name", "user_image"], as_dict=True)
	return {
		"user": чей,
		"full_name": человек.full_name,
		"user_image": человек.user_image or None,
		**профиль(чей),
		"interview_url": интервью,
	}


@frappe.whitelist()
@контракт
def my_reports(course: str | None = None) -> dict:
	"""Репорты с занятий ученика: что с ними стало и что ответили.

	`Why:` без ответа ученик не видит смысла писать репорты, а курс правят
	именно по ним (learning-services#286). Прав на сам DocType у ученика нет:
	репорт читается только этим методом и только по своим занятиям.
	"""
	return {"reports": _репорты_ученика(текущий_пользователь(), course=course)}


@frappe.whitelist()
@контракт
def artifact(course: str, artifact: str | None = None, space: str | None = None) -> dict:
	"""Документы курса или один из них целиком.

	Без ключа — перечисление: что за документы и насколько собраны. С ключом
	— блоки со схемой и данными ученика. Один вызов и на обзор, и на чтение:
	два инструмента для одного вопроса агент выбирает наугад.

	`new_since_visit` — что агент записал после просмотра на сайте — только
	сайту. `Why:` агенту по токену это шум: он сам и писал. Агенту —
	обратное, `changed_by_learner`: что ученик поправил сам с прошлого раза,
	когда документ читал этот агент (learning-services#967).
	"""
	ученик = текущий_пользователь()
	_требовать_доступ_к_курсу(ученик, course)
	пространство = пространства.пространство_курса(ученик, course, space)
	новое = not запрос_агента()
	if artifact is None:
		return {
			"course": course,
			"space": пространства.наружу(пространство),
			"artifacts": _перечень_артефактов(ученик, course, пространство, новое=новое),
		}
	return {
		"space": пространства.наружу(пространство),
		**_артефакт_целиком(ученик, course, пространство, artifact, новое=новое, агент=агент_запроса()),
	}


@frappe.whitelist(methods=["POST"])
@частота("запись")
@контракт
def update_artifact(
	course: str,
	artifact: str,
	key: str,
	rows=None,
	delete_rows=None,
	fields=None,
	clear: bool = False,
	space: str | None = None,
	fill_only: bool = False,
) -> dict:
	"""Строки или поля блока документа — или очистка блока.

	`rows` и `delete_rows` — у блока `many`: строки без `id` заводятся, со
	`id` — правятся названные клетки, прочие остаются; ID строк на удаление.
	`fields` — у блока `one`: значения полей. Это правка, а не замещение:
	ученик уточняет сказанное по клеткам. `clear` стирает блок целиком: у
	`many` — все строки, у `one` — все поля. Сервер проверяет форму и
	обязательность; отвечает ли текст разделу, смотрит агент: документ на
	зачёт не влияет, и подыгрывать здесь нечему. `fill_only` — только
	дописать: правка заполненного, удаление и очистка — отказ
	`artifact_overwrite` (`touched`).
	"""
	ученик = текущий_пользователь()
	_требовать_доступ_к_курсу(ученик, course)
	пространство = пространства.пространство_курса(ученик, course, space)
	ответ = записать_блок(
		ученик,
		course,
		пространство,
		artifact,
		key,
		rows=rows,
		delete_rows=delete_rows,
		fields=fields,
		clear=clear,
		fill_only=fill_only,
		агент=запрос_агента(),
	)
	# Документ собирают посреди занятия — лучший момент напомнить, где урок
	# по целям (learning-services#409). Вне занятия ключа нет.
	прогресс = _цели_открытого_занятия(ученик, course)
	if прогресс is not None:
		ответ["objectives_progress"] = прогресс
	return ответ


@frappe.whitelist(methods=["POST"])
@частота("запись")
@контракт
def artifact_seen(course: str, artifact: str, space: str | None = None, modified: str | None = None) -> dict:
	"""Ученик посмотрел на сайте, что агент записал в документ: «Отметить
	просмотренными» (learning-services#953). Дальше `new_since_visit` у
	`artifact` — только то, что агент запишет после этого.

	`modified` — `modified` документа, который показала страница: записанное
	агентом после него остаётся новым.

	Только сессией сайта самого ученика: с заголовком `Authorization` или под
	«Войти как» — отказ, как у согласия (`api.consent`). `Why:` просмотр —
	действие ученика на странице; агент или вошедший за ученика, отметив его,
	спрятали бы от ученика то, что дописал агент.
	"""
	ученик = текущий_пользователь()
	if (frappe.request and frappe.get_request_header("Authorization")) or от_имени():
		raise Отказ(
			ПРОСМОТР_НА_САЙТЕ, _("Only the learner can mark a document as seen, on the document page")
		)
	_требовать_доступ_к_курсу(ученик, course)
	пространство = пространства.пространство_курса(ученик, course, space)
	ключ, просмотрено = отметить_просмотренным(
		ученик, course, пространство, artifact, показан=_время_сайта(modified, "modified")
	)
	return {
		"course": course,
		"artifact": ключ,
		"space": пространства.наружу(пространство),
		"seen_at": _с_поясом(просмотрено) if просмотрено else None,
	}


def _время_сайта(значение: str | None, имя: str) -> datetime | None:
	"""ISO 8601 из ответа (со смещением или без) — наивным временем пояса сайта,
	как Frappe хранит время; пусто — `None`, не время — отказ."""
	if not значение:
		return None
	try:
		момент = datetime.fromisoformat(str(значение))
	except ValueError:
		raise Отказ(НЕВЕРНОЕ_ЗНАЧЕНИЕ, _("{0} must be a date and time").format(имя), param=имя) from None
	if момент.tzinfo:
		момент = момент.astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)
	return момент


# --- домашние задания (learning-services#439) ---


@frappe.whitelist(methods=["POST"])
@контракт
def homework(lesson: str, space: str | None = None) -> dict:
	"""Задание урока и сдача ученика в пространстве — для страницы урока и окна файлов.

	У урока без задания — `homework: null`, а не отказ: страница урока зовёт
	метод всегда.
	"""
	ученик = текущий_пользователь()
	курс = _курс_урока(lesson)
	_требовать_доступ_к_курсу(ученик, курс)
	пространство = пространства.пространство_курса(ученик, курс, space)
	задание = домашка.задание_урока(lesson)
	имя = домашка.найти_сдачу(задание.name, ученик, пространство) if задание else None
	# Why: снятое из релиза задание (`retired`) — только ученику с выданной
	# сдачей, как на старте урока (`homework.для_старта`): новым его не выдают.
	if задание and задание.retired and not имя:
		задание = None
	документ = frappe.get_doc(домашка.СДАЧА, имя) if имя else None
	return {
		"space": пространства.наружу(пространство),
		"lesson_url": домашка.адрес_урока(lesson, курс),
		"homework": (
			домашка.описание_задания(
				задание,
				ученик,
				пространство,
				обязательна=bool(документ.required) if документ else None,
				курс=курс,
			)
			if задание
			else None
		),
		"submission": (
			домашка.описание_сдачи(документ, с_версиями=True, читатель=ученик) if документ else None
		),
	}


@frappe.whitelist(methods=["POST"])
@контракт
def my_homework(course: str | None = None, lesson: str | None = None, space: str | None = None) -> dict:
	"""Домашки ученика в пространстве. С `lesson` — одна, с заданием, ответом и журналом."""
	ученик = текущий_пользователь()
	курс_фильтра = _курс_урока(lesson) if lesson else course
	if курс_фильтра:
		_требовать_доступ_к_курсу(ученик, курс_фильтра)
		пространство = пространства.пространство_курса(ученик, курс_фильтра, space)
	else:
		пространство = _названное_или_текущее(ученик, space)
	фильтры = {"member": ученик, "organization": пространство or ("is", "not set")}
	if lesson:
		фильтры["lesson"] = lesson
	elif course:
		уроки_фильтра = frappe.get_all("Course Lesson", filters={"course": course}, pluck="name")
		if not уроки_фильтра:
			return {"space": пространства.наружу(пространство), "items": []}
		фильтры["lesson"] = ("in", уроки_фильтра)
	# Why: перечень — одна выборка на вид данных, а не на сдачу (lms-platform#196):
	# сдачи, уроки с курсом, задания, комментарии и адреса — по одному запросу,
	# порядок уроков — раз на курс. Сдача целиком читается только для `lesson`.
	сдачи = frappe.get_all(
		домашка.СДАЧА,
		filters=фильтры,
		fields=["name", "homework", "lesson", "status", "required", "due_at", "version"],
		order_by="modified desc",
	)
	уроки = домашка.уроки_с_курсом({с.lesson for с in сдачи})
	# Курс урока — через главу; у урока без главы — курс фильтра, если он есть.
	курсы = {имя: урок.course or курс_фильтра for имя, урок in уроки.items()}
	if курс_фильтра:
		доступные = {курс_фильтра}
	else:
		# Why: без записи на курс задания не видно нигде — и в общем списке
		# тоже, хотя сдача по курсу осталась.
		доступные = {к["course"] for к in курсы_ученика(ученик)} if сдачи else set()
	сдачи = [с for с in сдачи if курсы.get(с.lesson) in доступные]
	if not сдачи:
		return {"space": пространства.наружу(пространство), "items": []}
	задания = {
		з.name: з
		for з in frappe.get_all(
			домашка.ЗАДАНИЕ,
			filters={"name": ("in", list({с.homework for с in сдачи}))},
			fields=домашка.ПОЛЯ_ЗАДАНИЯ,
		)
	}
	комментарии = домашка.последние_комментарии([с.name for с in сдачи])
	адреса = {курс: домашка.адреса_уроков(курс) for курс in {курсы[с.lesson] for с in сдачи}}
	строки = []
	for сдача in сдачи:
		курс = курсы[сдача.lesson]
		# Why: сдача без задания — след сбоя, а не данные ученика: перечень её
		# пропускает, а не падает на каждом вызове.
		if not (задание := задания.get(сдача.homework)):
			continue
		строка = {
			"course": курс,
			"course_title": frappe.get_cached_value("LMS Course", курс, "title"),
			"lesson": сдача.lesson,
			"lesson_title": уроки[сдача.lesson].title,
			"lesson_url": адреса[курс].get(сдача.lesson),
			"title": задание.title,
			**домашка.описание_сдачи(сдача, полное=False, читатель=ученик),
			"last_comment": комментарии.get(сдача.name),
		}
		if lesson:
			строка["homework"] = домашка.описание_задания(
				задание, ученик, пространство, обязательна=bool(сдача.required), курс=курс
			)
			строка["submission"] = домашка.описание_сдачи(
				frappe.get_doc(домашка.СДАЧА, сдача.name), читатель=ученик
			)
		строки.append(строка)
	return {"space": пространства.наружу(пространство), "items": строки}


@frappe.whitelist(methods=["POST"])
@частота("домашка")
@контракт
def submit_homework(
	lesson: str,
	answer: str | None = None,
	space: str | None = None,
	remove_files=None,
	files=None,
) -> dict:
	"""Сохраняет ответ на домашку: одна версия на вызов.

	`answer` не передан — текст остаётся прежним: окно файлов агента текст не
	трогает. Новые файлы — полями `file` формы (страница урока) или списком
	`files` из `{name, data}` в base64 (окно загрузки MCP); `remove_files` —
	`id` файлов, которые убрать из ответа. Убранные файлы не удаляются: на них
	ссылаются прежние версии.
	"""
	ученик = текущий_пользователь()
	курс = _курс_урока(lesson)
	_требовать_доступ_к_курсу(ученик, курс)
	пространство = пространства.пространство_курса(ученик, курс, space)
	новые = [(ф.get("name") or "file", из_base64(ф.get("data"))) for ф in _список_домашки(files, dict)]
	if frappe.request and frappe.request.files:
		новые += [(ф.filename or "file", ф.stream.read()) for ф in frappe.request.files.getlist("file")]
	try:
		документ = домашка.сохранить(
			ученик, lesson, пространство, answer=answer, новые=новые, убрать=_список_домашки(remove_files, str)
		)
	except frappe.QueryDeadlockError:
		# Why: гонку с параллельным сохранением той же сдачи MariaDB стенда
		# отдаёт взаимоблокировкой (снимочная изоляция), и транзакция уже
		# испорчена — откат и отказ «повторите», а не 500. Откат убирает и
		# байты файлов этого вызова (`File.on_rollback`).
		frappe.db.rollback()
		raise Отказ(домашка.ЗАНЯТО, _("Another request is saving this submission right now — please try again"), lesson=lesson)
	return {
		"space": пространства.наружу(пространство),
		"submission": домашка.описание_сдачи(документ, с_версиями=True, читатель=ученик),
	}


def _список_домашки(значение, тип: type) -> list:
	"""`files` или `remove_files` списком нужного вида — или отказ контракта.

	`Why:` список приезжает и строкой JSON (форма), и от агента бывает чем
	угодно: не-JSON и элемент не того вида роняли вызов 500 мимо контракта.
	`data` не строкой — пустой файл: дальше откажет `file_missing`; `name` не
	строкой — тоже отказ контракта: из него строится имя файла.
	"""
	if isinstance(значение, str):
		if not значение.strip():
			return []
		try:
			значение = json.loads(значение)
		except ValueError:
			значение = None
	elif значение is None:
		return []
	if (
		not isinstance(значение, list | tuple)
		or not all(isinstance(э, тип) for э in значение)
		or (тип is dict and not all(isinstance(э.get("name"), str | None) for э in значение))
	):
		raise Отказ(
			домашка.НЕВЕРНЫЕ_ФАЙЛЫ,
			_("files must be a list of objects { name, data }, and remove_files a list of file ids"),
		)
	if тип is dict:
		return [{**э, "data": э.get("data") if isinstance(э.get("data"), str) else None} for э in значение]
	return list(значение)


def _флаг(значение) -> bool:
	return значение not in (False, None, 0, "0", "", "false", "False")


def _сигналы_старта(
	ученик: str, курс: str, lesson: str, занятие, сведения: dict, run, блоки: list[dict]
) -> list[dict]:
	"""Сигналы старта урока: брошенные попытки, пустой документ, темп к сроку.

	`блоки` — блоки документа урока с содержимым, уже прочитанные для ответа.
	"""
	return сигналы.отобрать(
		занятие,
		сигналы.брошены_подряд(сигналы.занятия_урока(ученик, lesson, занятие.name))
		+ сигналы.документ_пуст([ц.status for ц in run.objectives if not ц.removed], блоки)
		+ сигналы.темп_к_сроку(
			сведения.get("deadline"),
			bool(сведения.get("overdue")),
			сигналы.осталось_уроков(ученик, курс) if сведения.get("deadline") else 0,
			getdate(nowdate()),
		),
	)


def _сигналы_отметки(занятие, отметка: dict, статусы_целей: list[str]) -> list[dict]:
	"""Сигнал после отметки пункта — `blocks_empty`, когда отметка разобрала цель.

	`статусы_целей` — статусы целей урока после отметки (`runs.отметить_с_целями`).

	`Why:` блоки документа читаются, только когда цель пункта стала `covered`
	и сигнал в этом занятии ещё не показан: иначе половина целей не могла
	впервые набраться этой отметкой, и обычная отметка не платит за чтение
	документа.
	"""
	if отметка["objective"]["status"] != "covered" or сигналы.показан(занятие, сигналы.ДОКУМЕНТ_ПУСТ):
		return []
	блоки = _блоки_урока(занятие.student, занятие.course, занятие.lesson, занятие.organization or None)
	return сигналы.отобрать(занятие, сигналы.документ_пуст(статусы_целей, блоки))


@frappe.whitelist(methods=["POST"])
@частота("запись")
@контракт
def report_issue(
	session: str,
	kind: str,
	text: str,
	question: str | None = None,
	objective: str | None = None,
) -> dict:
	"""Репорт агента о том, что мешает курсу работать.

	Курс, урок и действующий релиз берёт сервер из занятия: привязка от агента
	указала бы на чужой урок. `question` — ключ вопроса урока в действующем
	релизе. Курс без действующего релиза — отказ `course_not_released`.

	Номер репорта — для ученика: по нему тот найдёт свой репорт в
	`my_reports` и узнает, чем кончилось дело.
	"""
	занятие = _своё_занятие(session)
	релиз = прохождения.действующий(занятие.course)
	if not релиз:
		raise Отказ(КУРС_НЕ_В_РЕЛИЗЕ, "У курса нет действующего релиза", course=занятие.course)
	имя_вида = (kind or "").strip().lower()
	вид = ВИДЫ_РЕПОРТОВ.get(имя_вида)
	if not вид:
		raise Отказ(
			НЕИЗВЕСТНЫЙ_ВИД_РЕПОРТА,
			"Вид репорта: " + ", ".join(ВИДЫ_РЕПОРТОВ),
			kind=kind,
		)

	описание = (text or "").strip()
	if not описание:
		raise Отказ(ПУСТОЙ_РЕПОРТ, "Опишите, что не так", kind=kind)

	# Урок, снятый из действующего релиза, вопросов не имеет: репорт о нём
	# доходит, но без вопроса.
	ключ = index.ключ_урока(релиз, занятие.lesson)
	if question and not (ключ and index.есть_вопрос(релиз, ключ, question)):
		raise Отказ(quiz.ЧУЖОЙ_ВОПРОС, "Вопрос не из квиза этого урока", question=question)

	# `ignore_permissions` здесь — то же, что у прочих записей ученика:
	# владение уже проверено `_своё_занятие`, а прав на создание у
	# `LMS Student` нет намеренно, чтобы прямой REST не заводил репорты мимо
	# метода.
	репорт = frappe.get_doc(
		{
			"doctype": "Agent Course Report",
			"session": занятие.name,
			"course": занятие.course,
			"lesson": занятие.lesson,
			"release": релиз,
			"question_key": question or None,
			"kind": вид,
			"objective": (objective or "").strip()[:ДЛИНА_ЦЕЛИ],
			"text": описание[:ДЛИНА_ОПИСАНИЯ],
		}
	).insert(ignore_permissions=True)

	return {"report": репорт.name, "kind": имя_вида}


@frappe.whitelist()
@контракт
def my_competencies(course: str | None = None) -> dict:
	"""Карта компетенций ученика. С `course` — по курсу (learning-services#810, дизайн §11): по
	каждой компетенции — нет информации, уровень 1–4 или заблокировано, и основание своими
	словами; курс без карты — пустой список. Без `course` — сквозная карта по компетенциям
	каталога во всех курсах ученика (`competencies.cross.сквозная_карта`, learning-services#827)."""
	ученик = текущий_пользователь()
	if not course:
		return сквозные_компетенции.сквозная_карта(ученик)
	_требовать_доступ_к_курсу(ученик, course)
	релиз = прохождения.действующий(course)
	if not релиз:
		raise Отказ(КУРС_НЕ_В_РЕЛИЗЕ, "У курса нет действующего релиза", course=course)
	return {"course": course, "competencies": представления_карты.для_ученика(ученик, course, релиз)}


@frappe.whitelist(methods=["POST"])
@частота("запись")
@контракт
def record_evidence(
	session: str,
	competency: str,
	outcome: str,
	request_key: str,
	level: int | str | None = None,
	task: str | None = "",
	student_action: str | None = "",
	assessment: str | None = "",
	uncertainties: str | None = "",
	task_form: str | None = "",
	hints: bool | str | None = None,
	corrected: bool | str | None = None,
	indirect: bool | str | None = None,
	transfer_difference: str | None = "",
	transfer_adaptation: str | None = "",
) -> dict:
	"""Свидетельство об освоении компетенции по занятию (learning-services#808).

	Правила записи — `competencies.evidence`; компетенция — любая из карты курса: косвенное
	свидетельство бывает и по компетенции другого урока. Двигает активность занятия, как
	`mark_goal`. Отказы — до записи.
	"""
	занятие = _своё_занятие(session)
	if прежний := свидетельства.повтор(занятие.student, request_key):
		return прежний
	релиз, ключ = _открытое_занятие(занятие)
	тексты = {
		"task": task,
		"student_action": student_action,
		"assessment": assessment,
		"uncertainties": uncertainties,
		"transfer_difference": transfer_difference,
		"transfer_adaptation": transfer_adaptation,
	}
	отметки = {"hints": hints, "corrected": corrected, "indirect": indirect}
	ответ = _без_гонки(
		session,
		lambda: свидетельства.записать(
			занятие, релиз, ключ, competency, outcome, level, тексты, task_form, отметки, request_key
		),
	)
	занятие.отметить_активность()
	return ответ


@frappe.whitelist(methods=["POST"])
@частота("запись")
@контракт
def revise_level(session: str, competency: str, level: int | str, reason: str, request_key: str) -> dict:
	"""Пересмотр уровня компетенции вниз по занятию (learning-services#808): новый уровень 0–3
	ниже текущего и причина; подтверждения выше нового уровня выходят из расчёта."""
	занятие = _своё_занятие(session)
	if прежний := свидетельства.повтор(занятие.student, request_key):
		return прежний
	релиз, ключ = _открытое_занятие(занятие)
	ответ = _без_гонки(
		session,
		lambda: свидетельства.пересмотреть(занятие, релиз, ключ, competency, level, reason, request_key),
	)
	занятие.отметить_активность()
	return ответ


def _без_гонки(session: str, запись):
	"""Запись журнала карты компетенций; гонка двух вызовов с одним ключом — отказ `busy`.

	`Why:` дубль держит уникальный индекс, а повтор перечитывает запись с
	блокировкой; MariaDB стенда отвечает на такую гонку взаимоблокировкой и
	портит транзакцию — откат и «повторите», как у `mark_goal`: повтор найдёт
	запись по ключу.
	"""
	try:
		return запись()
	except (frappe.QueryDeadlockError, frappe.UniqueValidationError, frappe.DuplicateEntryError):
		frappe.db.rollback()
		raise Отказ(ЗАНЯТО, "Свидетельство сейчас пишет другой запрос — повторите", session=session) from None


def _открытое_занятие(занятие) -> tuple[str, str]:
	"""Действующий релиз и ключ урока своего незакрытого занятия с доступом к курсу — или отказ.

	`Why:` занятие, брошенное по бездействию или закрытое, записей не принимает —
	агент со старым номером занятия уходит в новый `start_lesson`, а не пишет в
	закрытое. Один путь для отметки пункта и записей карты компетенций.
	"""
	релиз, ключ = _урок_занятия(занятие)
	_требовать_доступ_к_курсу(занятие.student, занятие.course)
	if занятие.status in ЗАВЕРШЁННЫЕ:
		raise Отказ(
			ЗАНЯТИЕ_ЗАКРЫТО,
			"Это занятие уже закрыто — начните урок заново: start_lesson",
			session=занятие.name,
			status=занятие.status,
		)
	return релиз, ключ


@frappe.whitelist(methods=["POST"])
@частота("запись")
@контракт
def complete_lesson(session: str) -> dict:
	"""Закрывает урок курса из релиза, где квиз не обязателен: вопросов нет, политика его не
	требует или у урока цели по компетенциям.

	Закрывает, когда обязательные пункты урока закрыты (`goals_open` — какие
	нет), а у урока с картой — и каждая компетенция проверена (`competencies_open`,
	learning-services#809). Урок с обязательным квизом — отказ `quiz_required`: зачёт
	по квизу ставит только сервер, и обойти его этим вызовом нельзя. Последний незакрытый
	урок курса при непустой очереди агента — один отказ `course_queue_open` (learning-services#810).

	Блокировки — прохождение, затем занятие.
	"""
	занятие = _своё_занятие(session)
	релиз, ключ = _урок_занятия(занятие)
	_требовать_доступ_к_курсу(занятие.student, занятие.course)
	# Закрытое занятие не закрывает урок. `Why:` иначе урок числился бы
	# пройденным при брошенном занятии — прогресс и журнал разъезжались бы, и
	# отчёт руководителя показывал бы пройденный урок (lms-platform#195).
	if занятие.status in ЗАВЕРШЁННЫЕ:
		raise Отказ(
			ЗАНЯТИЕ_ЗАКРЫТО,
			"Это занятие уже закрыто — начните урок заново: start_lesson",
			session=session,
			status=занятие.status,
		)
	_требовать_проверку(занятие, релиз)
	try:
		run = _прохождение_занятия(занятие, ключ)
		if run.release != релиз:
			raise прохождения.урок_не_в_релизе(run.course, run.lesson_key, релиз)
		_требовать_закрытые_пункты(run)
		засчёты = _требовать_проверенные_компетенции(занятие, релиз, ключ)
		if _квиз_обязателен(занятие.student, занятие.course, релиз, ключ):
			raise Отказ(НУЖЕН_КВИЗ, "Этот урок закрывается только сдачей квиза", session=session)
		последний = _предложить_очередь(занятие, релиз, ключ)
		quiz.отметить_урок_пройденным(занятие)
		занятие.status = ЗАНЯТИЕ_ЗАВЕРШЕНО
		занятие.save(ignore_permissions=True)
		занятие.записать_событие(СОБЫТИЕ_ВЕРДИКТ, "урок закрыт без квиза")
		_записать_засчёты(занятие, засчёты)
	except frappe.QueryDeadlockError:
		# Why: закрытие пишет прохождение урока с блокировкой, а его же сверяет
		# фоновая задача после публикации релиза и параллельные вызовы агента.
		# Гонку MariaDB стенда отдаёт взаимоблокировкой (снимочная изоляция), и
		# транзакция уже испорчена — откат и отказ «повторите», а не 500.
		frappe.db.rollback()
		raise Отказ(ЗАНЯТО, "Урок сейчас меняет другой запрос — повторите", session=session)

	return {
		"lesson": занятие.lesson,
		"session_status": занятие.status,
		**_после_закрытия(
			занятие.student,
			занятие.course,
			занятие.lesson,
			занятие.organization,
			_подсказки_курса(занятие.student, занятие.course, релиз, последний),
		),
	}


def _шаг_с_компетенциями(
	шаг: dict | None, ученик: str, курс: str, релиз: str, ключ: str, цели: list[dict] | None = None
) -> dict | None:
	"""Шаг «закрыть урок» у урока с непроверенными компетенциями — шаг `competencies` со списком.

	`Why:` агент, идущий по `next_step`, иначе звал бы `complete_lesson` и почти всегда получал
	`competencies_open`, а пометка «записано при отказе в закрытии» стояла бы на всех честных
	свидетельствах. Цели урока читаются, только когда шаг — закрытие (`цели` — уже прочитанные).
	"""
	if not шаг or шаг.get("kind") != "complete":
		return шаг
	цели = index.компетенции_урока(релиз, ключ) if цели is None else цели
	if not (непроверенные := закрытие_по_компетенциям.непроверенные(ученик, курс, ключ, цели)):
		return шаг
	return {"kind": "competencies", "competencies": _с_названиями(релиз, непроверенные)}


def _с_названиями(релиз: str, цели: list[dict]) -> list[dict]:
	названия = {к["key"]: к["title"] for к in index.карта_компетенций(релиз)}
	return [{**ц, "title": названия.get(ц["competency"])} for ц in цели]


def _требовать_проверенные_компетенции(занятие, релиз: str, ключ: str) -> list[dict]:
	"""Отказ `competencies_open`, пока не каждая компетенция урока проверена (`competencies.closing`);
	проверены — цели, закрытые засчётом из другого курса (`closing.засчёты_по_записям`).

	Отказ пишет в журнал занятия событие «закрытие отказано»: свидетельства, дописанные после
	него в этом занятии, получают пометку для аудита (дизайн §7). Событие — до отказа: ответ
	с отказом коммитит записанное.
	"""
	цели = index.компетенции_урока(релиз, ключ)
	непроверенные, засчёты = закрытие_по_компетенциям.проверка(занятие.student, занятие.course, ключ, цели)
	if not непроверенные:
		return засчёты
	занятие.записать_событие(СОБЫТИЕ_ЗАКРЫТИЕ_ОТКАЗАНО, "не все компетенции урока проверены")
	raise Отказ(
		КОМПЕТЕНЦИИ_НЕ_ПРОВЕРЕНЫ,
		"Не каждая компетенция урока проверена: запишите свидетельство или отказ ученика — record_evidence",
		competencies=_с_названиями(релиз, непроверенные),
	)


def _записать_засчёты(занятие, засчёты: list[dict]) -> None:
	"""Засчёт из другого курса — событие журнала закрытого занятия на каждую цель: какое
	свидетельство закрыло какую цель (learning-services#826). Свидетельство, компетенция и цель —
	полями события (`credited_by`, `competency`, `target`).

	`note` — без курса-источника и уровня: журнал занятий своего пространства читает
	руководитель организации, а засчитанное из другого курса ему видно только как «засчитано
	ранее». Активность занятия не отмечается: её только что отметило событие вердикта.
	"""
	for з in засчёты:
		frappe.get_doc(
			{
				"doctype": "Agent Session Event",
				"session": занятие.name,
				"kind": СОБЫТИЕ_ЦЕЛЬ_ЗАСЧИТАНА,
				"note": f"{з['competency']} не ниже {з['target']}: засчитано ранее",
				"credited_by": з["evidence"],
				"competency": з["competency"],
				"target": з["target"],
			}
		).insert(ignore_permissions=True)


def _предложить_очередь(занятие, релиз: str, ключ: str) -> dict | None:
	"""Перед закрытием последнего незакрытого урока курса — один мягкий отказ `course_queue_open`
	с очередью агента, если она не пуста (дизайн §8, learning-services#810), и подсказкой курса
	(`course_hints`, learning-services#827). Возвращает карту ученика (`queue.карта_ученика`, с
	похожими), если урок — последний незакрытый в курсе с картой, иначе `None`: по ней закрытие
	урока складывает подсказку курса без второго чтения журнала.

	`Why:` у последних уроков следующего повода посмотреть пропущенное нет. Отказ один на
	ученика и курс: факт предложения — событие журнала его занятия, повторный вызов закрывает
	урок. Ученик может отказаться — это исход «пропущено», курс завершается. Сначала дешёвое:
	курс без карты — одна выборка; урок уже пройден или не последний — выход без журнала.
	Зовут закрытие урока и старт квиза — урок курса с картой, но без целей, бывает закрыт
	квизом последним.
	"""
	if not index.карта_компетенций(релиз):
		return None
	статусы = прохождения.статусы_уроков(занятие.student, занятие.course)
	if статусы.get(ключ) == очередь_компетенций.ПРОЙДЕН:
		return None
	if any(статусы.get(урок) != очередь_компетенций.ПРОЙДЕН for урок in index.ключи_уроков(релиз) if урок != ключ):
		return None
	карта = очередь_компетенций.карта_ученика(занятие.student, занятие.course, релиз, ключ, с_похожими=True)
	if not карта or not карта["queue"]:
		return карта
	занятия = frappe.get_all(
		"Agent Learning Session", filters={"student": занятие.student, "course": занятие.course}, pluck="name"
	)
	if frappe.db.exists("Agent Session Event", {"session": ("in", занятия), "kind": СОБЫТИЕ_ОЧЕРЕДЬ_ПРЕДЛОЖЕНА}):
		return карта
	занятие.записать_событие(СОБЫТИЕ_ОЧЕРЕДЬ_ПРЕДЛОЖЕНА, "перед закрытием последнего урока курса")
	raise Отказ(
		ОЧЕРЕДЬ_НЕ_ПУСТА,
		"Это последний урок курса: один раз предложите ученику посмотреть оставшееся — "
		"отказ ученика записывается как skipped, повторный вызов продолжит урок",
		competencies=карта["queue"],
		course_hints=_подсказки_курса(занятие.student, занятие.course, релиз, карта),
	)


def _подсказки_курса(ученик: str, курс: str, релиз: str, карта: dict | None) -> list[dict]:
	"""Подсказка курса в конце курса с картой компетенций (`competencies.cross.подсказки`): поводы —
	по компетенциям карты курса и похожим на них, курсы — кроме этого. Карты нет (урок не
	последний, курс без карты) — `[]` без запросов."""
	if not карта:
		return []
	компетенции = index.карта_компетенций(релиз)
	return сквозные_компетенции.подсказки(
		ученик,
		карта["records"],
		{к["key"]: list(к.get("similar") or []) for к in компетенции},
		{к["key"]: к["title"] for к in компетенции},
		область={к["key"] for к in компетенции},
		кроме=курс,
	)


def _подсказки_после_квиза(attempt: str, ученик: str, курс: str, релиз: str, ключ: str) -> list[dict]:
	"""Подсказка курса, если сданная попытка закрыла последний незакрытый урок курса с картой
	(learning-services#827): все уроки релиза пройдены, а этот — этой попыткой (прохождение
	отмечено пройденным не раньше, чем она завершена). Повторная сдача пройденного урока
	подсказки не несёт, как повторное закрытие у `complete_lesson`. Курс без карты — одна
	выборка; урок не последний — выход без журнала."""
	if not index.карта_компетенций(релиз):
		return []
	прохождения_курса = {
		р.lesson_key: р
		for р in frappe.get_all(
			"Agent Lesson Run",
			filters={"student": ученик, "course": курс},
			fields=["lesson_key", "status", "passed_at"],
		)
	}
	if any(
		getattr(прохождения_курса.get(урок), "status", None) != очередь_компетенций.ПРОЙДЕН
		for урок in index.ключи_уроков(релиз)
	):
		return []
	завершена = frappe.db.get_value("Agent Quiz Attempt", attempt, "finished_at")
	if not (прохождения_курса[ключ].passed_at and завершена and прохождения_курса[ключ].passed_at >= завершена):
		return []
	карта = очередь_компетенций.карта_ученика(ученик, курс, релиз, ключ, с_похожими=True)
	return _подсказки_курса(ученик, курс, релиз, карта)


def _после_закрытия(
	ученик: str, курс: str, lesson: str, пространство: str | None, подсказки: list[dict]
) -> dict:
	"""Что дальше после закрытого урока — одно на оба пути закрытия (`complete_lesson` и сданный
	квиз): `next_lesson`, `empty_blocks` — пустые блоки документа урока, — `homework`, задание
	урока (`homework.к_закрытию`), и `course_hints` — подсказка курса (learning-services#827)."""
	return {
		"next_lesson": _следующий_урок(ученик, курс),
		"empty_blocks": _пустые_блоки_урока(ученик, курс, lesson, пространство or None),
		"homework": домашка.к_закрытию(ученик, lesson, курс, пространство or None),
		"course_hints": подсказки,
	}


@frappe.whitelist(methods=["POST"])
@частота("запись")
@контракт
def request_quiz(session: str) -> dict:
	"""Квиз урока курса из релиза по занятию: попытка и её первый неотвеченный вопрос (`release_quiz.начать`).

	Квиз открыт, когда обязательные пункты урока закрыты: иначе — отказ
	`goals_open` со списком открытых. Блокировки — прохождение, затем занятие.
	"""
	занятие = _своё_занятие(session)
	релиз, ключ = _урок_занятия(занятие)
	_требовать_доступ_к_курсу(занятие.student, занятие.course)
	_требовать_проверку(занятие, релиз)
	# Why: сданный квиз закрывает урок (`quiz.отметить_урок_пройденным`) — в уроке с картой
	# компетенций это был бы обход проверки компетенций (learning-services#809).
	if index.компетенции_урока(релиз, ключ):
		raise Отказ(
			КВИЗА_НЕТ,
			"В уроке с картой компетенций квиза нет: урок закрывается по свидетельствам — complete_lesson",
			session=session,
		)
	try:
		run = _прохождение_занятия(занятие, ключ)
		_требовать_закрытые_пункты(run)
		_предложить_очередь(занятие, релиз, ключ)
		return release_quiz.начать(run, занятие.name)
	except frappe.QueryDeadlockError:
		# Why: как у `complete_lesson` — прохождение и занятие читаются с
		# блокировкой, гонку MariaDB стенда отдаёт взаимоблокировкой.
		frappe.db.rollback()
		raise Отказ(ЗАНЯТО, "Урок сейчас меняет другой запрос — повторите", session=session)


@frappe.whitelist(methods=["POST"])
@частота("запись")
@контракт
def submit_answer(
	attempt: str, question: str, answer: str, student_words: str | None = None
) -> dict:
	"""Принимает ответ в попытку квиза урока из релиза: вердикт, следующий вопрос, в конце — итог.

	`student_words` необязателен: передан — идёт в журнал проверки, на вердикт
	не влияет (`release_quiz.ответить`). `Why:` каталоги коннекторов не
	принимают сбор слов разговора, которые инструменту для работы не нужны
	(learning-services#602).

	Итог сданной попытки закрывает урок и несёт то же, что `complete_lesson`:
	`next_lesson`, `empty_blocks`, `homework` и `course_hints`.
	"""
	попытка = frappe.db.get_value(
		"Agent Quiz Attempt",
		attempt,
		["student", "course", "lesson", "session", "release", "lesson_key"],
		as_dict=True,
	)
	if not попытка:
		raise frappe.DoesNotExistError(f"Agent Quiz Attempt {attempt} not found")
	if попытка.student != текущий_пользователь():
		# Права на чтение мало: занятия и попытки своих людей читает ещё и
		# руководитель, а отвечать за ученика он не должен — иначе сожжёт
		# ему попытку или провалит квиз за него.
		raise Отказ(ЧУЖОЕ_ЗАНЯТИЕ, "Это чужая попытка", attempt=attempt)
	try:
		# Доступ к курсу перепроверяет `ответить` — на каждом ответе.
		ответ = release_quiz.ответить(attempt, question, answer, student_words)
	except frappe.QueryDeadlockError:
		# Why: сданная попытка закрывает урок и пишет его прохождение с
		# блокировкой — гонка с фоновой сверкой прохождений или параллельным
		# ответом приходит взаимоблокировкой (как в `complete_lesson`): откат и
		# отказ «повторите», а не 500. Ответ не принят.
		frappe.db.rollback()
		raise Отказ(ЗАНЯТО, "Попытку сейчас меняет другой запрос — повторите", attempt=attempt)
	итог = ответ.get("result")
	if итог and итог["passed"]:
		пространство = frappe.db.get_value("Agent Learning Session", попытка.session, "organization")
		итог.update(
			_после_закрытия(
				попытка.student,
				попытка.course,
				попытка.lesson,
				пространство,
				_подсказки_после_квиза(
					attempt, попытка.student, попытка.course, попытка.release, попытка.lesson_key
				),
			)
		)
	return ответ


@frappe.whitelist()
@контракт
def lesson_session(lesson: str) -> dict:
	"""Последнее занятие ученика по уроку курса из релиза — чтобы вернуть его в разговор.

	`Why:` `start_lesson` переиспользует только незакрытое занятие, а
	закрытое квизом заводит заново — ученик, вернувшийся к пройденному уроку,
	видел его с первого вопроса (lms-platform#151). По этому методу сервис
	узнаёт, есть ли по уроку разговор и пройден ли урок, и решает: показать
	историю или начинать занятие.

	Метод только читает: занятий и прохождений не заводит, прохождение не
	сверяет и событий в журнал не пишет — иначе каждый возврат на страницу
	оставлял бы след, которого не было.
	"""
	ученик = текущий_пользователь()
	курс = _курс_урока(lesson)
	_требовать_доступ_к_курсу(ученик, курс)
	релиз = прохождения.действующий(курс)
	ключ = релиз and index.ключ_урока(релиз, lesson)
	if not ключ:
		raise Отказ(КУРС_НЕ_В_РЕЛИЗЕ, "Урок не из действующего релиза курса", course=курс, lesson=lesson)

	последние = frappe.get_all(
		"Agent Learning Session",
		filters={"student": ученик, "lesson": lesson},
		fields=["name", "status"],
		order_by="creation desc",
		limit=1,
	)
	занятие = последние[0] if последние else None
	return {
		"lesson": lesson,
		"title": frappe.db.get_value("Course Lesson", lesson, "title"),
		"course": курс,
		# Шапке веб-чата — место урока в курсе, как у `start_lesson` с каналом `web`.
		**_место_урока(lesson, курс),
		"session": занятие["name"] if занятие else None,
		"status": занятие["status"] if занятие else None,
		"has_chat_state": bool(
			занятие and frappe.db.exists("Agent Chat State", занятие["name"])
		),
		"completed": lesson in _пройденные(ученик, курс),
		"next_lesson": _следующий_урок(ученик, курс),
		# Шапке веб-чата «темы урока: 2 из 5» — цели урока по прохождению (#409).
		"objectives_progress": прохождения.цели_урока(ученик, курс, релиз, ключ),
	}


ДЛИННОЕ_СОСТОЯНИЕ = "state_too_long"
#: Предел состояния разговора, байт UTF-8. `Why:` состояние — весь разговор
#: занятия с ответами инструментов, и сотня ходов урока укладывается в сотни
#: килобайт; предел держит запись в разумных размерах и вчетверо ниже
#: `max_allowed_packet` базы (16 МиБ), а не отрезает живой урок. Байты, а не
#: знаки: кириллица — два байта на знак.
ДЛИНА_СОСТОЯНИЯ = 4 * 1024 * 1024
#: Длина версии состояния — длина поля `Data` в базе.
ДЛИНА_ВЕРСИИ = 140


def _проверить_состояние(state, version, **где) -> None:
	"""Состояние разговора — строка JSON в пределе размера, версия — короткая строка."""
	if not isinstance(state, str):
		raise Отказ(НЕВЕРНОЕ_СОСТОЯНИЕ, "Состояние разговора — строка JSON", **где)
	размер = len(state.encode())
	if размер > ДЛИНА_СОСТОЯНИЯ:
		raise Отказ(
			ДЛИННОЕ_СОСТОЯНИЕ,
			"Состояние разговора слишком большое",
			limit=ДЛИНА_СОСТОЯНИЯ,
			length=размер,
			**где,
		)
	try:
		json.loads(state)
	except ValueError as сбой:
		raise Отказ(НЕВЕРНОЕ_СОСТОЯНИЕ, "Состояние разговора — строка JSON", **где) from сбой
	if not isinstance(version, str) or len(version) > ДЛИНА_ВЕРСИИ:
		raise Отказ(НЕВЕРНОЕ_СОСТОЯНИЕ, f"Версия состояния — строка до {ДЛИНА_ВЕРСИИ} знаков", **где)


@frappe.whitelist()
@контракт
def chat_state(session: str) -> dict:
	"""Сохранённое состояние разговора веб-чата по своему занятию.

	Записи `Agent Chat State` ролью ученика не читаются: формат внутренний,
	и отдаётся он только этим методом, только владельцу занятия.
	"""
	занятие = _своё_занятие(session)
	запись = frappe.db.get_value(
		"Agent Chat State", занятие.name, ["state", "state_version"], as_dict=True
	)
	return {
		"session": занятие.name,
		"state": запись.state if запись else None,
		"version": запись.state_version if запись else None,
	}


@frappe.whitelist(methods=["POST"])
@частота("состояние")
@контракт
def save_chat_state(session: str, state: str, version: str) -> dict:
	"""Замещает состояние разговора веб-чата по своему занятию.

	Статус занятия не проверяется: квиз закрывает занятие посреди хода, а
	состояние пишется после хода — отказ терял бы последний ответ агента.
	"""
	занятие = _своё_занятие(session)
	_проверить_состояние(state, version, session=session)

	if frappe.db.exists("Agent Chat State", занятие.name):
		frappe.db.set_value(
			"Agent Chat State", занятие.name, {"state": state, "state_version": version}
		)
	else:
		frappe.get_doc(
			{
				"doctype": "Agent Chat State",
				"session": занятие.name,
				"state": state,
				"state_version": version,
			}
		).insert(ignore_permissions=True)
	return {"session": занятие.name, "version": version}


#: Ключ сценария боковой панели: `profile`, позже `onboarding`. Короткое имя
#: латиницей — им же сценарий называется в адресе панели.
КЛЮЧ_СЦЕНАРИЯ = re.compile(r"[a-z][a-z0-9_-]{0,31}")
#: Окно счёта ходов — 24 часа от первого хода окна; общее для сценариев
#: (`count_scenario_turn`) и уроков веб-чата (`count_lesson_turn`). `Why:` окно,
#: а не счёт навсегда: лимит навсегда закрыл бы профиль или урок ученику,
#: который вернётся к нему через полгода.
ОКНО_ХОДОВ = timedelta(days=1)
СЦЕНАРИЙ = "Agent Scenario State"


@frappe.whitelist()
@контракт
def scenario_state(key: str) -> dict:
	"""Сохранённый разговор сценария вне урока — свой.

	Записи `Agent Scenario State` ролью ученика не читаются: формат
	внутренний, и отдаётся он только этим методом, только владельцу.
	"""
	ключ = _ключ_сценария(key)
	запись = frappe.db.get_value(
		СЦЕНАРИЙ,
		{"student": текущий_пользователь(), "scenario_key": ключ},
		["state", "state_version"],
		as_dict=True,
	)
	return {
		"key": ключ,
		"state": запись.state if запись else None,
		"version": запись.state_version if запись else None,
	}


@frappe.whitelist(methods=["POST"])
@частота("состояние")
@контракт
def save_scenario_state(key: str, state: str, version: str) -> dict:
	"""Замещает разговор сценария. Счётчик ходов не трогает — он свой."""
	ключ = _ключ_сценария(key)
	_проверить_состояние(state, version, key=key)

	_с_повтором_при_гонке(
		_разговор_занят(ключ), _сохранить_разговор, текущий_пользователь(), ключ, state, version
	)
	return {"key": ключ, "version": version}


@frappe.whitelist(methods=["POST"])
@частота("запись")
@контракт
def reset_scenario_state(key: str) -> dict:
	"""Начинает разговор сценария заново.

	`Why:` счётчик ходов не сбрасывается — иначе лимит ходов обходился бы
	кнопкой «начать заново».
	"""
	ключ = _ключ_сценария(key)
	_с_повтором_при_гонке(_разговор_занят(ключ), _сбросить_разговор, текущий_пользователь(), ключ)
	return {"key": ключ}


@frappe.whitelist(methods=["POST"])
@частота("запись")
@контракт
def count_scenario_turn(key: str) -> dict:
	"""Засчитывает ход сценария и отвечает, сколько их в текущем окне.

	Лимит сверяет сервис чата: сколько ходов позволено, знает он. Счёт ведёт
	Frappe отдельным методом, а не перезаписью вместе с разговором: перезапись
	затёрла бы ход, засчитанный параллельно. Счётчик живёт в базе, поэтому
	рестарт сервиса его не обнуляет.
	"""
	ключ = _ключ_сценария(key)
	ходов = _с_повтором_при_гонке(_разговор_занят(ключ), _засчитать_ход, текущий_пользователь(), ключ)
	return {"key": ключ, "turns": ходов}


def _ключ_сценария(key) -> str:
	if not isinstance(key, str) or not КЛЮЧ_СЦЕНАРИЯ.fullmatch(key):
		raise Отказ(
			НЕВЕРНЫЙ_КЛЮЧ_СЦЕНАРИЯ,
			"Ключ сценария — латиница в нижнем регистре, цифры, «_» и «-», до 32 знаков",
			key=key,
		)
	return key


@frappe.whitelist(methods=["POST"])
@частота("запись")
@контракт
def count_lesson_turn(session: str) -> dict:
	"""Засчитывает ход веб-чата по уроку своего занятия и отвечает, сколько их в текущем окне.

	Лимит сверяет сервис чата, как у `count_scenario_turn`. Счёт — по
	прохождению урока, а не по записи занятия. `Why:` занятий у урока бывает
	несколько — новое заводится после квиза, закрытия без квиза и бездействия,
	— а предел ходов даётся на урок. Окно — те же сутки, что у сценария.
	"""
	занятие = _своё_занятие(session)
	ходов = _с_повтором_при_гонке(
		Отказ(ЗАНЯТО, "Урок сейчас меняет другой запрос — повторите", session=session),
		_засчитать_ход_урока,
		занятие,
	)
	return {"session": занятие.name, "lesson": занятие.lesson, "turns": ходов}


def _засчитать_ход_урока(занятие) -> int:
	"""Ход в счёт прохождения урока занятия — одним `UPDATE`, без чтения перед записью.

	`Why:` одна инструкция не теряет ход, засчитанный параллельно, и не
	держит прохождение заблокированным дольше самой записи: его же
	блокируют отметки пунктов и квиз.
	"""
	имя = занятие.run or _прохождение_занятия(занятие, _урок_занятия(занятие)[1]).name
	сейчас = now_datetime()
	# Порядок присваиваний важен: MariaDB вычисляет `SET` слева направо, и
	# `web_turns` должен сверяться с прежним `web_turns_since`, а не с новым.
	frappe.db.sql(
		"""
		UPDATE `tabAgent Lesson Run`
		SET web_turns = IF(web_turns_since IS NULL OR web_turns_since <= %(граница)s, 1, web_turns + 1),
			web_turns_since = IF(
				web_turns_since IS NULL OR web_turns_since <= %(граница)s, %(сейчас)s, web_turns_since
			)
		WHERE name = %(имя)s
		""",
		{"имя": имя, "сейчас": сейчас, "граница": сейчас - ОКНО_ХОДОВ},
	)
	return frappe.db.get_value(прохождения.ПРОХОЖДЕНИЕ, имя, "web_turns")


def _разговор_занят(ключ: str) -> Отказ:
	return Отказ(ЗАНЯТО, "Разговор сценария сейчас меняет другой запрос — повторите", key=ключ)


def _с_повтором_при_гонке(отказ: Отказ, действие, *args):
	"""Запись счёта или разговора — с одним повтором на новом снимке; не вышло — `отказ`.

	`Why:` MariaDB стенда работает со снимочной изоляцией
	(`innodb_snapshot_isolation`): два хода разом отдают второму
	взаимоблокировку на блокирующем чтении строки, которую первый изменил или
	вставил после начала снимка, а занятая строка — таймаут. Первый ход двух
	запросов разом упирается ещё и в уникальный индекс. Перечитать запись в
	той же транзакции нельзя — снимок тот же, и чтение снова упадёт. Поэтому
	откат и один повтор: на новом снимке чужая запись уже видна. Не вышло и со
	второго раза — `busy`. Сообщение «must be unique», которое Frappe кладёт в
	журнал перед исключением, убирается: при успехе повтора оно ушло бы в
	ответ.
	"""
	for попытка in range(2):
		сообщений = len(frappe.local.message_log)
		try:
			return действие(*args)
		except (frappe.QueryDeadlockError, frappe.QueryTimeoutError, frappe.UniqueValidationError):
			frappe.db.rollback()
			frappe.local.message_log = frappe.local.message_log[:сообщений]
			if попытка:
				raise отказ


def _засчитать_ход(ученик: str, ключ: str) -> int:
	отбор = {"student": ученик, "scenario_key": ключ}
	запись = frappe.db.get_value(
		СЦЕНАРИЙ, отбор, ["name", "turns", "turns_since"], as_dict=True, for_update=True
	)
	сейчас = now_datetime()
	if not запись:
		frappe.get_doc({"doctype": СЦЕНАРИЙ, **отбор, "turns": 1, "turns_since": сейчас}).insert(
			ignore_permissions=True
		)
		return 1
	if not запись.turns_since or запись.turns_since <= сейчас - ОКНО_ХОДОВ:
		ходов, с = 1, сейчас
	else:
		ходов, с = (запись.turns or 0) + 1, запись.turns_since
	frappe.db.set_value(СЦЕНАРИЙ, запись.name, {"turns": ходов, "turns_since": с})
	return ходов


def _сохранить_разговор(ученик: str, ключ: str, state: str, version: str) -> None:
	отбор = {"student": ученик, "scenario_key": ключ}
	имя = frappe.db.get_value(СЦЕНАРИЙ, отбор, for_update=True)
	if имя:
		frappe.db.set_value(СЦЕНАРИЙ, имя, {"state": state, "state_version": version})
	else:
		frappe.get_doc(
			{"doctype": СЦЕНАРИЙ, **отбор, "state": state, "state_version": version}
		).insert(ignore_permissions=True)


def _сбросить_разговор(ученик: str, ключ: str) -> None:
	имя = frappe.db.get_value(СЦЕНАРИЙ, {"student": ученик, "scenario_key": ключ}, for_update=True)
	if имя:
		frappe.db.set_value(СЦЕНАРИЙ, имя, {"state": None, "state_version": None})


@frappe.whitelist()
@контракт
def get_my_progress(space: str | None = None) -> dict:
	"""Сводка по себе в пространстве: курсы, их документы, последние занятия."""
	ученик = текущий_пользователь()
	организация = _названное_или_текущее(ученик, space)
	курсы = пространства.курсы(ученик, организация)
	# `new_since_visit` у документов — только сайту, как у `artifact`.
	новое = not запрос_агента()
	занятия = frappe.get_all(
		"Agent Learning Session",
		filters={"student": ученик, "organization": организация or ("is", "not set")},
		fields=["lesson", "status", "started_at"],
		order_by="started_at desc",
		limit=10,
	)
	return {
		"space": пространства.наружу(организация),
		"courses_total": len(курсы),
		"courses_overdue": sum(1 for к in курсы if к["overdue"]),
		"courses": [
			{
				"id": курс["course"],
				"title": frappe.db.get_value("LMS Course", курс["course"], "title"),
				"deadline": курс["deadline"],
				"overdue": курс["overdue"],
				"completion": _доля_пройденного(ученик, курс["course"]),
				# Документ — отдельно от доли уроков: урок засчитывает квиз, и
				# пройденный курс с пустым документом иначе не отличить от
				# собранного (learning-services#296).
				"documents": _перечень_артефактов(ученик, курс["course"], организация, новое=новое),
			}
			for курс in курсы
		],
		"recent_sessions": [
			{
				"lesson": з.lesson,
				"status": з.status,
				"started_at": з.started_at.isoformat() if з.started_at else None,
			}
			for з in занятия
		],
	}


# --- вспомогательное ---


def _названное_или_текущее(ученик: str, space: str | None) -> str | None:
	"""Пространство из параметра — с проверкой, что оно у ученика есть; без него — выбранное."""
	return пространства.проверить(ученик, space) if space else пространства.текущее(ученик)


def _требовать_доступ_к_курсу(ученик: str, course: str) -> None:
	"""Тот же отказ, что у начала урока: курс не назначен или приостановлен."""
	можно, причина = доступен_курс(ученик, course)
	if not можно:
		raise Отказ(причина, _("This course isn't available right now"), course=course)


def _текущее_занятие(ученик: str, lesson: str, пространство: str | None):
	"""Незакрытое занятие ученика по этому уроку в этом пространстве, если оно есть."""
	открытые = frappe.get_all(
		"Agent Learning Session",
		filters={
			"student": ученик,
			"lesson": lesson,
			"status": ("in", ОТКРЫТЫЕ),
			"organization": пространство or ("is", "not set"),
		},
		pluck="name",
		order_by="creation desc",
		limit=1,
	)
	return frappe.get_doc("Agent Learning Session", открытые[0]) if открытые else None


def _проверить_пробные_уроки(ученик: str, lesson: str) -> None:
	"""Отказывает, если пробные уроки веб-чата кончились, а этот не из их числа.

	Счёт по урокам, а не по занятиям: занятие закрывается по бездействию, и
	возврат в тот же урок на следующий день не должен тратить второй пробный.
	"""
	уроки = веб_уроки_ученика(ученик)
	if lesson in уроки:
		return
	порог = пробных_уроков()
	if len(уроки) >= порог:
		raise Отказ(
			ДЕМО_ИСЧЕРПАНО,
			"Пробные уроки в веб-чате пройдены — продолжить можно через своего агента",
			lessons_used=len(уроки),
			lessons_limit=порог,
		)


def _своё_занятие(session: str):
	"""Занятие текущего ученика. Чужое отклоняется до всякого действия."""
	занятие = frappe.get_doc("Agent Learning Session", session)
	if занятие.student != текущий_пользователь():
		raise Отказ(ЧУЖОЕ_ЗАНЯТИЕ, "Это чужое занятие", session=session)
	return занятие


def _заметки(ученик: str, course: str | None) -> dict:
	"""Факты, наблюдения и проект курса — с датами.

	`projects_elsewhere` — проекты других курсов, пока у этого курса своего
	нет: агент спрашивает, берём ли тот же, а не подставляет его молча
	(#408). Без курса все проекты — «в других курсах».

	Даты наружу не для красоты: наблюдение трёхмесячной давности и вчерашнее
	— разные утверждения, и без даты агент примет старое за текущее и станет
	объяснять человеку давно освоенное.

	`ignore_permissions` здесь безопасен: фильтр по ученику уже сузил выборку
	до своего, а права повторили бы то же условие вторым способом.
	"""
	записи = frappe.get_all(
		"Agent Student Note",
		filters={"student": ученик},
		fields=["note_key", "text", "kind", "course", "creation", "modified"],
		order_by="modified desc",
		ignore_permissions=True,
	)
	курс = course or ""
	факты, наблюдения, проект, другие = [], [], [], []
	for з in записи:
		запись = {
			"key": з.note_key,
			"text": з.text,
			"since": з.creation.isoformat() if з.kind == ЗАМЕТКА_ФАКТ else None,
			"updated": з.modified.isoformat(),
		}
		if з.kind == ЗАМЕТКА_ФАКТ:
			факты.append(запись)
		elif з.kind == ЗАМЕТКА_ПРОЕКТ and з.course == курс and курс:
			проект.append(запись)
		elif з.kind == ЗАМЕТКА_ПРОЕКТ:
			другие.append({**запись, "course": з.course})
		elif з.course == курс:
			наблюдения.append(запись)
	if проект:
		другие = []
	названия = (
		dict(
			frappe.get_all(
				"LMS Course",
				filters={"name": ("in", sorted({д["course"] for д in другие}))},
				fields=["name", "title"],
				as_list=True,
			)
		)
		if другие
		else {}
	)
	for д in другие:
		д["course_title"] = названия.get(д["course"])
	return {
		"facts": факты,
		"observations": наблюдения,
		"project": проект,
		"projects_elsewhere": другие,
	}


def _репорты_ученика(
	ученик: str, course: str | None = None, только_новые_итоги: bool = False
) -> list[dict]:
	"""Репорты занятий ученика, свежие сверху.

	Отбор — по занятиям ученика, а не по `owner`: репорт, перенесённый
	сотрудником платформы, записан от его имени, но остаётся репортом с
	занятия ученика. `только_новые_итоги` — закрытые, о которых ученик ещё
	не узнал.

	Наружу не идут занятие и вопрос квиза: занятие — внутренняя привязка, а
	идентификатор вопроса ученику ни о чём не говорит.
	"""
	репорт = frappe.qb.DocType("Agent Course Report")
	занятие = frappe.qb.DocType("Agent Learning Session")
	запрос = (
		frappe.qb.from_(репорт)
		.join(занятие)
		.on(репорт.session == занятие.name)
		.select(
			репорт.name,
			репорт.course,
			репорт.kind,
			репорт.lesson,
			репорт.objective,
			репорт.text,
			репорт.creation,
			репорт.status,
			репорт.resolution,
			репорт.resolved_at,
			репорт.duplicate_of,
		)
		# Архивное поле — занятия, сброшенные админкой: репорт остаётся
		# ученика, и ответ автора он должен видеть (learning-services#313).
		.where((занятие.student == ученик) | (занятие.archived_student == ученик))
		.orderby(репорт.creation, order=Order.desc)
		.limit(РЕПОРТОВ_УЧЕНИКА)
	)
	if course:
		запрос = запрос.where(репорт.course == course)
	if только_новые_итоги:
		запрос = запрос.where(репорт.status.isin(ЗАКРЫТЫЕ_РЕПОРТЫ)).where(
			репорт.student_notified_at.isnull()
		)
	записи = запрос.run(as_dict=True)
	if not записи:
		return []

	названия = _названия_уроков(list({з.lesson for з in записи}))
	ответы_оригиналов = _ответы_оригиналов(записи)
	return [_репорт_наружу(з, названия, ответы_оригиналов) for з in записи]


def _ответы_оригиналов(записи: list) -> dict[tuple[str, str], str]:
	"""Ответы репортов, дублями которых признаны записи без своего ответа, —
	по (оригинал, курс оригинала).

	Дубль закрывают ссылкой на оригинал, а ответ пишут там: без него ученик
	узнал бы только, что его репорт — «дубль», но не чем кончилось дело.
	Ответ оригинала из другого курса не отдаётся, даже если ссылка на него
	записана: ученик увидел бы ответ о курсе, которого не проходил. Запись
	такую ссылку не пропускает (`reports.проверить_оригинал`), а здесь —
	вторая линия на случай записи мимо `validate`.
	"""
	оригиналы = {
		з.duplicate_of
		for з in записи
		if з.status == СТАТУСЫ_РЕПОРТОВ["duplicate"] and з.duplicate_of and not (з.resolution or "").strip()
	}
	if not оригиналы:
		return {}
	return {
		(о.name, о.course): о.resolution.strip()
		for о in frappe.get_all(
			"Agent Course Report",
			filters={"name": ("in", list(оригиналы))},
			fields=["name", "course", "resolution"],
		)
		if (о.resolution or "").strip()
	}


def _репорт_наружу(запись, названия: dict[str, str], ответы_оригиналов: dict[tuple[str, str], str]) -> dict:
	ответ = (запись.resolution or "").strip() or ответы_оригиналов.get((запись.duplicate_of, запись.course))
	return {
		"id": запись.name,
		"kind": ИМЯ_ВИДА_РЕПОРТА.get(запись.kind, запись.kind),
		"lesson": запись.lesson,
		"lesson_title": названия.get(запись.lesson),
		"objective": запись.objective or None,
		"text": запись.text,
		"reported_at": запись.creation.isoformat() if запись.creation else None,
		"status": ИМЯ_СТАТУСА_РЕПОРТА.get(запись.status, запись.status),
		"resolution": ответ or None,
		"resolved_at": запись.resolved_at.isoformat() if запись.resolved_at else None,
	}


def _отметить_показанные(репорты: list[dict]) -> None:
	"""Итог отдан агенту — ученик о нём узнал.

	Без смены `modified`: отметка — не правка репорта, и в очереди куратора
	он не должен всплывать как изменённый.
	"""
	if not репорты:
		return
	frappe.db.set_value(
		"Agent Course Report",
		{"name": ("in", [р["id"] for р in репорты])},
		"student_notified_at",
		now_datetime(),
		update_modified=False,
	)


#: Сколько последних уроков курса приносят с собой незакрытые цели — запасное
#: значение для настройки `carry_over_depth`. Считаются разные уроки, а не
#: занятия: урок, пройденный дважды, входит в глубину один раз.
ГЛУБИНА_ПЕРЕНОСА = 3
#: Сколько часов с прошлого занятия по курсу, чтобы начать с мостика, а не с
#: зачина; запасное значение для настройки `bridge_after_hours` (#238).
ПЕРЕРЫВ_ДЛЯ_МОСТИКА = 24


def глубина_переноса() -> int:
	"""Глубина переноса из настроек платформы; при пустой настройке — запасная."""
	return настройка("carry_over_depth", ГЛУБИНА_ПЕРЕНОСА)


def перерыв_для_мостика() -> int:
	"""Перерыв для мостика из настроек; отдельно от `session_timeout_hours`:
	таймаут закрывает занятие через шесть часов, а мостик нужен не после
	каждого закрытия (#238)."""
	return настройка("bridge_after_hours", ПЕРЕРЫВ_ДЛЯ_МОСТИКА)


def _состояние_старта(ученик: str, курс: str, lesson: str, занятие: str, есть_незакрытое: bool) -> dict:
	"""С чего начинать занятие: одно значение `opening` вместо набора признаков.

	Решает сервер, а не агент: разбирать признаки заново на каждом старте —
	место для ошибки, а жалоба, с которой всё началось, была ровно на начало
	занятия (#238). Правило — `начало_занятия`; здесь — выборка прочих
	занятий, время и перерыв для мостика из настроек.

	«Другое занятие» — любое, кроме текущего: незакрытое занятие того же урока
	переиспользуется, и продолжение не должно выглядеть повтором.

	Считаются только занятия со следом: отметкой пункта прохождения с этим
	занятием или закрытым уроком. Отметки ищутся в прохождении занятия (`run`):
	выборка идёт по индексу строк прохождения, а не по всей таблице пунктов. Брошенная в начале попытка — не занятие: по
	ней агент выдал бы `repeat` и начал «сразу к делу» с человеком, который
	урока не видел (#408).
	"""
	# Одним запросом, со следом сразу: выборки подряд — занятия, отметки,
	# закрытые уроки — стоили бы лишних обращений на каждом старте.
	прочие = frappe.db.sql(
		"""
		select s.lesson, s.started_at, s.last_activity_at
		from `tabAgent Learning Session` s
		where s.student = %(student)s and s.course = %(course)s and s.name != %(session)s
			and (
				exists (
					select 1 from `tabAgent Lesson Run Goal` g
					where g.parent = s.run and g.parenttype = 'Agent Lesson Run' and g.session = s.name
				)
				or exists (
					select 1 from `tabLMS Course Progress` p
					where p.member = s.student and p.course = s.course
						and p.lesson = s.lesson and p.status = %(done)s
				)
			)
		""",
		{"student": ученик, "course": курс, "session": занятие, "done": ПРОЙДЕН},
		as_dict=True,
	)
	return начало_занятия(
		прочие, lesson, есть_незакрытое, now_datetime(), lambda: timedelta(hours=перерыв_для_мостика())
	)


def начало_занятия(
	прочие: list[dict],
	lesson: str,
	есть_незакрытое: bool,
	сейчас: datetime,
	перерыв: Callable[[], timedelta],
) -> dict:
	"""`{opening, last_session_at}` по прочим занятиям ученика по курсу — без базы.

	`прочие` — занятия со следом, кроме текущего (`lesson`, `started_at`,
	`last_activity_at`); `сейчас` — время сайта, `перерыв` — функция,
	отдающая перерыв для мостика. Время занятия — `last_activity_at`, без него — `started_at`;
	`last_session_at` — самое позднее из них. Порядок проверок — порядок
	приоритета:

	- `repeat` — среди прочих есть занятие этого урока;
	- `first_in_course` — прочих нет;
	- `return` — `есть_незакрытое`, а с последнего занятия прошло больше
	  `перерыв`;
	- `new_lesson` — всё остальное.

	`перерыв` зовётся только на проверке `return` — при незакрытом и
	известном последнем занятии. `Why:` перерыв — настройка, она читается
	через кеш документов, и первое обращение стоит запроса к базе; на
	ветках без мостика обращения нет, как до выноса правила. `сейчас`
	вычисляется всегда — время сайта запросов не стоит.
	"""
	последнее = max(
		(з["last_activity_at"] or з["started_at"] for з in прочие if з["last_activity_at"] or з["started_at"]),
		default=None,
	)
	if any(з["lesson"] == lesson for з in прочие):
		opening = "repeat"
	elif not прочие:
		opening = "first_in_course"
	elif есть_незакрытое and последнее and сейчас - последнее > перерыв():
		opening = "return"
	else:
		opening = "new_lesson"
	return {"opening": opening, "last_session_at": последнее.isoformat() if последнее else None}


def _цели_открытого_занятия(ученик: str, course: str) -> list[dict] | None:
	"""Цели урока открытого занятия ученика по курсу (`_цели_занятия`); занятия нет — `None`."""
	открытые = frappe.get_all(
		"Agent Learning Session",
		filters={"student": ученик, "course": course, "status": ("in", ОТКРЫТЫЕ)},
		fields=["course", "lesson", "student"],
		order_by="last_activity_at desc",
		limit=1,
		ignore_permissions=True,
	)
	return _цели_занятия(открытые[0]) if открытые else None


def _цели_занятия(занятие) -> list[dict] | None:
	"""Цели урока занятия со статусом из прохождения ученика: `[{key, text, status}]`.

	Уровень целей, без пунктов и свидетельств (`runs.цели_урока`): ответ
	видит и ученик. Урока занятия нет в действующем релизе курса — `None`.
	Прохождение читается по ключу урока простым чтением: у занятия, открытого
	без прохождения, его ещё может не быть.
	"""
	релиз = прохождения.действующий(занятие.course)
	ключ = релиз and index.ключ_урока(релиз, занятие.lesson)
	if not ключ:
		return None
	return прохождения.цели_урока(занятие.student, занятие.course, релиз, ключ)


def _курс_урока(lesson: str) -> str:
	"""Курс урока — или отказ агенту: без курса занятию неоткуда взяться."""
	курс = курс_урока(lesson)
	if not курс:
		raise Отказ(УРОК_НЕ_НАЙДЕН, _("There's no such lesson"), lesson=lesson)
	return курс


def _выбрать_урок(ученик: str, организация: str | None) -> str:
	"""Урок, который продолжать, — первый из `_кандидаты`."""
	кандидаты = _кандидаты(ученик, организация)
	if not кандидаты:
		raise Отказ(НЕЧЕГО_УЧИТЬ, _("There are no unfinished lessons left"))
	return кандидаты[0]["lesson"]["id"]


def _место_урока(lesson: str, курс: str) -> dict:
	"""Номер урока в курсе, их число и название курса."""
	уроки = уроки_курса(курс)
	return {
		"number": уроки.index(lesson) + 1 if lesson in уроки else None,
		"total": len(уроки),
		"course_title": frappe.get_cached_value("LMS Course", курс, "title"),
	}


def _кандидаты(ученик: str, организация: str | None) -> list[dict]:
	"""Что продолжать в пространстве, по порядку: по уроку на курс.

	Первым — урок последнего занятия, если он не пройден, иначе следующий урок
	его курса; дальше курсы по сроку — сначала просроченные и срочные.
	`Why:` раньше выбор шёл только по сроку, и кто проходил курс Б, попадал в
	урок курса А, у которого был срок, — «неуместно и сбивает с толку»
	(learning-services#403). Горящий курс не пропадает: он следующий в списке,
	и развилка веб-чата показывает его со сроком.
	"""
	курсы = пространства.курсы(ученик, организация)
	if not курсы:
		return []
	по_курсу = {запись["course"]: запись for запись in курсы}
	порядок = sorted(
		курсы,
		key=lambda к: (к["deadline"] is None, к["deadline"] or "", not к["mandatory"]),
	)
	последнее = frappe.get_all(
		"Agent Learning Session",
		filters={"student": ученик, "course": ("in", list(по_курсу))},
		fields=["lesson", "course"],
		order_by="last_activity_at desc, creation desc",
		limit=1,
	)
	урок_последнего = None
	if последнее:
		курс_последнего = последнее[0].course
		порядок = [по_курсу[курс_последнего]] + [
			к for к in порядок if к["course"] != курс_последнего
		]
		урок_последнего = последнее[0].lesson

	названия_курсов = dict(
		frappe.get_all(
			"LMS Course",
			filters={"name": ("in", list(по_курсу))},
			fields=["name", "title"],
			as_list=True,
		)
	)
	# Курс, запертый программой, не предлагается: `start_lesson` на нём
	# откажет (#405).
	запертые = программы.запертые(ученик, list(по_курсу))
	итог = []
	for номер_курса, курс in enumerate(порядок):
		if курс["course"] in запертые:
			continue
		уроки = уроки_курса(курс["course"])
		пройдены = _пройденные(ученик, курс["course"])
		урок, причина = None, None
		if номер_курса == 0 and урок_последнего in уроки and урок_последнего not in пройдены:
			урок, причина = урок_последнего, "last_lesson"
		else:
			следующий = _первый_непройденный(уроки, пройдены)
			if следующий:
				урок = следующий["id"]
				причина = (
					"last_course"
					if номер_курса == 0 and последнее
					else ("deadline" if курс["deadline"] else "next")
				)
		if not урок:
			continue
		итог.append(
			{
				"lesson": {
					"id": урок,
					"title": frappe.db.get_value("Course Lesson", урок, "title"),
					"number": уроки.index(урок) + 1,
					"total": len(уроки),
				},
				"course": {"id": курс["course"], "title": названия_курсов.get(курс["course"])},
				"deadline": str(курс["deadline"]) if курс["deadline"] else None,
				"overdue": bool(курс.get("overdue")),
				"mandatory": bool(курс["mandatory"]),
				"reason": причина,
			}
		)
	return итог


@frappe.whitelist()
@контракт
def study_options(space: str | None = None) -> dict:
	"""Что продолжать: рекомендованный урок, другие курсы и остаток пробных уроков.

	Зовёт веб-чат, открытый без урока: вместо того чтобы молча начать урок и
	потратить пробный, он показывает развилку — главной кнопкой урок, который
	открыл бы `start_lesson` без аргументов, ниже другие курсы
	(learning-services#403). `web` — пустит ли веб-чат на этот урок: урок, уже
	начатый в браузере, пробного не тратит.
	"""
	ученик = текущий_пользователь()
	кандидаты = _кандидаты(ученик, _названное_или_текущее(ученик, space))
	использовано = веб_уроки_ученика(ученик)
	пробные = пробные_уроки_ученика(ученик, использовано)
	for кандидат in кандидаты:
		кандидат["web"] = bool(пробные["left"]) or кандидат["lesson"]["id"] in использовано
	return {
		"recommended": кандидаты[0] if кандидаты else None,
		"others": кандидаты[1:4],
		"web_demo": пробные,
	}


def _выбрать_урок_курса(ученик: str, курс: str) -> str:
	"""Следующий незакрытый урок одного курса — доступ проверяется до выбора.

	Отказ по доступу идёт раньше «всё пройдено»: иначе чужой курс отвечал бы
	тем, пройден ли он.
	"""
	_требовать_доступ_к_курсу(ученик, курс)
	следующий = _следующий_урок(ученик, курс)
	if not следующий:
		raise Отказ(НЕЧЕГО_УЧИТЬ, _("There are no unfinished lessons left in this course"), course=курс)
	return следующий["id"]


def _пройденные(ученик: str, курс: str) -> set[str]:
	return set(
		frappe.get_all(
			"LMS Course Progress",
			filters={"member": ученик, "course": курс, "status": ПРОЙДЕН},
			pluck="lesson",
		)
	)


def _доля_пройденного(ученик: str, курс: str) -> float:
	"""Доля пройденных уроков курса — её обещает контракт в сводке."""
	уроки = уроки_курса(курс)
	if not уроки:
		return 0.0
	пройдены = _пройденные(ученик, курс)
	return round(len([урок for урок in уроки if урок in пройдены]) / len(уроки), 2)


def _названия_уроков(уроки: list[str]) -> dict[str, str]:
	"""Названия списка уроков одним запросом."""
	if not уроки:
		return {}
	return {
		урок.name: урок.title
		for урок in frappe.get_all(
			"Course Lesson", filters={"name": ("in", уроки)}, fields=["name", "title"]
		)
	}


def _первый_непройденный(уроки: list[str], пройдены: set[str]) -> dict | None:
	"""Первый урок, до которого ученик ещё не дошёл."""
	for урок in уроки:
		if урок not in пройдены:
			return {"id": урок, "title": frappe.db.get_value("Course Lesson", урок, "title")}
	return None


def _следующий_урок(ученик: str, курс: str) -> dict | None:
	return _первый_непройденный(уроки_курса(курс), _пройденные(ученик, курс))
