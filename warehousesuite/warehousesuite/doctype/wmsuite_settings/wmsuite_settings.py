# Copyright (c) 2025, WarehouseSuite and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

VALID_SOP_MODES = ("Off", "Warn only", "Block")


class WMSuiteSettings(Document):
	"""WMSuite Settings for warehouse management configuration"""

	def validate(self):
		"""Validate WMSuite Settings"""
		self.validate_value_difference()
		self.validate_sop_mode()
		self.validate_sop_settings_permission()
		self.validate_roles()
		self.validate_quick_login()
		self.validate_photo_reading()

	def validate_value_difference(self):
		"""Validate value difference settings"""
		if self.disallow_value_difference and self.max_value_difference < 0:
			frappe.throw(_("Maximum Value Difference cannot be negative"))

	def validate_sop_mode(self):
		"""Validate SOP enforcement mode selection"""
		mode = getattr(self, "sop_enforcement_mode", None) or "Off"
		if mode not in VALID_SOP_MODES:
			frappe.throw(_("Invalid SOP Enforcement Mode: {0}").format(mode))

	def validate_sop_settings_permission(self):
		"""Only Administrator or System Manager may modify SOP enforcement controls."""
		if frappe.flags.in_install or frappe.flags.in_migrate:
			return
		if not self.meta.has_field("sop_enforcement_mode"):
			return
		user = frappe.session.user
		if user == "Administrator" or "System Manager" in frappe.get_roles(user):
			return

		prev_mode = frappe.db.get_single_value("WMSuite Settings", "sop_enforcement_mode") or "Off"
		curr_mode = getattr(self, "sop_enforcement_mode", None) or "Off"
		prev_roles = sorted(
			frappe.get_all(
				"Has Role",
				filters={
					"parent": "WMSuite Settings",
					"parenttype": "WMSuite Settings",
					"parentfield": "sop_override_roles",
				},
				pluck="role",
			)
		)
		curr_roles = sorted(set(self._extract_roles(getattr(self, "sop_override_roles", None) or [])))

		if curr_mode != prev_mode or curr_roles != prev_roles:
			frappe.throw(
				_("Only System Manager can modify Stock Entry SOP enforcement settings."),
				frappe.PermissionError,
			)

		from warehousesuite.utils.pow_transit import is_transit_compulsory

		if bool(cint(self.auto_set_transit)) != is_transit_compulsory():
			frappe.throw(
				_("Only System Manager can change whether transfers must go through transit."),
				frappe.PermissionError,
			)

	def validate_quick_login(self):
		"""Who may log in with a PIN is decided by a System Manager only."""
		if not self.meta.has_field("quick_login"):
			return
		from warehousesuite.services.pow_quick_login import OFFICE_ROLES

		for field in ("pin_days", "pin_idle_minutes"):
			if cint(self.get(field)) < 0:
				frappe.throw(_("{0} can not be negative.").format(_(self.meta.get_label(field))))
		roles = self._extract_roles(self.get("quick_login_roles") or [])
		if refused := sorted(set(roles) & OFFICE_ROLES):
			frappe.throw(_("Users with the role {0} can not log in with a PIN.").format(", ".join(refused)))
		if frappe.flags.in_install or frappe.flags.in_migrate:
			return
		if frappe.session.user == "Administrator" or "System Manager" in frappe.get_roles():
			return
		before = self.get_doc_before_save() or frappe.get_doc(self.doctype)
		same = all(
			cint(self.get(field)) == cint(before.get(field))
			for field in ("quick_login", "pin_days", "pin_idle_minutes")
		) and sorted(roles) == sorted(self._extract_roles(before.get("quick_login_roles") or []))
		if not same:
			frappe.throw(_("Only System Manager can change the PIN login."), frappe.PermissionError)

	def validate_photo_reading(self):
		"""It costs money and sends photos out, so a System Manager decides."""
		if not self.meta.has_field("photo_reading") or frappe.flags.in_install or frappe.flags.in_migrate:
			return
		if frappe.session.user != "Administrator" and "System Manager" not in frappe.get_roles():
			before = self.get_doc_before_save() or frappe.get_doc(self.doctype)
			if cint(self.photo_reading) != cint(before.photo_reading) or (self.photo_model or "") != (
				before.photo_model or ""
			):
				frappe.throw(_("Only System Manager can change photo reading."), frappe.PermissionError)
		if cint(self.photo_reading):
			from warehousesuite.services.pow_photo_reading import check_settings

			check_settings(self)

	def validate_roles(self):
		"""Validate role settings"""
		for fieldname in ("override_roles", "sop_override_roles"):
			roles_val = getattr(self, fieldname, None)
			if not roles_val:
				continue
			for role in self._extract_roles(roles_val):
				if not frappe.db.exists("Role", role):
					frappe.throw(_("Role '{0}' does not exist").format(role))

	def _extract_roles(self, roles_data):
		"""Extract role names from roles data (handles both string and Table MultiSelect formats)"""
		if isinstance(roles_data, str):
			return [role.strip() for role in roles_data.split(",") if role.strip()]
		else:
			return [item.role for item in roles_data if hasattr(item, "role") and item.role]

	@frappe.whitelist()
	def get_settings(self):
		"""Get WMSuite settings as dictionary"""
		from warehousesuite.utils.pow_transit import is_transit_compulsory

		return {
			"auto_set_transit": 1 if is_transit_compulsory() else 0,
			"enable_warehouse_filtering": getattr(self, "enable_warehouse_filtering", 1),
			"disallow_value_difference": getattr(self, "disallow_value_difference", 1),
			"max_value_difference": getattr(self, "max_value_difference", 0),
			"override_roles": getattr(self, "override_roles", ""),
			"sop_enforcement_mode": getattr(self, "sop_enforcement_mode", None) or "Off",
			"enable_barcode_scanning": getattr(self, "enable_barcode_scanning", 1),
			"auto_refresh_interval": getattr(self, "auto_refresh_interval", 30),
			"max_label_quantity": getattr(self, "max_label_quantity", 100),
			"company_email": getattr(self, "company_email", ""),
			"customer_care_number": getattr(self, "customer_care_number", ""),
			"company_website": getattr(self, "company_website", ""),
		}

	@frappe.whitelist()
	def check_value_difference_allowed(self, user_roles):
		"""Check if user can bypass value difference restrictions"""
		if not getattr(self, "disallow_value_difference", 1):
			return True

		override_roles = getattr(self, "override_roles", "")
		if not override_roles:
			return False

		override_roles_list = self._extract_roles(override_roles)
		user_roles_list = [role.strip() for role in user_roles.split(",")]

		return any(role in override_roles_list for role in user_roles_list)

	@frappe.whitelist()
	def check_submission_permission(self, user_roles):
		"""Check if user has submission permission"""
		return True


