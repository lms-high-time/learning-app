# Copyright (c) 2026, NikoMusaev and Contributors
# See license.txt

"""Данные сайта в браузере: приватные файлы, конец сессии (learning-services#688, #866)."""

import frappe
from frappe.tests import IntegrationTestCase, UnitTestCase
from frappe.utils import set_request
from werkzeug.wrappers import Response

from lms_frappe_app.browser_data import заголовки_ответа
from lms_frappe_app.tests.sample_data import создать_ученика


class _ЗапросНаВремя:
	ИМЕНА = ("request", "cookie_manager", "login_manager")

	def setUp(self):
		super().setUp()
		self.прежнее = {имя: getattr(frappe.local, имя, None) for имя in self.ИМЕНА}
		self.addCleanup(frappe.local.response.pop, "session_expired", None)

	def tearDown(self):
		frappe.set_user("Administrator")
		for имя, значение in self.прежнее.items():
			setattr(frappe.local, имя, значение)
		super().tearDown()


class UnitTestBrowserData(_ЗапросНаВремя, UnitTestCase):
	def test_приватные_файлы_не_кэшируются(self):
		"""`no-store` вместо `private,max-age=3600` Frappe; прочие ответы — как были."""
		случаи = {
			"/private/files/homework.pdf": "no-store",
			"/files/logo.png": "public,max-age=60",
			"/lms/courses": "public,max-age=60",
		}
		for путь, итог in случаи.items():
			with self.subTest(путь):
				set_request(path=путь)
				ответ = Response()
				ответ.headers["Cache-Control"] = "public,max-age=60"

				заголовки_ответа(ответ, frappe.request)

				self.assertEqual(ответ.headers["Cache-Control"], итог)

	def test_хук_подключён(self):
		self.assertIn("lms_frappe_app.browser_data.заголовки_ответа", frappe.get_hooks("after_request"))


class IntegrationTestSessionEndHeaders(_ЗапросНаВремя, IntegrationTestCase):
	"""Конец сессии без `Clear-Site-Data`: Chrome на Android держал такой ответ
	бесконечно и не применял из него `Set-Cookie` — выход зависал, старый `sid`
	оставался (learning-services#866)."""

	def test_выход_без_clear_site_data(self):
		from frappe.auth import CookieManager, LoginManager

		пользователь = создать_ученика(f"logout-data-{frappe.generate_hash(length=8)}@example.com")
		set_request(method="POST", path="/api/method/logout")
		frappe.local.cookie_manager = CookieManager()
		frappe.local.login_manager = LoginManager()
		frappe.local.login_manager.login_as(пользователь)
		ответ = Response()

		frappe.local.login_manager.logout()
		заголовки_ответа(ответ, frappe.request)

		self.assertNotIn("Clear-Site-Data", ответ.headers)

	def test_пришедший_sid_без_сессии_без_clear_site_data(self):
		"""Сессию удалили (выход, срок, другое устройство), а браузер пришёл с её `sid`."""
		from frappe.auth import CookieManager
		from frappe.sessions import Session

		set_request(path="/lms/courses", headers={"Cookie": "sid=deleted-session-sid"})
		frappe.local.cookie_manager = CookieManager()
		frappe.local.response.pop("session_expired", None)
		Session(user=None, resume=True)
		ответ = Response()

		заголовки_ответа(ответ, frappe.request)

		self.assertTrue(frappe.local.response.get("session_expired"))
		self.assertNotIn("Clear-Site-Data", ответ.headers)
