# Copyright (c) 2026, NikoMusaev and Contributors
# See license.txt
"""Настройка при установке и миграции."""

from zoneinfo import available_timezones

import frappe
from frappe.utils import cint, get_url

from lms_frappe_app import site_secrets
from lms_frappe_app.agent_learning.doctype.agent_learning_settings.agent_learning_settings import (
	НАСТРОЙКИ,
)
from lms_frappe_app.agent_learning.releases import projection
from lms_frappe_app.personal_data import закрыть_штатные_запросы, обеспечить_сроки_журналов

#: Пункты сайдбара Frappe Learning — в том порядке, в каком их видит ученик:
#: сначала способы заниматься, документы последними (lms-platform#311).
#: Web Page — обязательное поле пункта, а `route` и `title` пункт берёт из неё
#: (`fetch_from`). Заглушки не публикуются: сами страницы живут в Learning и в
#: MCP-сервисе, а с маршрута заглушки на них ведёт `website_redirects` в hooks.
#:
#: Подпись (`title`) — английский исходник: SPA переводит её `__()` на язык
#: пользователя, русский — перевод в `translations/ru.csv` и переводах
#: Learning (learning-services#767); прежние русские подписи стенда
#: переименовал патч `sidebar_titles_english`.
#:
#: Иконка — имя компонента `lucide-vue-next` (PascalCase), как её сохраняет
#: выбор иконки в самом Learning: по нему рисует сайдбар на десктопе, а
#: телефон выводит из него класс `lucide-…`. `Why:` имена в kebab-case
#: телефон понимал, а десктоп — нет, и пункты платформы стояли без иконок.
ПУНКТЫ_САЙДБАРА = (
	# Веб-чат живёт в MCP-сервисе на том же домене, что и сайт. Маршрут заглушки
	# не начинается с путей этого сервиса: Traefik сопоставляет их по префиксу, и
	# `/chat-…` ушёл бы в MCP-сервис с «Not Found» вместо переадресации.
	{"title": "Study in the browser", "route": "study-in-browser", "icon": "MessageCircle", "page": "/chat"},
	{"title": "Connect an assistant", "route": "agent-sidebar", "icon": "Bot", "page": "/lms/agent"},
	{"title": "My documents", "route": "artifacts-sidebar", "icon": "FileText", "page": "/lms/documents"},
	# Подключённые агенты и сессии браузера (learning-services#669): меню
	# пользователя живёт в Learning, а не в приложении, и дорога туда — пункт
	# сайдбара.
	{"title": "Agents and sessions", "route": "connections-sidebar", "icon": "ShieldCheck", "page": "/connections"},
)

#: Иконки, которые прежде ставила сама установка, — их правка админа не трогает.
ПРЕЖНИЕ_ИКОНКИ = {"message-circle", "bot", "file-text", ""}


def обеспечить_пункты_сайдбара() -> None:
	"""Пункты приложения в сайдбаре Frappe Learning — есть, с иконкой, по порядку.

	Сайдбар читает дочернюю таблицу `LMS Settings.sidebar_items` в её порядке
	и ведёт по `route` обычной ссылкой. Пункты платформы идут первыми и в
	порядке `ПУНКТЫ_САЙДБАРА`, пункты, добавленные админом, — следом, в своём.
	Иконку установка меняет, только если та осталась от неё самой: выбранную
	админом не трогает. Подпись задаётся при создании заглушки, дальше её
	правит админ, и деплой её не трогает: переименование пункта платформой —
	разовым патчем. Идемпотентно: вызывается при установке и при каждой
	миграции, и без расхождений ничего не сохраняет.
	"""
	заглушки = [_заглушка(пункт) for пункт in ПУНКТЫ_САЙДБАРА]
	настройки = frappe.get_single("LMS Settings")
	строки = {строка.web_page: строка for строка in настройки.sidebar_items}

	наши = []
	for пункт, заглушка in zip(ПУНКТЫ_САЙДБАРА, заглушки):
		строка = строки.get(заглушка)
		if строка is None:
			строка = frappe._dict(web_page=заглушка, icon=пункт["icon"])
		elif (строка.icon or "") in ПРЕЖНИЕ_ИКОНКИ:
			строка.icon = пункт["icon"]
		наши.append(строка)
	чужие = [строка for строка in настройки.sidebar_items if строка.web_page not in заглушки]

	было = [(строка.web_page, строка.icon) for строка in настройки.sidebar_items]
	стало = [(строка.web_page, строка.icon) for строка in наши + чужие]
	if было == стало:
		return
	настройки.set(
		"sidebar_items",
		[{"web_page": строка.web_page, "icon": строка.icon} for строка in наши + чужие],
	)
	настройки.save(ignore_permissions=True)


