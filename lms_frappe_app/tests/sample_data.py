# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Данные для тестов: минимальная цепочка курса и учебные пользователи.

Живёт отдельным модулем, потому что нужна и тестам директивы, и тестам
занятий, и всему, что придёт следом. Лежит среди тестов, а не в
`agent_learning`: фикстуры ничего не обслуживают в работающем приложении, и
рядом с рабочими модулями их однажды позовут из рабочего кода.
"""

import frappe
from frappe.utils import get_url


def создать_урок(название: str = "Урок") -> str:
	"""Минимальная цепочка курс → глава → урок, возвращает имя урока."""
	course = frappe.get_doc(
		{
			"doctype": "LMS Course",
			"title": f"Курс для тестов ({название})",
			"short_introduction": "Курс для тестов",
			"description": "<p>Курс для тестов</p>",
			"published": 0,
			# instructors обязателен у LMS Course — без него вставка падает
			# с MandatoryError, а сообщение указывает на таблицу, а не на поле.
			"instructors": [{"instructor": "Administrator"}],
		}
	).insert(ignore_permissions=True)
	chapter = frappe.get_doc(
		{"doctype": "Course Chapter", "title": "Глава", "course": course.name}
	).insert(ignore_permissions=True)
	lesson = frappe.get_doc(
		{"doctype": "Course Lesson", "title": название, "chapter": chapter.name}
	).insert(ignore_permissions=True)
	# Ссылки главы и урока — то, чем Frappe Learning задаёт порядок. Без них
	# тестовые курсы отличались бы от настоящих там, где это важнее всего.
	привязать_главу(course.name, chapter.name)
	привязать_урок(chapter.name, lesson.name)
	return lesson.name


def привязать_главу(course: str, chapter: str) -> None:
	"""Добавляет главу в курс, задавая её место в порядке."""
	курс = frappe.get_doc("LMS Course", course)
	if not any(строка.chapter == chapter for строка in курс.chapters):
		курс.append("chapters", {"chapter": chapter})
		курс.save(ignore_permissions=True)


def привязать_урок(chapter: str, lesson: str) -> None:
	"""Добавляет урок в главу, задавая его место в порядке."""
	глава = frappe.get_doc("Course Chapter", chapter)
	if not any(строка.lesson == lesson for строка in глава.lessons):
		глава.append("lessons", {"lesson": lesson})
		глава.save(ignore_permissions=True)


def создать_пользователя(почта: str, *роли: str) -> str:
	"""Пользователь с ролями; уже существующему добавляются недостающие.

	Роли передаются прямо в `insert`. `Why:` второе сохранение User повторяет
	все хуки Frappe — контакт, уведомления, расшаривание, сброс кэша.
	`user_type` Frappe выставляет по ролям в `validate`, при `insert` так же,
	как при пересохранении. `LMS Student` Frappe Learning добавляет в
	`before_insert` любому новому пользователю, даже без этой роли в списке.

	`cache=False` обязателен: тесты откатывают транзакцию, а кеш документов
	переживает откат — проверка отвечала «есть», пользователь не создавался, и
	следующий тест падал на несуществующей ссылке.
	"""
	if not frappe.db.exists("User", почта, cache=False):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": почта,
				"first_name": почта.split("@")[0],
				"send_welcome_email": 0,
				"roles": [{"role": роль} for роль in роли],
			}
		).insert(ignore_permissions=True)
	else:
		_добрать_роли(почта, *роли)
	return почта


def _добрать_роли(почта: str, *роли: str) -> None:
	"""Добавляет пользователю роли, которых у него нет; все есть — не сохраняет."""
	пользователь = frappe.get_doc("User", почта)
	есть = {строка.role for строка in пользователь.roles}
	недостающие = [роль for роль in роли if роль not in есть]
	if недостающие:
		пользователь.add_roles(*недостающие)


def создать_ученика(почта: str) -> str:
	"""Пользователь с ролью ученика."""
	return создать_пользователя(почта, "LMS Student")


def создать_куратора(почта: str, роль: str = "Course Creator") -> str:
	"""Пользователь с правом собирать курсы.

	Роль задаётся: удаление уроков Frappe Learning разрешает только
	`Moderator`, и тесты на него заводят куратора с этой ролью.
	"""
	return создать_пользователя(почта, роль)


def создать_организацию(название: str, **поля) -> str:
	"""Организация с политикой по умолчанию."""
	if frappe.db.exists("Learning Organization", название, cache=False):
		return название
	return frappe.get_doc(
		{"doctype": "Learning Organization", "organization_name": название, **поля}
	).insert(ignore_permissions=True).name


def добавить_в_организацию(user: str, organization: str, role: str = "Member") -> str:
	return frappe.get_doc(
		{
			"doctype": "Organization Membership",
			"user": user,
			"organization": organization,
			"role": role,
		}
	).insert(ignore_permissions=True).name


def создать_курс(название: str) -> str:
	"""Курс без глав — когда урок не нужен, а курс нужен."""
	return frappe.get_doc(
		{
			"doctype": "LMS Course",
			"title": название,
			"short_introduction": "Курс для тестов",
			"description": "<p>Курс для тестов</p>",
			"published": 0,
			"instructors": [{"instructor": "Administrator"}],
		}
	).insert(ignore_permissions=True).name


def создать_менеджера(почта: str, organization: str, *доп_роли: str) -> str:
	"""Пользователь с ролью менеджера и членством в организации.

	Роль Frappe даёт возможность смотреть отчёты, членство — определяет, по
	каким именно организациям. Без второго роль не открывает ничего.
	`доп_роли` — сверх менеджерской, сразу при создании пользователя.
	"""
	if frappe.db.exists("User", почта, cache=False):
		_добрать_роли(почта, "Organization Manager", *доп_роли)
	else:
		создать_пользователя(почта, "LMS Student", "Organization Manager", *доп_роли)
	if not frappe.db.exists(
		"Organization Membership", {"user": почта, "organization": organization}
	):
		frappe.get_doc(
			{
				"doctype": "Organization Membership",
				"user": почта,
				"organization": organization,
				"role": "Manager",
			}
		).insert(ignore_permissions=True)
	return почта


def создать_занятие(student: str, lesson: str, run: str | None = None) -> str:
	"""Занятие с курсом и пространством — по тому же правилу, что у `start_lesson`;
	`run` — прохождение урока, к которому занятие относится."""
	from lms_frappe_app.agent_learning.spaces import пространство_курса

	глава = frappe.db.get_value("Course Lesson", lesson, "chapter")
	курс = frappe.db.get_value("Course Chapter", глава, "course")
	return frappe.get_doc(
		{
			"doctype": "Agent Learning Session",
			"student": student,
			"lesson": lesson,
			"course": курс,
			"organization": пространство_курса(student, курс) if курс else None,
			"run": run,
		}
	).insert(ignore_permissions=True).name


def как_из_релиза(документ):
	"""Документ, помеченный как запись публикации (`course_guard.ИЗ_РЕЛИЗА`).

	Домашку и схему документа курса из релиза пишет только публикация
	(learning-services#526), а тестам нужны и такие, каких образец релиза не даёт.
	"""
	from lms_frappe_app.agent_learning.releases.course_guard import ИЗ_РЕЛИЗА

	документ.flags[ИЗ_РЕЛИЗА] = True
	return документ


def создать_домашку(lesson: str, **поля):
	"""Домашнее задание урока (learning-services#439); поля по умолчанию — без срока.
	Урок может быть и уроком курса из релиза: задание пишется как публикацией,
	а отданный документ пометки публикации уже не несёт."""
	from lms_frappe_app.agent_learning.releases.course_guard import ИЗ_РЕЛИЗА

	задание = как_из_релиза(
		frappe.get_doc(
			{
				"doctype": "Agent Lesson Homework",
				"lesson": lesson,
				"title": "Встреча со спонсором",
				"description": "Проведите встречу и опишите итог.",
				**поля,
			}
		)
	).insert(ignore_permissions=True)
	задание.flags[ИЗ_РЕЛИЗА] = False
	return задание


def зачислить(ученик: str, lesson: str) -> str:
	"""Зачисление на курс урока — основание доступа ко всему учебному потоку."""
	глава = frappe.db.get_value("Course Lesson", lesson, "chapter")
	return зачислить_на_курс(ученик, frappe.db.get_value("Course Chapter", глава, "course"))


def зачислить_на_курс(ученик: str, курс: str) -> str:
	"""Зачисление на курс; уже зачислен — без второй записи."""
	if not frappe.db.exists("LMS Enrollment", {"member": ученик, "course": курс}):
		frappe.get_doc(
			{
				"doctype": "LMS Enrollment",
				"member": ученик,
				"course": курс,
				"member_type": "Student",
			}
		).insert(ignore_permissions=True)
	return курс


def курс_из_релиза(автор: str | None = None, *, релиз: dict | None = None) -> tuple[str, str]:
	"""Курс из релиза: (курс, релиз). Публикует `релиз` как есть, без него — образец
	`release_sample.пример_релиза` с новым ключом курса; от имени `автор`
	(по умолчанию `Administrator`), текущий пользователь после вызова прежний."""
	from lms_frappe_app.agent_learning.releases import service
	from lms_frappe_app.tests.release_sample import пример_релиза

	автор = автор or "Administrator"
	релиз = релиз or пример_релиза(f"sample-{frappe.generate_hash(length=8)}")
	прежний = frappe.session.user
	frappe.set_user(автор)
	try:
		итог = service.опубликовать(релиз, None, автор)
	finally:
		frappe.set_user(прежний)
	return итог["course"], итог["release"]


def урок_релиза(курс: str, ключ: str) -> str:
	"""`Course Lesson` урока действующего релиза курса по ключу урока."""
	from lms_frappe_app.agent_learning.releases import index

	релиз = frappe.db.get_value("LMS Course", курс, "active_release")
	return index.урок(релиз, ключ)["lesson"]


def занятие_релиза(ученик: str, курс: str, ключ: str) -> str:
	"""Занятие по уроку курса из релиза — со ссылкой на прохождение урока (найденное или новое)."""
	from lms_frappe_app.agent_learning.runs import service

	run = service.прохождение(ученик, курс, ключ)
	return создать_занятие(ученик, run.lesson, run=run.name)


def отметить_все_пункты(run: str, занятие: str | None = None) -> dict | None:
	"""Отмечает `done` все открытые обязательные пункты прохождения — по порядку релиза,
	с занятием `занятие`, когда оно дано.

	Отдаёт ответ последней отметки; открытых не было — `None`. `Why:` тестам
	квиза и закрытия урока отметки не интересны, но без них ворота квиза не
	пустят.
	"""
	from lms_frappe_app.agent_learning.runs import service

	ответ = None
	for пункт in service.открытые_обязательные(frappe.get_doc("Agent Lesson Run", run)):
		ответ = service.отметить(run, пункт["goal"], "done", "Свидетельство для теста", занятие=занятие)
	return ответ


def раздел(
	key: str,
	title: str | None = None,
	rows: str = "one",
	columns=None,
	lesson: str | None = None,
	description: str | None = None,
) -> dict:
	"""Раздел документа в форме релиза. `columns` — ключи колонок (необязательных,
	название — ключ) или колонки целиком `{key, title, required}`; без них —
	одна колонка с ключом раздела: у раздела `one` это поле, и ключи полей
	разных разделов не сталкиваются."""
	return {
		"key": key,
		"title": title or key,
		"description": description,
		"lesson": lesson,
		"rows": rows,
		"columns": [
			к if isinstance(к, dict) else {"key": к, "title": к, "required": False}
			for к in (columns if columns is not None else [key])
		],
	}


def схема_документа(
	course: str,
	artifact: str,
	title: str,
	blocks,
	purpose: str | None = None,
	summary: list | None = None,
) -> dict:
	"""Схема документа курса новой версией — ответом в форме контракта:
	`{ok, data: {id, course, artifact, version}}` или `{ok, error}`.

	`blocks` — разделы в форме релиза (`раздел`) с `lesson` — уроком, на
	котором раздел показывается; `summary` — «Коротко» документа, как в
	релизе. Схему документа курса пишет релиз; тестам движка нужна схема и без
	релиза. Пишется тем же `записать_схему` и с теми же флагами, что и у
	релиза.
	"""
	from lms_frappe_app.agent_learning.artifacts.course import записать_схему
	from lms_frappe_app.agent_learning.releases.document import ФЛАГИ_ЗАПИСИ
	from lms_frappe_app.api import контракт, список

	@контракт
	def записать() -> dict:
		версия = записать_схему(
			course, artifact, title, список(blocks), purpose=purpose, summary=summary, флаги=ФЛАГИ_ЗАПИСИ
		)
		return {"id": версия["id"], "course": course, "artifact": версия["slug"], "version": версия["version"]}

	return записать()


def политика_по_умолчанию() -> None:
	"""Возвращает общие настройки к значениям, на которые опираются тесты.

	`Why:` настройки — глобальный синглтон, читаемый через кеш документов на
	весь процесс. Первый же тест, изменивший их, ронял бы проверки в других
	файлах, и связь была бы неочевидной.
	"""
	настройки = frappe.get_doc("Agent Learning Settings")
	настройки.update(
		{
			"quiz_required": 1,
			"max_attempts": 3,
			"retry_delay_minutes": 60,
			"session_timeout_hours": 6,
			"carry_over_depth": 3,
			"bridge_after_hours": 24,
			"student_notes_limit": 20,
			"student_writes_per_minute": 60,
			"state_saves_per_minute": 600,
			"homework_saves_per_hour": 30,
			"document_pdf_per_minute": 10,
			"student_files_quota_mb": 200,
			"web_demo_lessons": 2,
			"entry_check_web_strands": 3,
			"agent_service_url": get_url().rstrip("/"),
		}
	)
	настройки.save(ignore_permissions=True)
	frappe.clear_document_cache("Agent Learning Settings", "Agent Learning Settings")


def настроить_квиз(**поля) -> None:
	"""Обязательность, лимит попыток и паузу задаёт платформа — одна на всех (#353)."""
	настройки = frappe.get_doc("Agent Learning Settings")
	настройки.update(поля)
	настройки.save(ignore_permissions=True)
	frappe.clear_document_cache("Agent Learning Settings", "Agent Learning Settings")
