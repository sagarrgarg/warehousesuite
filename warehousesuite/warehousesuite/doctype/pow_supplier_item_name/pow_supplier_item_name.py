# Copyright (c) 2026, Sagar Ratan Garg and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from warehousesuite.services.pow_item_matching import name_key


class POWSupplierItemName(Document):
	def validate(self):
		self.name_key = name_key(self.bill_name)
		if not self.name_key:
			frappe.throw(_("The name on the bill has no letters or digits."))
		if flt(self.factor) <= 0:
			self.factor = 1
		if frappe.db.exists(
			"POW Supplier Item Name",
			{
				"supplier": self.supplier,
				"name_key": self.name_key,
				"item_code": self.item_code,
				"name": ["!=", self.name],
			},
		):
			frappe.throw(_("This name is already known for {0}.").format(self.item_code))