def _заглушка(пункт: dict) -> str:
	имя = frappe.db.get_value("Web Page", {"route": пункт["route"]})
	if имя:
		return имя
	return (
		frappe.get_doc(
			{
				"doctype": "Web Page",
				"published": 0,
				"content_type": "Rich Text",
				"main_section": f"<p>Страница живёт в приложении: {пункт['page']}.</p>",
				"title": пункт["title"],
				"route": пункт["route"],
			}
		)
		.insert(ignore_permissions=True)
		.name
	)


def обеспечить_индекс_заметок() -> None:
	"""Уникальность ключа заметки на уровне базы.

	`Why:` замещение по ключу — договор всей затеи. Проверка в Python держит
	его, пока запись идёт из одного места; индекс держит всегда, включая
	правку из админки и гонку двух вызовов агента. Пустой курс у фактов
	хранится строкой, а не NULL: NULL-ы MariaDB считает различными, и дубли
	прошли бы мимо индекса.
	"""
	frappe.db.sql_ddl(
		"""
		CREATE UNIQUE INDEX IF NOT EXISTS `agent_student_note_key`
		ON `tabAgent Student Note` (`student`, `course`, `note_key`)
		"""
	)


def обеспечить_индекс_сценариев() -> None:
	"""Разговор сценария один на «ученик + ключ сценария».

	`Why:` та же причина, что у индекса заметок: метод ищет запись перед
	созданием, но гонку двух ходов и правку из админки держит только база.
	Две записи одного сценария — два разговора и два счётчика ходов, из
	которых метод видел бы случайный, а лимит ходов обходился бы вторым.
	"""
	frappe.db.sql_ddl(
		"""
		CREATE UNIQUE INDEX IF NOT EXISTS `agent_scenario_state_key`
		ON `tabAgent Scenario State` (`student`, `scenario_key`)
		"""
	)


def обеспечить_индекс_артефактов() -> None:
	"""Экземпляр артефакта один на «ученик + курс + артефакт + пространство».

	`Why:` та же причина, что у индекса заметок: метод записи ищет экземпляр
	перед созданием, но гонку двух вызовов агента и правку из админки держит
	только база. Два экземпляра одного документа — это два разных «резюме
	проекта», из которых страница покажет случайный.

	Пространство входит в ключ (learning-services#346): один курс проходится
	лично и в компании, и документов у него два. Входит через вычисляемую
	колонку `space_key`: личное пространство — пустое `organization`, а NULL в
	уникальном индексе MariaDB не равен NULL, и личные документы дублировались
	бы беспрепятственно.
	"""
	frappe.db.sql_ddl(
		"""
		ALTER TABLE `tabAgent Student Artifact`
		ADD COLUMN IF NOT EXISTS `space_key` varchar(140)
		AS (ifnull(`organization`, '')) PERSISTENT
		"""
	)
	frappe.db.sql_ddl(
		"DROP INDEX IF EXISTS `agent_student_artifact_key` ON `tabAgent Student Artifact`"
	)
	frappe.db.sql_ddl(
		"""
		CREATE UNIQUE INDEX IF NOT EXISTS `agent_student_artifact_space_key`
		ON `tabAgent Student Artifact` (`student`, `course`, `artifact`, `space_key`)
		"""
	)


def обеспечить_индекс_релизов() -> None:
	"""Версия релиза одна на курс (learning-services#500).

	`Why:` версию считает сервис публикации под блокировкой строки курса, но
	правку мимо кода и гонку держит только база: дубль версии сделал бы
	«действующий релиз» неоднозначным, а историю курса — нелинейной.
	"""
	frappe.db.sql_ddl(
		"""
		CREATE UNIQUE INDEX IF NOT EXISTS `agent_course_release_version`
		ON `tabAgent Course Release` (`course`, `version`)
		"""
	)


def обеспечить_индекс_ключей_проекции() -> None:
	"""Ключ релиза один на запись курса: `(course, chapter_key)` у глав,
	`(course, lesson_key)` у уроков (learning-services#514).

	`Why:` проекция находит главу и урок курса по ключу на записи
	(`projection.известные`); вторая запись под тем же ключом сделала бы
	выбор случайным. Проекция ищет запись перед созданием под блокировкой
	курса, но правку мимо кода держит только база. Записи без ключа индекс не
	ловит: ключ пустой — NULL (`projection.ключ_только_из_релиза`), а NULL-ы MariaDB
	различны.

	Зовут её `after_sync` и `after_migrate`. При установке приложения поля
	заводит синхронизация фикстур, а она идёт после `after_install` и перед
	`after_sync` (`frappe.installer.install_app`). На миграции поля уже есть:
	патч `release_record_keys` и синхронизация фикстур идут раньше
	`after_migrate`. Поля нет — индекс не заводится. Патч пишет ключ курса не
	больше чем на одну запись, а проекция — только ключ, которого у записей
	курса нет: индекс встаёт без дублей.
	"""
	for doctype, поле in projection.ПОЛЕ_КЛЮЧА.items():
		if not frappe.db.has_column(doctype, поле):
			continue
		frappe.db.sql_ddl(
			f"""
			CREATE UNIQUE INDEX IF NOT EXISTS `course_{поле}`
			ON `tab{doctype}` (`course`, `{поле}`)
			"""
		)


