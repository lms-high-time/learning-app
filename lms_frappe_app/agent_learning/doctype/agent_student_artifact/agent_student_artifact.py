# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document

from lms_frappe_app.agent_learning.doctype.agent_course_artifact.agent_course_artifact import (
	нормализовать_ключ,
)


class AgentStudentArtifact(Document):
	"""Документ ученика по схеме курса: строки и поля разделов по ключам.

	Экземпляр один на «ученик + курс + артефакт + пространство» — это держит
	уникальный индекс в базе (`install.обеспечить_индекс_артефактов`).
	Заводится при первом заполнении: пустых документов у платформы хватает и
	без этого.

	Данные хранятся по ключам разделов и колонок, а не по позиции: правка
	схемы не рушит написанного учеником. Убранный из схемы раздел остаётся
	здесь и не показывается; вернётся в схему — вернутся и данные.
	"""

	#: Поля, которые сохранение документа не пишет: их ставит только
	#: `frappe.db.set_value` (`artifacts.write`, `artifacts.document`).
	ПОЛЯ_МИМО_СОХРАНЕНИЯ = ("agent_cells", "seen_at", "learner_cells", "agent_reads")

	def validate(self):
		self.artifact = нормализовать_ключ(self.artifact)
		if not self.artifact:
			frappe.throw(frappe._("Ключ артефакта обязателен"), frappe.ValidationError)
		# Что записал агент, что поправил ученик и кто когда это прочитал,
		# сохранение берёт из базы, а не из документа в памяти. `Why:` `seen_at` пишется без
		# `modified`, и документ, прочитанный до просмотра (форма Desk), прошёл
		# бы проверку свежести и вернул бы прежние отметки — и записал бы их в
		# журнал `Version`, который видят все читатели документа
		# (learning-services#953). `_doc_before_save` Frappe читает из базы
		# под блокировкой строки перед `validate`, лишнего запроса нет.
		if прежний := self.get_doc_before_save():
			for поле in self.ПОЛЯ_МИМО_СОХРАНЕНИЯ:
				self.set(поле, прежний.get(поле))

	def on_update(self):
		# Открытая страница документа перечитывает его сама, когда в него
		# пишет агент — из чата или по MCP (learning-services#348). Событие —
		# только ученику и только после коммита: страница, получившая его
		# раньше, прочла бы старые данные.
		#
		# `source` — кто записал: `agent` — агент по OAuth-токену ученика,
		# `site` — любая другая запись: страница, Desk, а также запись вне
		# HTTP-запроса (консоль, патч). Ставит его запись документа
		# (`artifacts.write.записать_блок`) флагом `artifact_source`. `Why:`
		# без него страница угадывала автора и показывала «Агент дописал» на
		# запись того же ученика из другой вкладки (learning-services#953).
		# Ключ есть всегда, а не только у записи из запроса: странице нужно
		# одно — агент или нет, и запись вне запроса агентом не бывает.
		frappe.publish_realtime(
			event="artifact_updated",
			user=self.student,
			message={
				"course": self.course,
				"artifact": self.artifact,
				"organization": self.organization,
				"source": self.flags.get("artifact_source") or "site",
			},
			after_commit=True,
		)
