"""GRN endpoints of the /pow app. Every call checks the POW Profile; none returns a rate."""

import frappe
from frappe import _

from warehousesuite.services import pow_eway, pow_photo_reading
from warehousesuite.services import pow_grn_service as service
from warehousesuite.utils.pow_requests import run_once
from warehousesuite.utils.pow_warehouse_scope import (
	assert_warehouses_in_scope,
	validate_pow_profile_access,
)

_OPERATION = "purchase_receipt"


def _access(pow_profile):
	profile, allowed = validate_pow_profile_access(pow_profile, scope="source", operation=_OPERATION)
	if not service.is_ready():
		frappe.throw(_("GRN is not set up on this site yet. It needs an update (migrate)."))
	return profile, allowed


def _assert_supplier(supplier):
	if not frappe.db.exists("Supplier", {"name": str(supplier), "disabled": 0}):
		frappe.throw(_("Supplier not found"), frappe.DoesNotExistError)


@frappe.whitelist()
def get_grn_suppliers(pow_profile, txt=None):
	profile, allowed = _access(pow_profile)
	return {
		"suppliers": service.get_suppliers(profile.company, allowed, str(txt or "").strip()),
		"recent": service.list_recent(profile) if not txt else [],
	}


@frappe.whitelist()
def get_grn_supplier(pow_profile, supplier):
	"""What is open with one supplier, and what the screen has to ask for."""
	profile, allowed = _access(pow_profile)
	_assert_supplier(supplier)
	return {
		"supplier": supplier,
		"supplier_name": frappe.db.get_value("Supplier", supplier, "supplier_name"),
		"lines": service.without_rates(service.get_order_lines(profile.company, allowed, supplier)),
		"can_reject": bool(profile.get("rejected_warehouse")),
		"bill_photo_required": pow_eway.enforced_by_bns(),
		"eway_threshold": pow_eway.default_threshold(),
		"by_hand": pow_eway.by_hand_is_known(),
		"photo_reading": pow_photo_reading.is_on(),
	}


@frappe.whitelist()
def get_grn_items(pow_profile):
	_access(pow_profile)
	return service.get_items()


@frappe.whitelist()
def match_bill_line(
	pow_profile, supplier, bill_name=None, part_no=None, qty=None, uom=None, rate=None, hsn=None
):
	profile, allowed = _access(pow_profile)
	_assert_supplier(supplier)
	return service.match_line(
		profile,
		allowed,
		supplier,
		{"name": bill_name, "part_no": part_no, "qty": qty, "uom": uom, "rate": rate, "hsn": hsn},
	)


@frappe.whitelist(methods=["POST"])
def create_grn(
	pow_profile,
	supplier,
	lines,
	warehouse,
	bill,
	eway=None,
	vehicle_no=None,
	duplicate_ok=0,
	request_id=None,
):
	"""Save the delivery as a draft Purchase Receipt. See the service for ``status``."""
	profile, allowed = _access(pow_profile)
	_assert_supplier(supplier)
	if not warehouse:
		frappe.throw(_("Choose the warehouse the goods went to."))
	assert_warehouses_in_scope([warehouse], allowed, label="Warehouse")
	return run_once(
		request_id,
		lambda: service.create_grn(
			profile,
			supplier,
			frappe.parse_json(lines) or [],
			allowed,
			warehouse,
			frappe.parse_json(bill) or {},
			frappe.parse_json(eway) if eway else {},
			vehicle_no=vehicle_no,
			duplicate_ok=frappe.utils.cint(duplicate_ok),
		),
	)


@frappe.whitelist()
def get_receipt_differences(purchase_receipt):
	"""For accounts, on the Purchase Receipt form. Shows values, so it needs that document's right."""
	if not service.is_ready():
		return None
	doc = frappe.get_doc("Purchase Receipt", str(purchase_receipt))
	doc.check_permission("read")
	if not frappe.has_permission("POW GRN", "read"):
		return None
	return service.get_differences(doc)