def обеспечить_индекс_прохождений() -> None:
	"""Прохождение урока одно на «ученик + курс + ключ урока» (learning-services#504).

	`Why:` та же причина, что у индекса заметок: `runs.прохождение` ищет
	запись перед созданием, а параллельные вызовы агента и правку из админки
	держит только база. Два прохождения одного урока — две половины отметок, и
	статус цели зависел бы от того, какое прочитано. Архивные прохождения
	(`student` пуст) индекс не ловит: NULL-ы MariaDB различны, и после сброса
	урок проходится заново.
	"""
	frappe.db.sql_ddl(
		"""
		CREATE UNIQUE INDEX IF NOT EXISTS `agent_lesson_run_key`
		ON `tabAgent Lesson Run` (`student`, `course`, `lesson_key`)
		"""
	)


def обеспечить_индекс_ответов_квиза() -> None:
	"""Ответ на вопрос урока из релиза один на попытку (learning-services#504).

	`Why:` `release_quiz.ответить` проверяет «уже отвечено» перед записью, но
	проверка читает без блокировки, и второй из двух параллельных ответов
	прошёл бы её: второй вердикт по тому же вопросу назвал бы верный вариант.
	Держит только база.
	"""
	frappe.db.sql_ddl(
		"""
		CREATE UNIQUE INDEX IF NOT EXISTS `agent_quiz_answer_question_key`
		ON `tabAgent Quiz Answer` (`attempt`, `question_key`)
		"""
	)


def обеспечить_индекс_компетенций() -> None:
	"""Запись журнала карты компетенций одна на «ученик + ключ запроса» (learning-services#808).

	`Why:` ключ запроса — идемпотентность записи агента: повтор вызова после
	обрыва сети не должен давать второе свидетельство. Сервис ищет запись по
	ключу перед вставкой, но гонку двух одинаковых вызовов держит только база.
	У архивных записей ученик NULL — они ключ не занимают.
	"""
	frappe.db.sql_ddl(
		"""
		CREATE UNIQUE INDEX IF NOT EXISTS `agent_competency_event_request_key`
		ON `tabAgent Competency Event` (`student`, `request_key`)
		"""
	)


def обеспечить_индекс_проверок() -> None:
	"""Итог входной проверки один на «ученик + курс» (learning-services#871).

	`Why:` гонку двух одновременных записей итога держит только база. У
	архивных записей ученик NULL — они пару не занимают.
	"""
	frappe.db.sql_ddl(
		"""
		CREATE UNIQUE INDEX IF NOT EXISTS `agent_entry_check_student_course`
		ON `tabAgent Entry Check` (`student`, `course`)
		"""
	)


def обеспечить_индекс_попыток() -> None:
	"""Открытые попытки квиза курса — по индексу `(course, status)` (learning-services#514).

	`Why:` публикация читает открытые попытки своего курса с блокировкой
	(`release_quiz.заблокировать_открытые`). Без индекса MariaDB стенда (RR,
	`innodb_snapshot_isolation`) заблокировала бы строки и промежутки всей
	таблицы попыток всех курсов, и публикация падала бы на изменении любой
	попытки платформы.
	"""
	frappe.db.sql_ddl(
		"""
		CREATE INDEX IF NOT EXISTS `agent_quiz_attempt_course_status`
		ON `tabAgent Quiz Attempt` (`course`, `status`)
		"""
	)


def обеспечить_индекс_файлов() -> None:
	"""Файлы пользователя за окно квоты — по индексу `(owner, creation)`
	(learning-services#684).

	`Why:` квота места (`write_limits.занято_байт`) считается на каждую
	загрузку ученика, а таблица `File` общая для всего сайта: без индекса это
	проход по всем файлам платформы.
	"""
	frappe.db.add_index("File", ["owner", "creation"])


def обеспечить_индекс_домашек() -> None:
	"""Индексы сдач домашки: живая сдача одна на «задание + ученик + пространство»
	(learning-services#439), отбор по статусу и сроку (learning-services#452).

	`Why:` та же гонка, что у документов: выдача и сохранение ищут сдачу перед
	созданием, а два вызова подряд держит только база. Пространство — через
	вычисляемую `space_key`: NULL в уникальном индексе MariaDB не равен NULL.
	Архивные сдачи (`member` пуст) индекс не ловит по той же причине —
	повторное прохождение после сброса начинается с новой сдачи.
	"""
	frappe.db.sql_ddl(
		"""
		ALTER TABLE `tabAgent Homework Submission`
		ADD COLUMN IF NOT EXISTS `space_key` varchar(140)
		AS (ifnull(`organization`, '')) PERSISTENT
		"""
	)
	frappe.db.sql_ddl(
		"""
		CREATE UNIQUE INDEX IF NOT EXISTS `agent_homework_submission_space_key`
		ON `tabAgent Homework Submission` (`homework`, `member`, `space_key`)
		"""
	)
	# Why: очередь куратора, счётчик меню и ежечасные письма отбирают сдачи по
	# статусу, напоминания — ещё и по сроку (learning-services#452).
	frappe.db.sql_ddl(
		"""
		CREATE INDEX IF NOT EXISTS `agent_homework_submission_status_due`
		ON `tabAgent Homework Submission` (`status`, `due_at`)
		"""
	)


