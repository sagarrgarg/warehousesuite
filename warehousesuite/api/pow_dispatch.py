"""Dispatch endpoints of the /pow app. Every call checks the POW Profile; none returns a rate."""

import frappe
from frappe import _

from warehousesuite.services import pow_dispatch_service as service
from warehousesuite.services import pow_photo_reading
from warehousesuite.utils.pow_requests import run_once
from warehousesuite.utils.pow_warehouse_scope import (
	assert_warehouses_in_scope,
	validate_pow_profile_access,
)

_OPERATION = "delivery_note"
_MAX_EXTRAS = 200


def _access(pow_profile):
	profile, allowed = validate_pow_profile_access(pow_profile, scope="source", operation=_OPERATION)
	if not service.is_ready():
		frappe.throw(_("Dispatch is not set up on this site yet. It needs an update (migrate)."))
	return profile, allowed


@frappe.whitelist()
def get_dispatch_orders(pow_profile):
	"""Orders with something to load from the profile's warehouses, and the last loadings."""
	profile, allowed = _access(pow_profile)
	return {
		"orders": service.get_open_orders(profile.company, allowed),
		"recent": service.list_recent(profile),
	}


@frappe.whitelist()
def get_dispatch_order(pow_profile, sales_order):
	"""The lines of one order that are still to be loaded."""
	profile, allowed = _access(pow_profile)
	_assert_order(profile, sales_order)
	so, lines = service.get_order_lines(sales_order, allowed)
	return {
		"sales_order": so.name,
		"customer": so.customer,
		"customer_name": so.customer_name,
		"transaction_date": str(so.transaction_date),
		"status": so.status,
		"lines": lines,
		"rest_default": service.default_rest(),
		"photo_reading": pow_photo_reading.is_on(),
	}


@frappe.whitelist()
def get_dispatch_items(pow_profile):
	"""Items for 'Change item' and 'Extra item'."""
	_profile, allowed = _access(pow_profile)
	return service.get_items(allowed)


@frappe.whitelist(methods=["POST"])
def create_dispatch(
	pow_profile,
	sales_order,
	lines,
	extras=None,
	rest=None,
	warehouse=None,
	vehicle_no=None,
	driver_name=None,
	lr_no=None,
	request_id=None,
):
	"""Save the loading as a draft Delivery Note. ``status`` is success or changed."""
	profile, allowed = _access(pow_profile)
	_assert_order(profile, sales_order)
	if warehouse:
		assert_warehouses_in_scope([warehouse], allowed, label="Warehouse")
	lines = frappe.parse_json(lines) or []
	extras = frappe.parse_json(extras) if extras else []
	if len(extras) > _MAX_EXTRAS:
		frappe.throw(_("Too many extra items."))

	return run_once(
		request_id,
		lambda: service.create_dispatch(
			profile,
			sales_order,
			lines,
			extras,
			allowed,
			rest=rest,
			warehouse=warehouse,
			details={"vehicle_no": vehicle_no, "driver_name": driver_name, "lr_no": lr_no},
		),
	)


def _assert_order(profile, sales_order):
	if (
		frappe.db.get_value("Sales Order", {"name": str(sales_order), "docstatus": 1}, "company")
		!= profile.company
	):
		frappe.throw(_("This order is not available in your POW Profile."), frappe.PermissionError)


@frappe.whitelist()
def get_delivery_note_differences(delivery_note):
	"""For accounts, on the Delivery Note form. Shows rates, so it needs that document's right."""
	if not service.is_ready():
		return None
	doc = frappe.get_doc("Delivery Note", str(delivery_note))
	doc.check_permission("read")
	if not frappe.has_permission("Sales Order", "read"):
		return None
	return service.get_differences(doc)
