# Copyright (c) 2026, NikoMusaev and Contributors
# See license.txt

"""«Новое от агента» в документе курса (learning-services#953).

Что запись меняет в отметках и что видит страница, проверяет без базы
`agent_learning/artifacts/test_tables.py` (`TestИзменённыеКлетки`,
`TestНовоеОтАгента`); здесь — проводка: кого сервер считает агентом, отметки
у записи, `new_since_visit` у `artifact` и `get_my_progress`, `artifact_seen`
и автор в событии `artifact_updated`.

Запрос собирается настоящей проверкой входа Frappe (`frappe.auth.validate_auth`)
поверх сессии ученика из куки: признак агента — сессия, поднятая токеном, и
проверять его без этой проверки значило бы проверять подделку.
"""

import json
from unittest.mock import patch

import frappe
from frappe.auth import validate_auth
from frappe.model.document import Document
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime, set_request

from lms_frappe_app.api import student
from lms_frappe_app.api.student import ПРОСМОТР_НА_САЙТЕ
from lms_frappe_app.tests.sample_data import зачислить, раздел, создать_урок, создать_ученика, схема_документа

ЖУРНАЛ = раздел("agreements", "Договорённости", "many", ["topic", "decision", "owner"])
ПРАВИЛА = раздел("how_we_decide", "Как мы решаем", "one", ["method"])
ДОКУМЕНТ = "agreements_log"