#: Ключи Google живут в конфигурации сайта, а не в коде: значения секретны, а
#: запись провайдера — данные, которые обязаны пережить пересоздание сайта.
КЛЮЧ_ID = "google_login_client_id"
КЛЮЧ_СЕКРЕТ = "google_login_client_secret"


def обеспечить_вход_через_google() -> None:
	"""Ключ входа через Google из конфигурации сайта.

	`Why:` запись `Social Login Key`, заведённая кликами в админке, живёт до
	пересоздания сайта. Стенд поднимается `create-site`, и такая настройка
	нигде не записана — после переезда или восстановления из бэкапа вход
	исчезает молча, а замечает это первый ученик, который не смог войти.

	Ключей в конфиге нет — не делаем ничего: локальная разработка не обязана
	держать секреты Google, а пустая запись сломала бы кнопку на `/login`.
	"""
	client_id = frappe.conf.get(КЛЮЧ_ID)
	client_secret = frappe.conf.get(КЛЮЧ_СЕКРЕТ)
	if not client_id or not client_secret:
		return

	существует = frappe.db.exists("Social Login Key", "google")
	ключ = (
		frappe.get_doc("Social Login Key", "google")
		if существует
		else frappe.new_doc("Social Login Key")
	)
	if not существует:
		# Адреса, скоупы и иконку задаёт сам Frappe: свои копии разъехались бы
		# с ним при первом же обновлении. Метод объявлен пригодным именно для
		# создания ключа из контроллера.
		ключ.get_social_login_provider("Google", initialize=True)

	if not _расходится(ключ, client_id, client_secret):
		return

	ключ.update(
		{
			"social_login_provider": "Google",
			"client_id": client_id,
			"client_secret": client_secret,
			"enable_social_login": 1,
			# Пускаем всех: платформа открыта, ограничение по доменам
			# организаций сознательно не вводится.
			"sign_ups": "Allow",
		}
	)
	ключ.save(ignore_permissions=True)


def _расходится(ключ, client_id: str, client_secret: str) -> bool:
	"""Отличается ли запись от конфигурации.

	`Why:` `after_migrate` зовётся на каждый старт контейнера, и безусловное
	сохранение писало бы новую версию документа на ровном месте.
	"""
	from frappe.utils.password import get_decrypted_password

	if ключ.is_new():
		return True
	if ключ.client_id != client_id or not ключ.enable_social_login:
		return True
	if ключ.sign_ups != "Allow":
		return True
	# Латиница вопреки стилю: трассировку с переменными (Error Log, Sentry)
	# Frappe чистит по латинским подстрокам имён — кириллическое имя с секретом
	# ушло бы в журнал как есть (learning-services#664).
	previous_secret = get_decrypted_password(
		"Social Login Key", "google", "client_secret", raise_exception=False
	)
	return previous_secret != client_secret


#: OAuth-клиент веб-чата тоже приезжает из конфигурации сайта: те же id и
#: секрет знает MCP-сервис, а оболочки контейнера на стенде нет.
КЛЮЧ_ЧАТА_ID = "web_chat_oauth_client_id"
КЛЮЧ_ЧАТА_СЕКРЕТ = "web_chat_oauth_client_secret"
КЛЮЧ_ЧАТА_ВОЗВРАТ = "web_chat_redirect_uri"
ИМЯ_КЛИЕНТА_ЧАТА = "Cenda Web Chat"


def обеспечить_клиента_веб_чата() -> None:
	"""OAuth-клиент веб-чата MCP-сервиса из конфигурации сайта.

	`Why:` та же причина, что у ключа Google: клиент, заведённый в desk, не
	переживает пересоздания сайта, а завести его скриптом на стенде нечем.
	Флаги — часть договора с учеником: без Skip Authorization он видит экран
	согласия, без Client Secret Post сервис не обменяет код на токен (заголовок
	Basic Frappe принимает за вход пользователя). Ручная правка флагов
	возвращается на следующей миграции.

	Ключи заданы не все — не делаем ничего: клиент без секрета или адреса
	возврата — вход, который молча не работает.
	"""
	client_id = frappe.conf.get(КЛЮЧ_ЧАТА_ID)
	client_secret = frappe.conf.get(КЛЮЧ_ЧАТА_СЕКРЕТ)
	возврат = frappe.conf.get(КЛЮЧ_ЧАТА_ВОЗВРАТ)
	if not (client_id and client_secret and возврат):
		return

	нужные = {
		"app_name": ИМЯ_КЛИЕНТА_ЧАТА,
		"client_secret": client_secret,
		"redirect_uris": возврат,
		"default_redirect_uri": возврат,
		"scopes": "all",
		"grant_type": "Authorization Code",
		"response_type": "Code",
		"skip_authorization": 1,
		"token_endpoint_auth_method": "Client Secret Post",
	}
	if frappe.db.exists("OAuth Client", client_id):
		клиент = frappe.get_doc("OAuth Client", client_id)
		# Безусловное сохранение писало бы версию на каждый старт контейнера.
		if all(клиент.get(поле) == значение for поле, значение in нужные.items()):
			return
		клиент.update(нужные)
		клиент.save(ignore_permissions=True)
		return
	# Имя записи = id из конфигурации: `client_id` Frappe выводит из имени.
	frappe.get_doc({"doctype": "OAuth Client", **нужные}).insert(
		ignore_permissions=True, set_name=client_id
	)


