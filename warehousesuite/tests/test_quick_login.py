"""PIN login: who may have one, who may change that, and that it never gets in anybody's way.

Setting, using and losing a PIN needs real sessions and cookies and is checked over HTTP.
"""

from types import SimpleNamespace
from unittest.mock import patch

import frappe

from warehousesuite.services import pow_quick_login as service
from warehousesuite.tests.utils import WMSTestCase


class TestQuickLogin(WMSTestCase):
	def setUp(self):
		super().setUp()
		self.set_wms(quick_login=1, pin_days=7, pin_idle_minutes=5)

	def member(self, name, *roles):
		user = self.make_user(name, roles=roles)
		self.make_profile(f"P{name}", user, [self.store], [self.shop])
		return user

	def test_floor_roles_only(self):
		self.assertTrue(service.eligible(self.floor))
		self.assertTrue(service.eligible(self.member("maker", "Stock User", "Manufacturing User")))
		for role in ("System Manager", "Accounts User", "HR User", "Stock Manager", "Sales User"):
			user = self.member(f"x{frappe.scrub(role)}", "Stock User", role)
			self.assertFalse(service.eligible(user), role)
			self.assertEqual(service.refused_roles(user), {role})
		self.assertFalse(service.eligible("Administrator"))
		self.assertFalse(service.eligible("Guest"))

	def test_profile_disabled_user_and_switch(self):
		self.assertFalse(service.eligible(self.outsider), "not on a profile")
		frappe.db.set_value("POW Profile", self.send_profile, "disabled", 1)
		self.assertFalse(service.eligible(self.floor))
		frappe.db.set_value("POW Profile", self.send_profile, "disabled", 0)
		frappe.db.set_value("User", self.floor, "enabled", 0)
		self.assertFalse(service.eligible(self.floor))
		frappe.db.set_value("User", self.floor, "enabled", 1)
		self.set_wms(quick_login=0)
		self.assertFalse(service.eligible(self.floor))
		self.assertIsNone(service.for_page())

	def test_a_role_can_be_added_but_not_an_office_role(self):
		user = self.member("seller", "Stock User", "Sales User")
		doc = frappe.get_doc("WMSuite Settings")
		doc.append("quick_login_roles", {"role": "Sales User"})
		doc.save()
		self.assertTrue(service.eligible(user))
		doc.append("quick_login_roles", {"role": "Accounts User"})
		with self.assertRaises(frappe.ValidationError):
			doc.save()

	def test_only_a_system_manager_changes_the_settings(self):
		frappe.set_user(self.floor)
		doc = frappe.get_doc("WMSuite Settings")
		doc.save()
		for change in ({"quick_login": 0}, {"pin_days": 90}, {"quick_login_roles": [{"role": "Sales User"}]}):
			doc = frappe.get_doc("WMSuite Settings")
			doc.update(change)
			with self.assertRaises(frappe.PermissionError):
				doc.save()

	def test_page_of_another_user(self):
		def call(page_user, session_user):
			with patch.object(frappe, "get_request_header", return_value=page_user):
				self.as_user(session_user, service.check_page_user)

		with self.assertRaises(service.OtherUser):
			call(self.floor.replace("@", "%40"), self.receiver)
		call(self.floor.replace("@", "%40"), self.floor)
		call(None, self.receiver)
		call(self.floor, "Guest")

	def test_only_a_password_login_counts(self):
		for path, cmd, expected in (
			("/api/method/login", None, True),
			("/", "login", True),
			("/api/method/warehousesuite.api.pow_quick_login.login", None, False),
			("/api/method/other_app.quick.login", None, False),
		):
			with (
				patch.object(frappe.local, "request", SimpleNamespace(path=path, cookies={}), create=True),
				patch.object(frappe.local, "form_dict", frappe._dict(cmd=cmd)),
			):
				self.assertEqual(service._is_password_login(), expected, path)

	def test_never_stops_a_login(self):
		with patch.object(service, "_is_password_login", side_effect=RuntimeError):
			service.after_login()
		with patch.object(service, "is_ready", return_value=False):
			self.assertIsNone(service.for_page())
			service.after_login()
