# Copyright (c) 2026, NikoMusaev and Contributors
# See license.txt
"""Данные сайта в браузере: приватные файлы без кэша.

ASVS 14.3.1 и 14.3.2 (learning-services#688).

`Clear-Site-Data` сервер не шлёт. Chrome на Android держал ответ с ним
бесконечно — и с `"storage"`, и с одним `"cache"` — и не применял из него
`Set-Cookie`: выход зависал, старый `sid` оставался, и каждый следующий ответ
со SessionExpired висел так же (learning-services#866). Стирать в HTTP-кэше
нечего: страницы и API Frappe отдаёт с `no-store`, приватные файлы — этот
модуль. localStorage, IndexedDB и Cache Storage чистит фронтенд — при выходе,
по ответу SessionExpired и при запуске, если данные остались от другого
пользователя.
"""

import frappe


def заголовки_ответа(response=None, request=None) -> None:
	"""`after_request`: `Cache-Control: no-store` у `/private/files/`.

	`Why:` Frappe отдаёт их с `private,max-age=3600`, и браузер держит копию
	после выхода. Хук идёт до `process_response`, а тот ставит свой заголовок
	только при отсутствии.
	"""
	if response is None:
		return
	запрос = request or frappe.request
	if запрос is not None and запрос.path.startswith("/private/files/"):
		response.headers["Cache-Control"] = "no-store"