ЯЗЫК = "ru"


def обеспечить_русский_язык() -> None:
	"""Русский — язык платформы и включён в списке языков.

	Только при установке сайта. `Why:` Frappe оставляет язык в системных
	настройках пустым (интерфейс уходит в `en`), а `ru` заводит выключенным
	(`frappe/geo/languages.csv`): без этого шага новый сайт открывается на
	английском, а русского нет ни в селекторе профиля, ни в подборе по
	`Accept-Language` (#540). Мастер настройки предзаполняет язык из системных
	настроек и меняет его только по явному выбору. Не на каждую миграцию: на
	действующем сайте язык — выбор администратора.
	"""
	if not frappe.db.exists("Language", ЯЗЫК):
		return
	frappe.db.set_value("Language", ЯЗЫК, "enabled", 1)
	frappe.db.set_single_value("System Settings", "language", ЯЗЫК)
	frappe.clear_document_cache("System Settings", "System Settings")
	согласовать_умолчание_языка()
	# Списки языков и словарь кэшируются: без сброса остались бы прежними.
	frappe.client_cache.delete_value("languages")
	frappe.cache.delete_value("languages_with_name")
	frappe.cache.delete_key("merged_translations")


def согласовать_умолчание_языка() -> None:
	"""Умолчание `language` — язык из системных настроек.

	Им Frappe заполняет язык каждого нового пользователя
	(`Document._set_defaults`), а пишет его только сохранение системных
	настроек (`System Settings.set_defaults`). `Why:` язык, поставленный в
	обход сохранения, оставлял умолчание прежним: в настройках `ru`, а новые
	ученики получали `en` от мастера настройки (#633).
	"""
	язык = frappe.db.get_single_value("System Settings", "language")
	if язык and frappe.db.get_default("language") != язык:
		frappe.db.set_default("language", язык)


def обеспечить_значения_настроек() -> None:
	"""Незаполненным полям `Agent Learning Settings` — значения по умолчанию.

	`Why:` поле Single-доктайпа, появившееся миграцией, на существующем стенде
	остаётся без строки в `tabSingles`: код возьмёт запасное значение из
	константы, а админ увидит пустое поле и не узнает, на чём платформа
	работала до сих пор. Значения берутся из схемы доктайпа, чтобы не заводить
	им второй дом в коде установки.

	Заполненное не переписывается — включая пустую строку: `after_migrate`
	зовётся на каждый старт контейнера, и иначе правка из админки откатывалась
	бы на ближайшем деплое. Строка в `tabSingles` есть — поле уже видели.
	"""
	заполненные = frappe.db.get_singles_dict(НАСТРОЙКИ)
	умолчания = {
		поле.fieldname: поле.default
		for поле in frappe.get_meta(НАСТРОЙКИ).fields
		if поле.default
	}
	# Адрес сервиса агента в схеме пустой: он зависит от сайта, а не от кода.
	умолчания.setdefault("agent_service_url", get_url().rstrip("/"))

	новые = {
		поле: значение
		for поле, значение in умолчания.items()
		if поле not in заполненные
	}
	if not новые:
		return
	for поле, значение in новые.items():
		frappe.db.set_single_value(НАСТРОЙКИ, поле, значение)
	frappe.clear_document_cache(НАСТРОЙКИ, НАСТРОЙКИ)


