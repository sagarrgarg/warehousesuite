"""
Whitelisted API endpoints for Material Request (Material Transfer)
operations in the POW dashboard.

All business logic lives in services.pow_material_request_service;
this module is a thin auth + parsing layer.
"""

import frappe
from frappe import _
from frappe.utils import cint

from warehousesuite.services.pow_material_request_service import (
	create_transfer_from_mr,
	get_fulfillment_options,
	get_pending_receives,
	get_pending_transfer_requests,
	raise_material_transfer_request,
)


@frappe.whitelist()
def get_pending_transfer_material_requests(warehouses=None, pow_profile=None):
	"""List submitted Material Transfer MRs scoped to the user's POW profile.

	``warehouses`` is ignored (scope comes from ``pow_profile``); kept so older clients do not break.
	"""
	from warehousesuite.utils.pow_warehouse_scope import validate_pow_profile_access

	_p, allowed = validate_pow_profile_access(pow_profile, scope="source")
	return get_pending_transfer_requests(warehouses=allowed or [])


@frappe.whitelist()
def get_material_request_fulfillment_options(mr_name, profile_warehouses=None, pow_profile=None):
	"""Return per-line fulfillment candidates with available stock.

	``profile_warehouses`` is ignored (scope comes from ``pow_profile``); kept so older clients do not break.
	"""
	if not mr_name:
		frappe.throw(_("mr_name is required"))

	from warehousesuite.utils.pow_warehouse_scope import validate_pow_profile_access

	_p, allowed = validate_pow_profile_access(pow_profile, scope="source", operation="material_transfer")
	return get_fulfillment_options(mr_name, profile_warehouses=allowed or [])


@frappe.whitelist()
def create_transfer_from_material_request(
	mr_name,
	source_warehouse,
	in_transit_warehouse,
	target_warehouse,
	items,
	company,
	remarks=None,
	pow_profile=None,
	allow_insufficient_stock=False,
	batch_serial_data=None,
	via_transit=None,
	request_id=None,
):
	"""Create a Material Transfer Stock Entry linked to MR lines.

	Args:
	    mr_name: Material Request name
	    source_warehouse: sending warehouse
	    in_transit_warehouse: transit warehouse (from POW Profile)
	    target_warehouse: final destination
	    items: JSON array of {mr_item_name, item_code, qty, uom}
	    company: company name
	    remarks: optional string
	    pow_profile: POW Profile for warehouse scope validation

	Returns:
	    dict with status, stock_entry, message.
	"""
	if not mr_name or not source_warehouse or not target_warehouse:
		frappe.throw(_("mr_name, source_warehouse and target_warehouse are required"))

	from warehousesuite.utils.pow_warehouse_scope import (
		assert_warehouses_in_scope,
		get_pow_profile_delivery_warehouse_scope,
		validate_pow_profile_access,
	)

	profile, source_allowed = validate_pow_profile_access(
		pow_profile, scope="source", operation="material_transfer"
	)
	assert_warehouses_in_scope([source_warehouse], source_allowed, label="Source warehouse")
	delivery_allowed = get_pow_profile_delivery_warehouse_scope(pow_profile)
	assert_warehouses_in_scope([target_warehouse], delivery_allowed, label="Target warehouse")
	in_transit_warehouse = in_transit_warehouse or profile.in_transit_warehouse
	if profile.in_transit_warehouse and in_transit_warehouse != profile.in_transit_warehouse:
		frappe.throw(
			_("In-Transit warehouse '{0}' does not match POW Profile '{1}'.").format(
				in_transit_warehouse, pow_profile
			),
			frappe.PermissionError,
		)

	parsed_items = frappe.parse_json(items) if isinstance(items, str) else items

	parsed_bs_data = (
		frappe.parse_json(batch_serial_data) if isinstance(batch_serial_data, str) else batch_serial_data
	)

	from warehousesuite.utils.pow_requests import run_once

	return run_once(
		request_id,
		lambda: create_transfer_from_mr(
			mr_name=mr_name,
			source_warehouse=source_warehouse,
			in_transit_warehouse=in_transit_warehouse,
			target_warehouse=target_warehouse,
			items=parsed_items,
			company=company,
			remarks=remarks,
			allow_insufficient_stock=bool(cint(allow_insufficient_stock)),
			batch_serial_data=parsed_bs_data,
			via_transit=via_transit,
		),
	)


@frappe.whitelist()
def get_pending_pow_receives(default_warehouse, pow_profile=None):
	"""Return pending transfer receives for a warehouse.

	Args:
	    default_warehouse: destination warehouse name
	    pow_profile: POW Profile (required); receives are limited to its warehouses

	Returns:
	    list of receive group dicts.
	"""
	if not default_warehouse:
		frappe.throw(_("default_warehouse is required"))

	return get_pending_receives(default_warehouse=default_warehouse, pow_profile=pow_profile)


@frappe.whitelist()
def create_material_transfer_request(
	target_warehouse=None,
	items=None,
	company=None,
	from_warehouse=None,
	schedule_date=None,
	remarks=None,
	pow_profile=None,
	request_type=None,
):
	"""Raise a new Material Request (Material Transfer or Purchase) from POW.

	Args:
	    target_warehouse: warehouse that needs the material (required for Transfer)
	    items: JSON array of {item_code, qty, uom}
	    company: company name
	    from_warehouse: optional preferred source warehouse
	    schedule_date: optional required-by date
	    remarks: optional string
	    pow_profile: POW Profile for warehouse scope validation
	    request_type: "Material Transfer" or "Purchase" (default: Material Transfer)

	Returns:
	    dict with status, material_request, message.
	"""
	if not company:
		frappe.throw(_("company is required"))

	mr_type = request_type or "Material Transfer"
	if mr_type == "Material Transfer" and not target_warehouse:
		frappe.throw(_("target_warehouse is required for Material Transfer"))

	from warehousesuite.utils.pow_warehouse_scope import (
		assert_warehouses_in_scope,
		get_pow_profile_delivery_warehouse_scope,
		validate_pow_profile_access,
	)

	_p, source_allowed = validate_pow_profile_access(pow_profile, scope="source")
	if target_warehouse:
		assert_warehouses_in_scope([target_warehouse], source_allowed, label="Target warehouse")
	if from_warehouse:
		delivery_allowed = get_pow_profile_delivery_warehouse_scope(pow_profile)
		assert_warehouses_in_scope([from_warehouse], delivery_allowed, label="Source warehouse")

	parsed_items = frappe.parse_json(items) if isinstance(items, str) else items

	return raise_material_transfer_request(
		target_warehouse=target_warehouse or None,
		from_warehouse=from_warehouse or None,
		items=parsed_items,
		company=company,
		schedule_date=schedule_date or None,
		remarks=remarks,
		request_type=mr_type,
	)
