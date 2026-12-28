# Copyright (c) 2026, WarehouseSuite and contributors
# For license information, please see license.txt

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase


class TestWMSuiteSettings(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.settings = frappe.get_single("WMSuite Settings")
		self.orig_mode = getattr(self.settings, "sop_enforcement_mode", None) or "Off"
		self.orig_roles = [r.role for r in (getattr(self.settings, "sop_override_roles", None) or [])]

	def tearDown(self):
		frappe.set_user("Administrator")
		doc = frappe.get_single("WMSuite Settings")
		doc.sop_enforcement_mode = self.orig_mode
		doc.set("sop_override_roles", [{"role": r} for r in self.orig_roles])
		doc.save(ignore_permissions=True)

	def test_valid_sop_modes_and_override_roles(self):
		doc = frappe.get_single("WMSuite Settings")
		doc.sop_enforcement_mode = "Warn only"
		doc.set("sop_override_roles", [{"role": "Stock Manager"}])
		doc.save()

		fetched = doc.get_settings()
		self.assertEqual(fetched["sop_enforcement_mode"], "Warn only")

		doc.sop_enforcement_mode = "Block"
		doc.save()
		self.assertEqual(doc.get_settings()["sop_enforcement_mode"], "Block")

	def test_invalid_sop_mode_rejected(self):
		doc = frappe.get_single("WMSuite Settings")
		doc.sop_enforcement_mode = "InvalidMode"
		with self.assertRaises(frappe.ValidationError):
			doc.save()

	def test_invalid_override_role_rejected(self):
		doc = frappe.get_single("WMSuite Settings")
		doc.set("sop_override_roles", [{"role": "__NonExistentRole_XYZ__"}])
		with self.assertRaises(frappe.ValidationError):
			doc.save()

	def test_non_system_manager_cannot_modify_sop_controls(self):
		# Simulate a Stock User (non-System Manager) session without mutating site Users
		with patch("frappe.get_roles", return_value=["Stock User", "All", "Desk User"]):
			frappe.set_user("sop_stock_user@example.com")
			doc = frappe.get_single("WMSuite Settings")
			doc.sop_enforcement_mode = "Block"
			with self.assertRaises(frappe.PermissionError):
				doc.save(ignore_permissions=True)

			doc = frappe.get_single("WMSuite Settings")
			doc.set("sop_override_roles", [{"role": "Stock User"}])
			with self.assertRaises(frappe.PermissionError):
				doc.save(ignore_permissions=True)

			# Unrelated settings change by Stock User still works when SOP controls are untouched
			doc = frappe.get_single("WMSuite Settings")
			orig_max = doc.max_label_quantity
			doc.max_label_quantity = (orig_max or 100) + 1
			doc.save(ignore_permissions=True)
			doc.max_label_quantity = orig_max
			doc.save(ignore_permissions=True)

	def test_system_manager_can_modify_sop_controls(self):
		with patch("frappe.get_roles", return_value=["System Manager", "Stock User", "All"]):
			frappe.set_user("sop_sysmgr@example.com")
			doc = frappe.get_single("WMSuite Settings")
			doc.sop_enforcement_mode = "Warn only"
			doc.set("sop_override_roles", [{"role": "Stock Manager"}])
			doc.save(ignore_permissions=True)
			self.assertEqual(doc.sop_enforcement_mode, "Warn only")
