# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class AgentEntryCheckStrand(Document):
	"""Нить в итоге входной проверки: уровень, источник и заблуждения (learning-services#871)."""
