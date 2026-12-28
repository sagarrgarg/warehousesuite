# Copyright (c) 2026, Sagar Ratan Garg and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class POWGRN(Document):
	def validate(self):
		if self.is_new() or self.flags.from_app:
			return
		if self.purchase_receipt and frappe.db.get_value(
			"Purchase Receipt", self.purchase_receipt, "docstatus"
		):
			frappe.throw(_("The Purchase Receipt is no longer a draft, so this can not be changed."))
		before = self.get_doc_before_save()
		if before and {row.name for row in before.lines} != {row.name for row in self.lines}:
			frappe.throw(_("Lines can not be added or removed here."))
		from warehousesuite.services.pow_grn_service import apply_accounts_changes

		apply_accounts_changes(self, before)
