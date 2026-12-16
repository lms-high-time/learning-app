# Copyright (c) 2026, NikoMusaev and Contributors
# See license.txt

"""Правки ученика с прошлого чтения агента — `changed_by_learner`
(learning-services#967).

Что отметить и что сказать агенту, проверяет без базы
`agent_learning/artifacts/test_tables.py` (`TestПравкиУченика`); здесь —
проводка: чей отсчёт двигает чтение, кому видны правки, что хранит документ.
"""

import json
from unittest.mock import patch

import frappe
from frappe.model.document import Document

from lms_frappe_app.agent_learning.oauth_client import агент_запроса
from lms_frappe_app.api import student
from lms_frappe_app.api.test_artifact_news import ДОКУМЕНТ, ЗапросыДокумента

CLAUDE = "https://claude.ai/api/mcp/auth_callback"
CHATGPT = "https://chatgpt.com/connector_platform_oauth_redirect"


class IntegrationTestArtifactLearnerEdits(ЗапросыДокумента):
	def setUp(self):
		super().setUp()
		self.claude = self._токен(CLAUDE)
		self.chatgpt = self._токен(CHATGPT)

	def правки(self, токен: str):
		"""Что документ говорит агенту с этим токеном; ключа нет — `None`."""
		self.запрос(f"Bearer {токен}")
		return self.документ().get("changed_by_learner")

	def поля(self) -> tuple[dict, dict]:
		сырые = frappe.db.get_value(
			"Agent Student Artifact",
			{"student": self.ученик, "artifact": ДОКУМЕНТ},
			["learner_cells", "agent_reads"],
		)
		return tuple(json.loads(з or "{}") for з in сырые)

	def test_у_каждого_агента_свой_отсчёт(self):
		self.запрос(f"Bearer {self.claude}")
		self.записать("agreements", rows=[{"topic": "Ретро", "owner": "Олег"}, {"topic": "Созвоны"}])
		self.assertIsNone(self.правки(self.chatgpt), "первое чтение: сравнивать не с чем")

		self.сайтом()
		self.записать("agreements", rows=[{"id": "A1", "owner": "Марина"}])
		self.записать("agreements", delete_rows=["A2"])
		правки = [
			{"key": "agreements", "row": "A1", "columns": ["owner"]},
			{"key": "agreements", "row": "A2", "deleted": True},
		]
		self.assertEqual(
			self.правки(self.claude), правки, "отсчёт — с первой записи: документа до неё не было"
		)
		self.assertIsNone(self.правки(self.claude), "уже сказано")
		# Переподключение — новый клиент того же агента — отсчёт не сбрасывает.
		self.assertIsNone(self.правки(self._токен(CLAUDE)))
		self.assertEqual(self.правки(self.chatgpt), правки, "чтение Claude не съело правки у ChatGPT")
		self.assertEqual(self.поля()[0], {}, "увиденное всеми агентами не хранится")

		self.сайтом()
		self.записать("how_we_decide", fields={"method": "Согласие"})
		self.assertEqual(
			self.правки(self.claude), [{"key": "how_we_decide", "row": None, "columns": ["method"]}]
		)

	def test_незнакомые_агенты_считаются_порознь(self):
		другой = self._токен()
		self.агентом()
		self.записать("agreements", rows=[{"topic": "Ретро"}])
		self.assertIsNone(self.правки(другой))
		self.сайтом()
		self.записать("agreements", rows=[{"id": "A1", "topic": "Демо"}])
		правка = [{"key": "agreements", "row": "A1", "columns": ["topic"]}]
		self.assertEqual(self.правки(self.токен), правка)
		self.assertEqual(self.правки(другой), правка)

	def test_правку_переписал_агент(self):
		self.запрос(f"Bearer {self.claude}")
		self.записать("agreements", rows=[{"topic": "Ретро"}])
		self.сайтом()
		self.записать("agreements", rows=[{"id": "A1", "topic": "Демо", "owner": "Марина"}])
		self.запрос(f"Bearer {self.claude}")
		self.записать("agreements", rows=[{"id": "A1", "topic": "Итог"}])
		self.assertEqual(
			self.правки(self.claude),
			[{"key": "agreements", "row": "A1", "columns": ["owner"]}],
			"запись агента отсчёт не двигает: об остальных правках он ещё не знает",
		)

	def test_сайту_и_перечню_не_говорится(self):
		self.сайтом()
		self.записать("agreements", rows=[{"topic": "Ретро"}])
		self.assertEqual(self.поля(), ({}, {}), "агента ещё не было — отмечать не для кого")
		self.assertNotIn("changed_by_learner", self.документ())
		self.assertIsNone(агент_запроса())
		self.assertEqual(self.поля(), ({}, {}), "чтение сайта отсчёта не заводит")
		self.агентом()
		self.assertNotIn("changed_by_learner", self.перечень())
		self.assertEqual(self.поля()[1], {}, "перечень — не чтение документа")
		self.вне_запроса()
		self.assertIsNone(агент_запроса())

	def test_чтение_не_меняет_документ_и_не_видно_мимо_метода(self):
		"""Чтение агента не двигает `modified` и `version`, не шлёт события;
		отметки — поля уровня 1 и в журнал `Version` не попадают."""
		сохранить = Document.save

		def с_версией(документ, *args, **kwargs):
			return сохранить(документ, *args, **{**kwargs, "ignore_version": False})

		with patch.object(Document, "save", с_версией):
			self.агентом()
			self.записать("agreements", rows=[{"topic": "Ретро"}])
			self.сайтом()
			self.записать("agreements", rows=[{"id": "A1", "topic": "Демо"}])
			до = self.документ()
			self.агентом()
			with patch("frappe.publish_realtime") as publish:
				self.assertTrue(self.документ()["changed_by_learner"])
			self.assertFalse(
				[в for в in publish.call_args_list if в.kwargs.get("event") == "artifact_updated"]
			)
			self.сайтом()
			после = self.документ()
			self.assertEqual((после["modified"], после["version"]), (до["modified"], до["version"]))
			self.записать("agreements", rows=[{"id": "A1", "topic": "Итог"}])
		имя = frappe.db.get_value("Agent Student Artifact", {"student": self.ученик, "artifact": ДОКУМЕНТ})
		документ = frappe.get_doc("Agent Student Artifact", имя)
		self.assertTrue(документ.learner_cells and документ.agent_reads)
		документ.apply_fieldlevel_read_permissions()
		self.assertEqual((документ.get("learner_cells"), документ.get("agent_reads")), (None, None))
		frappe.set_user("Administrator")
		журнал = frappe.get_all(
			"Version", filters={"ref_doctype": "Agent Student Artifact", "docname": имя}, pluck="data"
		)
		self.assertTrue(журнал)
		self.assertFalse([з for з in журнал if "learner_cells" in з or "agent_reads" in з], журнал)