#: Настройки входа, которые держит код, а не админка (learning-services#666,
#: самооценка ASVS learning-services#664). Ручная правка возвращается на
#: следующей миграции.
НАСТРОЙКИ_ВХОДА = {
	# Вход по ссылке из письма без пароля отклонён решением владельца 1 октября
	# 2026 (learning-services, `docs/plans/2026-10-01-access-flows-design.md`);
	# ASVS 6.3.4 — ссылка в обход будущего второго фактора. Кнопку на `/login`
	# Frappe рисует по этому же флагу, других зависимостей у страницы нет.
	"login_with_email_link": 0,
	# Трассировка в ответе раскрывает код и данные; машинные коды отказов
	# контракта едут успешным ответом и от неё не зависят (`agent_learning/errors.py`).
	"allow_error_traceback": 0,
	# Блокировка входа по паролю после неудач — на аккаунт, а не на IP
	# (`frappe.auth.get_login_attempt_tracker`). Было 10 попыток на 60 секунд:
	# около 14 тысяч в сутки. 5 попыток на 15 минут — около 480: ASVS 6.3.1
	# и NIST SP 800-63B-4 (не больше 100 неудач подряд) с запасом. Плата —
	# чужой может держать аккаунт закрытым для пароля, но вход через Google и
	# ссылка сброса пароля входят мимо счётчика (`login_as`).
	"allow_consecutive_login_attempts": 5,
	"allow_login_after_fail": 15 * 60,
	# Второй фактор — решение владельца (ASVS 6.3.3, learning-services#664):
	# приложение-генератор, для роли `System Manager` — см. `РОЛИ_С_2FA`.
	"enable_two_factor_auth": 1,
	"two_factor_method": "OTP App",
	"otp_issuer_name": "Cenda",
	# Простой сессии браузера; абсолютный срок — `session_guard.СРОК_СЕССИИ`.
	# Значение Frappe по умолчанию, закреплено (learning-services#691): правка
	# в админке меняла бы срок, записанный в `docs/process/auth-security.md`.
	"session_expiry": "170:00",
	# Не вход, но та же запись и тот же путь записи: телеметрия Frappe уводит
	# события пользователей стороннему сервису (Frappe) мимо согласия на
	# аналитику Cenda (learning-services#691). Флаг выключает и отправку ошибок
	# в Sentry Frappe (`frappe/utils/sentry.py`).
	"enable_telemetry": 0,
}

#: Типы файлов, которые Frappe принимает при загрузке из запроса, — от
#: пользователя, в любой доктайп (learning-services#683). Frappe сверяет со
#: списком расширение имени файла как есть (`File.validate_file_extension`),
#: поэтому написания одного типа перечислены отдельно: `JPG` и `JPEG`.
#: `Why:` пустая настройка пропускает любой тип. В списке — то, что
#: загружают в Learning (изображения, видео и звук уроков, PDF, архивы SCORM и
#: импорта курса), документы заданий и таблицы импорта данных, SVG (его
#: Frappe и nginx отдают только на скачивание); HTML, скрипты и
#: исполняемые — нет. Свой, более узкий список у домашки, без SVG, —
#: `uploads.ТИПЫ_ДОМАШКИ`.
ТИПЫ_ФАЙЛОВ = (
	"PNG", "JPG", "JPEG", "JPE", "JFIF", "GIF", "WEBP", "AVIF", "HEIC", "HEIF", "ICO", "BMP", "SVG",
	"PDF", "DOC", "DOCX", "XLS", "XLSX", "PPT", "PPS", "PPTX", "ODT", "ODS", "ODP", "RTF",
	"TXT", "MD", "MARKDOWN", "CSV", "VTT", "SRT",
	"MP4", "M4V", "WEBM", "OGV", "MOV", "MKV", "MPV", "MP3", "OGG", "OGA", "OPUS", "FLAC", "WAV",
	"M4A", "AAC",
	"ZIP",
)  # fmt: skip

#: Настройки файлов, которые держит код, — как `НАСТРОЙКИ_ВХОДА`.
НАСТРОЙКИ_ФАЙЛОВ = {"allowed_file_extensions": "\n".join(ТИПЫ_ФАЙЛОВ)}

#: Ключ `site_config.json`: часовой пояс сайта, если не `ПОЯС_ПО_УМОЛЧАНИЮ`.
#: `Why:` открытое приложение не навязывает пояс чужой установке.
КЛЮЧ_ПОЯСА = "lms_time_zone"
ПОЯС_ПО_УМОЛЧАНИЮ = "Asia/Samarkand"

#: Поля System Settings, которые держит код, кроме настроек входа. Значение,
#: которое задаёт конфигурация сайта, подставляет `настройки_сайта`.
НАСТРОЙКИ_СИСТЕМЫ = {
	# Часовой пояс сайта (learning-services#681). `Why:` Frappe хранит время
	# без зоны, в поясе сайта, — Error Log, Activity Log, занятия, попытки, сроки
	# токенов; зону к нему дописывает только чтение. Сменённый в админке пояс
	# молча сдвигает смысл всего записанного, а пустой — это `Asia/Kolkata`,
	# умолчание Frappe.
	"time_zone": ПОЯС_ПО_УМОЛЧАНИЮ,
	# Встроенный MCP Frappe (`/api/v2/mcp`), его включает миграция Frappe. `Why:`
	# MCP платформы — отдельный сервис, а этот открыл бы ролям desk вторую
	# поверхность, которой никто не пользуется и не стережёт.
	"enable_mcp": 0,
}

