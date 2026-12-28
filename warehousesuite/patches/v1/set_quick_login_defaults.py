import frappe


def execute():
	"""A new field of a settings page starts empty on a site that has saved it before."""
	for field, value in (("pin_days", 7), ("pin_idle_minutes", 5)):
		if not frappe.db.exists("Singles", {"doctype": "WMSuite Settings", "field": field}):
			frappe.db.set_single_value("WMSuite Settings", field, value)
