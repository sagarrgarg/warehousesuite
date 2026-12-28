# Copyright (c) 2026, Sagar Ratan Garg and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class POWDispatch(Document):
	def validate(self):
		if self.is_new() or not self.has_value_changed("rest"):
			return
		if self.delivery_note and frappe.db.get_value("Delivery Note", self.delivery_note, "docstatus") != 0:
			frappe.throw(_("The Delivery Note is no longer a draft, so this choice can not be changed."))
		from warehousesuite.services.pow_dispatch_service import plan_closed_qty

		plan_closed_qty(self)