#: Роли, которым нужен второй фактор. Administrator — тоже System Manager.
#: Ученикам и сотрудникам без desk второй фактор не включается: Frappe при
#: включении 2FA через форму настроек ставит его роли `All`, то есть всем, —
#: поэтому флаг пишется в базу, а не сохранением документа.
РОЛИ_С_2FA = ("System Manager",)

#: Роли, у которых второй фактор снимается. `Why:` Frappe сам ставит его роли
#: `All` — всем пользователям, ученикам тоже, — когда 2FA включают сохранением
#: формы System Settings (`toggle_two_factor_auth`); на стенде так и случилось,
#: и флаг снимали вручную. Второй фактор ученикам владелец не вводил.
РОЛИ_БЕЗ_2FA = ("All",)

#: Ключ `site_config.json`: 1 — второй фактор на этом сайте выключен.
#: `Why:` только для локальной разработки: у Administrator локального сайта
#: почта `admin@example.com`, письмо с QR-кодом приложения-генератора до него
#: не дойдёт, и после миграции в desk не войти. На стенде ключа нет.
БЕЗ_2FA = "lms_disable_2fa_enforcement"


def настройки_сайта() -> dict:
	"""Поля System Settings, которые держит код, — для этого сайта.

	С ключом `БЕЗ_2FA` второй фактор выключен; пояс — из `КЛЮЧ_ПОЯСА`, если он
	задан. Неизвестный пояс не пишется, а ложится в Error Log: прежний пояс
	лучше чужого.
	"""
	нужные = {**НАСТРОЙКИ_ВХОДА, **НАСТРОЙКИ_ФАЙЛОВ, **НАСТРОЙКИ_СИСТЕМЫ}
	if cint(frappe.conf.get(БЕЗ_2FA)):
		нужные["enable_two_factor_auth"] = 0
	if пояс := frappe.conf.get(КЛЮЧ_ПОЯСА):
		if пояс in available_timezones():
			нужные["time_zone"] = пояс
		else:
			нужные.pop("time_zone")
			frappe.log_error(
				title="Часовой пояс сайта не изменён",
				message=f"{КЛЮЧ_ПОЯСА} в конфигурации сайта — неизвестный пояс «{пояс}».",
			)
	return нужные


def обеспечить_настройки_сайта() -> None:
	"""`настройки_сайта` в System Settings, второй фактор ролям `РОЛИ_С_2FA` и
	ни одной из `РОЛИ_БЕЗ_2FA`. С ключом `БЕЗ_2FA` в конфигурации сайта второй
	фактор выключается целиком, а ролям не ставится.

	Пишутся только расходящиеся поля: `after_migrate` зовётся на каждый старт
	контейнера, и безусловная запись меняла бы `modified` на ровном месте.
	Прямой записью, а не сохранением документа: `validate` System Settings
	проверяет и чужие поля, и сбой в них остановил бы миграцию; включение 2FA
	в `validate` ставит его роли `All`. Что делает `on_update` — умолчания
	полей и сброс кэша, — повторено здесь.
	"""
	from frappe.core.doctype.system_settings.system_settings import clear_system_settings_cache

	без_2fa = cint(frappe.conf.get(БЕЗ_2FA))
	нужные = настройки_сайта()
	текущие = frappe.db.get_singles_dict("System Settings", cast=True)
	новые = {поле: значение for поле, значение in нужные.items() if текущие.get(поле) != значение}
	if новые:
		frappe.db.set_single_value("System Settings", новые)
		# Умолчания читает desk: форма пользователя смотрит
		# `frappe.defaults.is_enabled("enable_two_factor_auth")`.
		for поле, значение in новые.items():
			frappe.db.set_default(поле, значение)
		frappe.clear_document_cache("System Settings", "System Settings")
		clear_system_settings_cache()
		frappe.local.system_settings = None
	роли = {роль: 0 for роль in РОЛИ_БЕЗ_2FA}
	if not без_2fa:
		роли.update({роль: 1 for роль in РОЛИ_С_2FA})
	for роль, значение in роли.items():
		прежнее = frappe.db.get_value("Role", роль, "two_factor_auth")
		if прежнее is not None and прежнее != значение:
			frappe.db.set_value("Role", роль, "two_factor_auth", значение)


#: Настройки OAuth, которые держит код (learning-services#691). Ручная правка
#: возвращается на следующей миграции.
НАСТРОЙКИ_OAUTH = {
	"OAuth Settings": {
		# Экран согласия — всегда, кроме клиентов с отметкой Skip Authorization
		# (веб-чат): включённый флаг пропускал его любому клиенту, у которого
		# уже есть токен пользователя.
		"skip_authorization": 0,
		# Метаданные сервера и динамическая регистрация — вход агентов.
		"show_auth_server_metadata": 1,
		"enable_dynamic_client_registration": 1,
		# Серверами авторизации в метаданных ресурса называется только Cenda.
		"show_social_login_key_as_authorization_server": 0,
	},
	# Прежняя запись того же флага: Frappe читает её, когда флаг выше снят.
	"OAuth Provider Settings": {"skip_authorization": "Force"},
}