@frappe.whitelist()
def get_wmsuite_settings():
	"""Get WMSuite settings for frontend use"""
	if not frappe.db.exists("WMSuite Settings"):
		return {}

	settings = frappe.get_single("WMSuite Settings")
	return settings.get_settings()


@frappe.whitelist()
def get_active_pow_notifications(pow_profile=None, for_so_tracker=0):
	"""Get active notifications for the POW dashboard.

	Filters by:
	- pow_enabled = 1
	- Current time within pow_from_time / pow_to_time (if set)
	- pow_show_all_profiles = 1 OR pow_profile in pow_profiles list

	Returns list of message strings.
	"""
	from frappe.utils import get_time, nowtime

	if not frappe.db.exists("WMSuite Settings"):
		return []

	settings = frappe.get_single("WMSuite Settings")
	notifications = getattr(settings, "pow_notifications", None) or []

	if not notifications:
		return []

	now = get_time(nowtime())
	result = []

	for row in notifications:
		if not row.pow_enabled:
			continue

		if not row.pow_message:
			continue

		# SO Tracker vs POW filter
		if int(for_so_tracker or 0) == 1:
			if not getattr(row, "show_in_so_tracker", 0):
				continue

		# Time filter
		if row.pow_from_time and get_time(row.pow_from_time) > now:
			continue
		if row.pow_to_time and get_time(row.pow_to_time) < now:
			continue

		# Profile filter
		if not row.pow_show_all_profiles and pow_profile:
			profile_names = [p.pow_profile for p in (row.pow_profiles or [])]
			if pow_profile not in profile_names:
				continue

		display_sec = min(max(int(row.pow_display_seconds or 5), 1), 10)
		result.append(
			{
				"message": row.pow_message,
				"criticality": row.pow_criticality or "Low",
				"display_seconds": display_sec,
			}
		)

	return result
