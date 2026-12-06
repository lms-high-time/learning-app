# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime


class AgentEntryCheck(Document):
	"""Итог входной проверки ученика по курсу (learning-services#871): по строке на нить —
	уровень, откуда он известен, заблуждения.

	Итог один на «ученик + курс» — держит уникальный индекс
	(`install.обеспечить_индекс_проверок`); у архивных записей ученик NULL, и
	индекс они не занимают. Записанный итог не изменяется. Читают
	администраторы платформы; удаления нет ни у кого в правах — записи ученика
	стирает удаление пользователя (`user_data_fields`).
	"""

	def before_insert(self):
		self.recorded_at = self.recorded_at or now_datetime()

	def before_save(self):
		if self.get_doc_before_save():
			frappe.throw(frappe._("Итог входной проверки не изменяется"), frappe.ValidationError)