def обеспечить_настройки_oauth() -> None:
	"""`НАСТРОЙКИ_OAUTH` — прямой записью расходящихся полей, как
	`обеспечить_настройки_сайта`."""
	for запись, поля in НАСТРОЙКИ_OAUTH.items():
		текущие = frappe.db.get_singles_dict(запись, cast=True)
		новые = {поле: значение for поле, значение in поля.items() if текущие.get(поле) != значение}
		if новые:
			frappe.db.set_single_value(запись, новые)
			frappe.clear_document_cache(запись, запись)


def выключить_прочих_провайдеров() -> None:
	"""Включённым остаётся только ключ входа Google (learning-services#691).

	Методы входа прочих провайдеров и так отвечают отказом (`google_login.py`);
	выключенный ключ ещё и убирает кнопку со страницы входа.
	"""
	for имя in frappe.get_all(
		"Social Login Key", filters={"enable_social_login": 1, "name": ["!=", "google"]}, pluck="name"
	):
		frappe.db.set_value("Social Login Key", имя, "enable_social_login", 0)


#: Флаги конфигурации сайта, с которыми стенд не поднимается: режим
#: разработчика (трассировки и правка DocType в desk), тесты на сайте
#: (`run-tests` пишет и удаляет записи) и серверные скрипты (код из базы).
ФЛАГИ_РАЗРАБОТКИ = ("developer_mode", "allow_tests", "server_script_enabled")

#: Ключ `site_config.json`: 1 — сайт разработки, флаги выше на нём разрешены.
#: Локальный стек и CI; на стенде ключа нет.
САЙТ_РАЗРАБОТКИ = "lms_development_site"


def проверить_флаги_разработки() -> None:
	"""`before_migrate`: отказ миграции, если на сайте не для разработки
	включён флаг из `ФЛАГИ_РАЗРАБОТКИ` (learning-services#691).

	`Why:` флаги живут в `site_config.json` и `common_site_config.json`, кодом
	их не выключить — а включённый на стенде флаг не виден, пока не
	понадобится. До миграции, а не после: схема и патчи не применяются, а
	сторожа повторяют `migrate` на каждом витке, и отказ остаётся в их логах,
	пока флаг не снят.
	"""
	if cint(frappe.conf.get(САЙТ_РАЗРАБОТКИ)):
		return
	включены = [флаг for флаг in ФЛАГИ_РАЗРАБОТКИ if cint(frappe.conf.get(флаг))]
	if включены:
		frappe.throw(
			f"На сайте включено {', '.join(включены)}: так стенд не работает. Снимите флаг "
			f"(bench --site <сайт> set-config -p <флаг> 0, общий — с -g) или пометьте сайт "
			f"разработки ключом {САЙТ_РАЗРАБОТКИ} = 1."
		)


def after_install() -> None:
	обеспечить_пункты_сайдбара()
	обеспечить_индекс_заметок()
	обеспечить_индекс_сценариев()
	обеспечить_индекс_артефактов()
	обеспечить_индекс_домашек()
	обеспечить_индекс_релизов()
	обеспечить_индекс_прохождений()
	обеспечить_индекс_ответов_квиза()
	обеспечить_индекс_попыток()
	обеспечить_индекс_компетенций()
	обеспечить_индекс_проверок()
	обеспечить_индекс_файлов()
	обеспечить_вход_через_google()
	обеспечить_клиента_веб_чата()
	обеспечить_значения_настроек()
	обеспечить_настройки_сайта()
	обеспечить_настройки_oauth()
	выключить_прочих_провайдеров()
	обеспечить_русский_язык()
	site_secrets.обеспечить()


def after_sync() -> None:
	"""После синхронизации фикстур при установке приложения: то, что опирается на поля фикстур."""
	обеспечить_индекс_ключей_проекции()


def after_migrate() -> None:
	обеспечить_пункты_сайдбара()
	обеспечить_индекс_заметок()
	обеспечить_индекс_сценариев()
	обеспечить_индекс_артефактов()
	обеспечить_индекс_домашек()
	обеспечить_индекс_релизов()
	обеспечить_индекс_ключей_проекции()
	обеспечить_индекс_прохождений()
	обеспечить_индекс_ответов_квиза()
	обеспечить_индекс_попыток()
	обеспечить_индекс_компетенций()
	обеспечить_индекс_проверок()
	обеспечить_индекс_файлов()
	обеспечить_вход_через_google()
	обеспечить_клиента_веб_чата()
	обеспечить_значения_настроек()
	обеспечить_настройки_сайта()
	обеспечить_настройки_oauth()
	выключить_прочих_провайдеров()
	обеспечить_сроки_журналов()
	закрыть_штатные_запросы()
	site_secrets.обеспечить()