class IntegrationTestArtifactNews(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(setattr, frappe.local, "request", getattr(frappe.local, "request", None))
		суффикс = frappe.generate_hash(length=6)
		self.ученик = создать_ученика(f"news-{суффикс}@example.com")
		self.курс = зачислить(self.ученик, создать_урок(f"Урок {суффикс}"))
		схема_документа(self.курс, ДОКУМЕНТ, "Журнал договорённостей", [ЖУРНАЛ, ПРАВИЛА])
		self.токен = self._токен()
		frappe.set_user(self.ученик)

	def _токен(self) -> str:
		клиент = (
			frappe.get_doc(
				{
					"doctype": "OAuth Client",
					"app_name": "Агент",
					"redirect_uris": "https://agent.example.com/cb",
					"default_redirect_uri": "https://agent.example.com/cb",
					"grant_type": "Authorization Code",
					"response_type": "Code",
					"scopes": "all",
				}
			)
			.insert(ignore_permissions=True)
			.name
		)
		return (
			frappe.get_doc(
				{
					"doctype": "OAuth Bearer Token",
					"client": клиент,
					"user": self.ученик,
					"scopes": "all",
					"access_token": frappe.generate_hash(length=30),
					"refresh_token": frappe.generate_hash(length=30),
					"expires_in": 3600,
					"expiration_time": add_to_date(now_datetime(), hours=1),
				}
			)
			.insert(ignore_permissions=True)
			.name
		)

	# --- запросы ---

	def запрос(self, заголовок: str | None = None) -> None:
		"""Запрос сессией ученика из куки и, если задан, с заголовком
		`Authorization` — через проверку входа Frappe."""
		frappe.set_user(self.ученик)
		frappe.local.session.sid = frappe.generate_hash(length=20)
		set_request(
			path="/api/method/x", method="POST", headers={"Authorization": заголовок} if заголовок else {}
		)
		validate_auth()

	def агентом(self) -> None:
		self.запрос(f"Bearer {self.токен}")

	def сайтом(self) -> None:
		self.запрос()

	def вне_запроса(self) -> None:
		frappe.local.request = None
		frappe.set_user(self.ученик)

	# --- данные ---

	def записать(self, ключ: str, **параметры) -> dict:
		ответ = student.update_artifact(self.курс, ДОКУМЕНТ, ключ, **параметры)
		self.assertTrue(ответ["ok"], ответ)
		return ответ["data"]

	def отметки(self) -> dict:
		сырые = frappe.db.get_value(
			"Agent Student Artifact", {"student": self.ученик, "artifact": ДОКУМЕНТ}, "agent_cells"
		)
		return json.loads(сырые or "{}")

	def документ(self) -> dict:
		return student.artifact(self.курс, ДОКУМЕНТ)["data"]

	def перечень(self) -> dict:
		return student.artifact(self.курс)["data"]["artifacts"][0]

	# --- тесты ---

	def test_агент_только_по_живому_токену(self):
		"""Отметку и `source: agent` ставит только запись по токену, поднявшему
		сессию: кука с мусорным или отозванным токеном — сайт, вне запроса
		отметок нет. `new_since_visit` агенту не отдаётся."""
		отозванный = self._токен()
		frappe.db.set_value("OAuth Bearer Token", отозванный, "status", "Revoked")
		for что, войти, агент in (
			("живой токен", self.агентом, True),
			("кука и мусорный Bearer", lambda: self.запрос("Bearer x"), False),
			("кука и отозванный токен", lambda: self.запрос(f"Bearer {отозванный}"), False),
			("кука без заголовка", self.сайтом, False),
			("вне запроса", self.вне_запроса, False),
		):
			with self.subTest(что):
				войти()
				with patch("frappe.publish_realtime") as publish:
					[строка] = self.записать("agreements", rows=[{"topic": что}])["created"]
				self.assertEqual(f"agreements|{строка}|topic" in self.отметки(), агент)
				[событие] = [в for в in publish.call_args_list if в.kwargs.get("event") == "artifact_updated"]
				self.assertEqual(событие.kwargs["message"]["source"], "agent" if агент else "site")
				документ, перечень = self.документ(), self.перечень()
				self.assertEqual("new_since_visit" in документ, not агент)
				self.assertEqual("new_since_visit" in перечень, not агент)

	def test_сайт_удаление_и_очистка_снимают_отметки(self):
		self.агентом()
		self.записать("agreements", rows=[{"topic": "Ретро", "decision": "Да"}, {"topic": "Созвоны"}])
		self.записать("how_we_decide", fields={"method": "Согласие"})
		self.assertEqual(
			set(self.отметки()),
			{"agreements|A1|topic", "agreements|A1|decision", "agreements|A2|topic", "how_we_decide||method"},
		)

		self.сайтом()
		self.записать("agreements", rows=[{"id": "A1", "topic": "Демо"}])
		self.записать("agreements", delete_rows=["A2"])
		self.assertEqual(set(self.отметки()), {"agreements|A1|decision", "how_we_decide||method"})

		# Очистка снимает отметки раздела, кто бы ни очищал.
		self.агентом()
		self.записать("how_we_decide", clear=True)
		self.assertEqual(set(self.отметки()), {"agreements|A1|decision"})

	def test_что_писал_агент_не_видно_мимо_методов(self):
		"""Отметки и время просмотра — поля уровня 1: прямое чтение записи их не
		отдаёт (так же — руководителю), и в журнал `Version`, который Frappe
		отдаёт с формой (`docinfo.versions`), они не попадают."""
		сохранить = Document.save

		def с_версией(документ, *args, **kwargs):
			# В тестах Frappe версий не пишет (`ignore_version` — `frappe.in_test`).
			return сохранить(документ, *args, **{**kwargs, "ignore_version": False})

		with patch.object(Document, "save", с_версией):
			self.агентом()
			self.записать("agreements", rows=[{"topic": "Ретро"}])
			self.записать("agreements", rows=[{"id": "A1", "topic": "Демо"}])
			self.сайтом()
			student.artifact_seen(self.курс, ДОКУМЕНТ)
			self.агентом()
			self.записать("agreements", rows=[{"id": "A1", "decision": "Да"}])
		имя = frappe.db.get_value("Agent Student Artifact", {"student": self.ученик, "artifact": ДОКУМЕНТ})

		документ = frappe.get_doc("Agent Student Artifact", имя)
		документ.check_permission("read")
		документ.apply_fieldlevel_read_permissions()
		self.assertEqual((документ.get("agent_cells"), документ.get("seen_at")), (None, None))
		frappe.set_user("Administrator")
		журнал = frappe.get_all(
			"Version", filters={"ref_doctype": "Agent Student Artifact", "docname": имя}, pluck="data"
		)
		self.assertEqual(len(журнал), 2, "две правки после создания")
		self.assertFalse([з for з in журнал if "agent_cells" in з or "seen_at" in з], журнал)

		# Документ, прочитанный до просмотра (форма Desk), сохраняется без
		# прежних отметок: `seen_at` пишется мимо `modified`, и проверка
		# свежести такое сохранение не остановила бы.
		устаревший = frappe.get_doc("Agent Student Artifact", имя)
		просмотрено = now_datetime()
		frappe.db.set_value(
			"Agent Student Artifact",
			имя,
			{"seen_at": просмотрено, "agent_cells": "{}"},
			update_modified=False,
		)
		устаревший.save(ignore_permissions=True)
		self.assertEqual(
			frappe.db.get_value("Agent Student Artifact", имя, ["seen_at", "agent_cells"]),
			(просмотрено, "{}"),
		)

	def test_новое_с_прошлого_просмотра(self):
		"""`new_since_visit` — клетки, записанные агентом после просмотра;
		`artifact_seen` двигает просмотр, не трогая `modified`, `version` и
		события."""
		self.агентом()
		self.записать("agreements", rows=[{"topic": "Ретро", "decision": "Да"}])
		self.записать("how_we_decide", fields={"method": "Согласие"})

		self.сайтом()
		self.assertEqual(
			self.документ()["new_since_visit"],
			[
				{"block": "agreements", "row": "A1", "column": "topic"},
				{"block": "agreements", "row": "A1", "column": "decision"},
				{"block": "how_we_decide", "row": None, "column": "method"},
			],
		)
		self.assertEqual(self.перечень()["new_since_visit"], 3)
		курс = next(к for к in student.get_my_progress()["data"]["courses"] if к["id"] == self.курс)
		self.assertEqual(курс["documents"], [self.перечень()])

		до = self.документ()
		with patch("frappe.publish_realtime") as publish:
			ответ = student.artifact_seen(self.курс, ДОКУМЕНТ)
		self.assertTrue(ответ["ok"], ответ)
		self.assertEqual(
			{к: ответ["data"][к] for к in ("course", "artifact", "space")},
			{"course": self.курс, "artifact": ДОКУМЕНТ, "space": "personal"},
		)
		self.assertIsNotNone(ответ["data"]["seen_at"])
		self.assertFalse([в for в in publish.call_args_list if в.kwargs.get("event") == "artifact_updated"])
		после = self.документ()
		self.assertEqual((после["modified"], после["version"]), (до["modified"], до["version"]))
		self.assertEqual((после["new_since_visit"], self.перечень()["new_since_visit"]), ([], 0))
		self.assertEqual(self.отметки(), {}, "просмотренные отметки подрезаны")

		# Страница показала документ, агент дописал ещё, ученик нажал «Отметить
		# просмотренными»: просмотрено показанное, дописанное после — новое.
		self.агентом()
		self.записать("agreements", rows=[{"id": "A1", "owner": "Маша"}])
		self.сайтом()
		показан = self.документ()
		self.assertEqual(
			показан["new_since_visit"], [{"block": "agreements", "row": "A1", "column": "owner"}]
		)
		self.агентом()
		self.записать("agreements", rows=[{"id": "A1", "decision": "Нет"}])
		self.сайтом()
		повтор = student.artifact_seen(self.курс, ДОКУМЕНТ, modified=показан["modified"])
		self.assertEqual(повтор["data"]["seen_at"], показан["modified"], повтор)
		self.assertEqual(
			self.документ()["new_since_visit"], [{"block": "agreements", "row": "A1", "column": "decision"}]
		)
		# Более старый показанный документ время просмотра назад не двигает.
		старый = student.artifact_seen(self.курс, ДОКУМЕНТ, modified=до["modified"])
		self.assertEqual(старый["data"]["seen_at"], показан["modified"], старый)

	def test_просмотр_только_сайтом_и_со_своим_курсом(self):
		with self.subTest("документа ещё нет — ничего не заводится"):
			self.сайтом()
			ответ = student.artifact_seen(self.курс, ДОКУМЕНТ)
			self.assertIsNone(ответ["data"]["seen_at"], ответ)
			self.assertFalse(frappe.db.exists("Agent Student Artifact", {"student": self.ученик}))
		чужой = self._чужой_курс()
		for что, войти, параметры, код in (
			("по токену агента", self.агентом, {}, ПРОСМОТР_НА_САЙТЕ),
			("с мусорным заголовком", lambda: self.запрос("Bearer x"), {}, ПРОСМОТР_НА_САЙТЕ),
			("нет такого документа", self.сайтом, {"artifact": "nope"}, "artifact_not_found"),
			("показанное не время", self.сайтом, {"modified": "вчера"}, "artifact_invalid_value"),
			("чужой курс", self.сайтом, {"course": чужой}, "not_enrolled"),
		):
			with self.subTest(что):
				войти()
				ответ = student.artifact_seen(**{"course": self.курс, "artifact": ДОКУМЕНТ, **параметры})
				self.assertEqual(ответ.get("error", {}).get("code"), код, ответ)

	def _чужой_курс(self) -> str:
		frappe.set_user("Administrator")
		другой = создать_ученика(f"news-other-{frappe.generate_hash(length=6)}@example.com")
		курс = зачислить(другой, создать_урок(f"Чужой урок {frappe.generate_hash(length=6)}"))
		frappe.set_user(self.ученик)
		return курс
