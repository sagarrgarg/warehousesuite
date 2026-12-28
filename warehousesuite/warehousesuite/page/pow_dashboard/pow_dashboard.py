import json
import re

import frappe
from frappe import _
from frappe.utils import cint, flt, format_datetime, now_datetime

from warehousesuite.warehousesuite.doctype.pow_stock_count.pow_stock_count import (
	item_row_has_difference,
)


@frappe.whitelist()
def get_applicable_pow_profiles():
	user = frappe.session.user
	profiles = frappe.get_all(
		"POW Profile",
		filters={"disabled": 0},
		fields=["name", "name1", "company"],
	)
	# Filter profiles where user is in applicable_users
	result = []
	for profile in profiles:
		users = frappe.get_all(
			"POW Profile User",
			filters={"parent": profile.name, "user": user},
			fields=["user"],
			parent_doctype="POW Profile",
		)
		if users:
			result.append(profile)
	return result


@frappe.whitelist()
def get_active_pow_session():
	"""Get active POW session for current user"""
	user = frappe.session.user
	active_session = frappe.get_all(
		"POW Session",
		filters={"assigned_user": user, "session_status": "Open", "docstatus": 1},
		fields=["name", "pow_profile", "company", "opening_shift_time"],
		limit=1,
	)
	return active_session[0] if active_session else None


@frappe.whitelist()
def create_pow_session(pow_profile, default_warehouse=None):
	from warehousesuite.utils.pow_warehouse_scope import (
		assert_warehouses_in_scope,
		validate_pow_profile_access,
	)

	profile, allowed = validate_pow_profile_access(pow_profile, scope="source")
	if default_warehouse:
		assert_warehouses_in_scope([default_warehouse], allowed, label="Default warehouse")

	user = frappe.session.user
	doc = frappe.new_doc("POW Session")
	doc.pow_profile = pow_profile
	doc.company = profile.company
	doc.assigned_user = user
	doc.session_status = "Open"
	doc.opening_shift_time = now_datetime()

	# Add default warehouse if provided
	if default_warehouse:
		doc.default_warehouse = default_warehouse

	doc.insert()
	doc.submit()
	return doc.name


@frappe.whitelist()
def update_session_default_warehouse(session_name, default_warehouse):
	"""Update the default warehouse for an active session"""
	try:
		session = frappe.get_doc("POW Session", session_name)
		if session.assigned_user != frappe.session.user and "System Manager" not in frappe.get_roles():
			frappe.throw(_("You can only update your own session."), frappe.PermissionError)
		if session.pow_profile and default_warehouse:
			from warehousesuite.utils.pow_warehouse_scope import (
				assert_warehouses_in_scope,
				validate_pow_profile_access,
			)

			_p, allowed = validate_pow_profile_access(session.pow_profile, scope="source")
			assert_warehouses_in_scope([default_warehouse], allowed, label="Default warehouse")

		session.default_warehouse = default_warehouse
		session.save()
		return {"status": "success", "message": "Default warehouse updated"}
	except frappe.PermissionError:
		raise
	except Exception as e:
		return {"status": "error", "message": str(e)}


@frappe.whitelist()
def close_pow_session(session_name):
	"""Close the current POW session"""
	try:
		assigned = frappe.db.get_value("POW Session", session_name, "assigned_user")
		if assigned and assigned != frappe.session.user and "System Manager" not in frappe.get_roles():
			frappe.throw(_("You can only close your own session."), frappe.PermissionError)

		current_status = frappe.db.get_value("POW Session", session_name, "session_status")
		if current_status == "Close":
			return {"status": "error", "message": "Session is already closed"}

		# Update session status and closing time directly in database
		frappe.db.set_value("POW Session", session_name, "session_status", "Close")
		frappe.db.set_value("POW Session", session_name, "closing_shift_time", now_datetime())

		# Commit the changes
		frappe.db.commit()

		return {"status": "success", "message": f"Session {session_name} closed successfully"}
	except Exception as e:
		frappe.logger().error(f"Error closing POW session {session_name}: {e!s}")
		return {"status": "error", "message": str(e)}


def get_all_child_warehouses(parent_warehouse, exclude_in_transit_warehouse=None):
	"""Return every non-group warehouse below a warehouse, at any depth, without the transit one."""
	found = []
	for child in frappe.get_all(
		"Warehouse",
		filters={"parent_warehouse": parent_warehouse},
		fields=["name", "warehouse_name", "is_group"],
		order_by="name",
	):
		if exclude_in_transit_warehouse and child.name == exclude_in_transit_warehouse:
			continue
		if child.is_group:
			found.extend(get_all_child_warehouses(child.name, exclude_in_transit_warehouse))
		else:
			found.append({"name": child.name, "warehouse_name": child.warehouse_name})
	return found


@frappe.whitelist()
def get_pow_profile_warehouses(pow_profile):
	"""Get source, target, and in-transit warehouses from POW profile"""
	from warehousesuite.utils.pow_warehouse_scope import assert_user_on_pow_profile

	profile = assert_user_on_pow_profile(pow_profile)

	# Get source warehouses
	source_warehouses = []
	if profile.source_warehouse:
		for row in profile.source_warehouse:
			source_warehouses.append(
				{
					"warehouse": row.warehouse,
					"warehouse_name": frappe.db.get_value("Warehouse", row.warehouse, "warehouse_name"),
				}
			)

	# Get in-transit warehouse (single selection) - get this first to exclude it from target warehouses
	in_transit_warehouse = None
	in_transit_warehouse_name = None
	if profile.in_transit_warehouse:
		in_transit_warehouse = profile.in_transit_warehouse
		in_transit_warehouse_name = frappe.db.get_value(
			"Warehouse", profile.in_transit_warehouse, "warehouse_name"
		)

	# Get target warehouses (including all descendants, excluding in-transit warehouses)
	target_warehouses = []
	if profile.target_warehouse:
		for row in profile.target_warehouse:
			# Check if the direct target warehouse is not a group warehouse
			warehouse_doc = frappe.get_doc("Warehouse", row.warehouse)
			if not warehouse_doc.is_group:
				target_warehouses.append(
					{
						"warehouse": row.warehouse,
						"warehouse_name": frappe.db.get_value("Warehouse", row.warehouse, "warehouse_name"),
					}
				)

			# Add all child warehouses recursively, excluding in-transit warehouses
			child_warehouses = get_all_child_warehouses(row.warehouse, in_transit_warehouse)
			for child in child_warehouses:
				target_warehouses.append(
					{"warehouse": child["name"], "warehouse_name": child["warehouse_name"]}
				)

	# Create in-transit warehouse object for return
	in_transit_warehouse_obj = None
	if in_transit_warehouse and in_transit_warehouse_name:
		in_transit_warehouse_obj = {
			"warehouse": in_transit_warehouse,
			"warehouse_name": in_transit_warehouse_name,
		}

	return {
		"source_warehouses": source_warehouses,
		"target_warehouses": target_warehouses,
		"in_transit_warehouse": in_transit_warehouse_obj,
	}


@frappe.whitelist()
def get_pow_profile_operations(pow_profile):
	"""Get allowed operations from POW profile"""
	from warehousesuite.services.pow_dispatch_service import is_ready as dispatch_is_ready
	from warehousesuite.services.pow_grn_service import is_ready as grn_is_ready
	from warehousesuite.utils.pow_warehouse_scope import assert_user_on_pow_profile

	profile = assert_user_on_pow_profile(pow_profile)

	# Cascade for material request panel visibility:
	#   - Global WMSuite Settings switch acts as a kill switch (OFF hides for
	#     all profiles). NULL/never-saved value is treated as 1 (visible) so
	#     existing installs default to the old behavior.
	#   - When global is ON, the per-profile flag wins.
	#
	# We read both values via ``db.get_value`` rather than ``getattr(profile)``
	# because the doc cache can be stale right after a migration that added
	# new fields: ``get_cached_doc`` returns the old schema's value (0 / None)
	# until the cache is cleared, but the DB column already has the correct
	# default. Reading via db.get_value bypasses that staleness window.
	global_raw = (
		frappe.db.get_single_value("WMSuite Settings", "show_material_request_panel", cache=False)
		if frappe.db.exists("WMSuite Settings")
		else None
	)
	global_show_mr = 1 if global_raw is None else cint(global_raw)
	profile_raw = frappe.db.get_value("POW Profile", profile.name, "show_material_request_panel", cache=False)
	profile_show_mr = 1 if profile_raw is None else cint(profile_raw)
	show_mr_panel = bool(global_show_mr and profile_show_mr)

	return {
		"material_transfer": bool(profile.material_transfer),
		"manufacturing": bool(profile.manufacturing),
		"continuous_manufacturing": bool(getattr(profile, "continuous_manufacturing", 0)),
		"purchase_request": bool(getattr(profile, "purchase_request", 0)),
		"purchase_receipt": bool(profile.purchase_receipt) and grn_is_ready(),
		"repack": bool(profile.repack),
		"delivery_note": bool(profile.delivery_note) and dispatch_is_ready(),
		"stock_count": bool(profile.stock_count),
		"sales_order_pending_report": bool(getattr(profile, "sales_order_pending_report", 0)),
		"stock_concern": bool(getattr(profile, "stock_concern", 0)),
		"qzbridge": bool(getattr(profile, "qzbridge", 0)),
		"show_material_request_panel": show_mr_panel,
	}


@frappe.whitelist()
def get_items_for_dropdown(warehouse=None, show_only_stock_items=False, pow_profile=None):
	"""Get items for dropdown with item_code:item_name format and optional stock filtering.

	When ``pow_profile`` is set, validates that ``warehouse`` belongs to the
	profile scope before returning stock data.
	"""
	try:
		show_only_stock_items = show_only_stock_items in (True, 1, "1", "true", "True")

		if warehouse:
			from warehousesuite.utils.pow_warehouse_scope import (
				assert_warehouses_in_scope,
				validate_pow_profile_access,
			)

			_p, allowed = validate_pow_profile_access(pow_profile, scope="source")
			assert_warehouses_in_scope([warehouse], allowed, label="Warehouse")
		else:
			from warehousesuite.utils.pow_warehouse_scope import assert_pow_or_desk_user

			assert_pow_or_desk_user("Item")
		if warehouse and show_only_stock_items:
			# Use efficient JOIN query for items with stock (like stock count)
			items = frappe.db.sql(
				"""
                SELECT
                    b.item_code,
                    i.item_name,
                    i.stock_uom,
                    b.actual_qty as stock_qty,
                    i.has_batch_no,
                    i.has_serial_no
                FROM `tabBin` b
                INNER JOIN `tabItem` i ON b.item_code = i.name
                WHERE b.warehouse = %s
                    AND b.actual_qty > 0
                    AND i.disabled = 0
                ORDER BY i.item_name
            """,
				warehouse,
				as_dict=True,
			)

			# Format the results
			result = [
				{
					"item_code": item.item_code,
					"item_name": item.item_name or item.item_code,
					"stock_qty": item.stock_qty,
					"stock_uom": item.stock_uom,
					"has_batch_no": item.has_batch_no,
					"has_serial_no": item.has_serial_no,
				}
				for item in items
			]

		else:
			# Get all enabled items when no warehouse specified or show_only_stock_items is False
			items = frappe.get_all(
				"Item",
				filters={"disabled": 0},
				fields=["name as item_code", "item_name", "stock_uom", "has_batch_no", "has_serial_no"],
			)

			result = []
			for item in items:
				item_data = {
					"item_code": item.item_code,
					"item_name": item.item_name or item.item_code,
					"stock_uom": item.stock_uom,
					"stock_qty": 0,
					"has_batch_no": item.has_batch_no,
					"has_serial_no": item.has_serial_no,
				}

				# Get stock information if warehouse is specified
				if warehouse:
					stock_qty = (
						frappe.db.get_value(
							"Bin", {"item_code": item.item_code, "warehouse": warehouse}, "actual_qty"
						)
						or 0
					)
					item_data["stock_qty"] = stock_qty

				result.append(item_data)

		return result

	except frappe.PermissionError:
		raise
	except Exception as e:
		frappe.logger().error(f"Error in get_items_for_dropdown: {e!s}")
		return []


@frappe.whitelist()
def get_item_uoms(item_code):
	"""Get available UOMs for an item with conversion factors."""
	from warehousesuite.utils.pow_warehouse_scope import assert_pow_or_desk_user

	assert_pow_or_desk_user("Item")
	item = frappe.get_doc("Item", item_code)
	allowed_uoms = [item.stock_uom]
	uom_conversions = {item.stock_uom: 1}

	if item.uoms:
		for uom_entry in item.uoms:
			if uom_entry.uom and uom_entry.uom not in allowed_uoms:
				allowed_uoms.append(uom_entry.uom)
				uom_conversions[uom_entry.uom] = uom_entry.conversion_factor or 1

	return {"uoms": allowed_uoms, "uom_conversions": uom_conversions, "stock_uom": item.stock_uom}


@frappe.whitelist()
def get_item_availability(item_code, pow_profile=None):
	"""Return available UOMs with conversion factors and warehouse-wise stock for an item.

	When ``pow_profile`` is set, stock is limited to the profile's source ∪ target
	warehouse scope. Without it, returns stock across all warehouses (legacy / Desk).
	"""
	item = frappe.get_doc("Item", item_code)

	uoms = [item.stock_uom]
	uom_conversions = [{"uom": item.stock_uom, "conversion_factor": 1}]
	for row in item.uoms or []:
		if row.uom and row.uom not in uoms:
			uoms.append(row.uom)
			uom_conversions.append({"uom": row.uom, "conversion_factor": row.conversion_factor or 1})

	sql = """
        SELECT b.warehouse, w.warehouse_name, b.actual_qty
        FROM `tabBin` b
        LEFT JOIN `tabWarehouse` w ON w.name = b.warehouse
        WHERE b.item_code = %s AND b.actual_qty > 0
    """
	params = [item_code]

	from warehousesuite.utils.pow_warehouse_scope import validate_pow_profile_access

	_p, allowed = validate_pow_profile_access(pow_profile, scope="delivery")
	if allowed:
		placeholders = ", ".join(["%s"] * len(allowed))
		sql += f" AND b.warehouse IN ({placeholders})"
		params.extend(allowed)
	else:
		return {
			"uoms": uoms,
			"stock_uom": item.stock_uom,
			"uom_conversions": uom_conversions,
			"availability": [],
		}

	sql += " ORDER BY b.actual_qty DESC"
	bins = frappe.db.sql(sql, params, as_dict=True)

	return {
		"uoms": uoms,
		"stock_uom": item.stock_uom,
		"uom_conversions": uom_conversions,
		"availability": [
			{"warehouse": r.warehouse, "warehouse_name": r.warehouse_name or r.warehouse, "qty": r.actual_qty}
			for r in bins
		],
	}


@frappe.whitelist()
def get_item_stock_info(item_code, warehouse, pow_profile=None):
	"""Get stock information for an item in a warehouse.

	When ``pow_profile`` is provided, the warehouse is validated against the
	profile's delivery scope before returning any data.
	"""
	from warehousesuite.utils.pow_warehouse_scope import (
		assert_warehouses_in_scope,
		validate_pow_profile_access,
	)

	_p, allowed = validate_pow_profile_access(pow_profile, scope="delivery")
	assert_warehouses_in_scope([warehouse], allowed, label="Warehouse")

	stock_qty = (
		frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty") or 0
	)
	stock_uom = frappe.db.get_value("Item", item_code, "stock_uom")

	return {"stock_qty": stock_qty, "stock_uom": stock_uom}


@frappe.whitelist()
def get_uom_conversion_factor(item_code, from_uom, to_uom):
	"""Get UOM conversion factor between two UOMs for an item"""
	try:
		if from_uom == to_uom:
			return {
				"conversion_factor": 1.0,
				"from_uom_must_be_whole_number": False,
				"to_uom_must_be_whole_number": False,
			}

		# Get UOM information
		from_uom_must_be_whole_number = frappe.db.get_value("UOM", from_uom, "must_be_whole_number") or False
		to_uom_must_be_whole_number = frappe.db.get_value("UOM", to_uom, "must_be_whole_number") or False

		# Get the item
		item = frappe.get_doc("Item", item_code)

		# If converting from stock UOM to another UOM
		if from_uom == item.stock_uom:
			# Find the conversion factor in item UOMs
			for uom_entry in item.uoms:
				if uom_entry.uom == to_uom:
					# If 1 Carton = 10 Pcs, then to convert Pcs to Carton, divide by 10
					return {
						"conversion_factor": 1.0 / uom_entry.conversion_factor,
						"from_uom_must_be_whole_number": from_uom_must_be_whole_number,
						"to_uom_must_be_whole_number": to_uom_must_be_whole_number,
					}

		# If converting to stock UOM from another UOM
		elif to_uom == item.stock_uom:
			# Find the conversion factor in item UOMs
			for uom_entry in item.uoms:
				if uom_entry.uom == from_uom:
					# If 1 Carton = 10 Pcs, then to convert Carton to Pcs, multiply by 10
					return {
						"conversion_factor": uom_entry.conversion_factor,
						"from_uom_must_be_whole_number": from_uom_must_be_whole_number,
						"to_uom_must_be_whole_number": to_uom_must_be_whole_number,
					}

		# If converting between two non-stock UOMs
		else:
			# First convert from_uom to stock UOM, then to to_uom
			from_to_stock = None
			to_to_stock = None

			for uom_entry in item.uoms:
				if uom_entry.uom == from_uom:
					from_to_stock = uom_entry.conversion_factor  # Convert to stock UOM
				elif uom_entry.uom == to_uom:
					to_to_stock = 1.0 / uom_entry.conversion_factor  # Convert from stock UOM

			if from_to_stock and to_to_stock:
				return {
					"conversion_factor": from_to_stock * to_to_stock,
					"from_uom_must_be_whole_number": from_uom_must_be_whole_number,
					"to_uom_must_be_whole_number": to_uom_must_be_whole_number,
				}

		# If no conversion found, return 1.0
		return {
			"conversion_factor": 1.0,
			"from_uom_must_be_whole_number": from_uom_must_be_whole_number,
			"to_uom_must_be_whole_number": to_uom_must_be_whole_number,
		}

	except Exception as e:
		frappe.logger().error(f"Error getting UOM conversion factor: {e!s}")
		return {
			"conversion_factor": 1.0,
			"from_uom_must_be_whole_number": False,
			"to_uom_must_be_whole_number": False,
		}


@frappe.whitelist()
def get_stock_info_in_uom(item_code, warehouse, uom, pow_profile=None):
	"""Get stock information for an item in a specific UOM."""
	try:
		stock_info = get_item_stock_info(item_code, warehouse, pow_profile=pow_profile)
		stock_qty = stock_info["stock_qty"]
		stock_uom = stock_info["stock_uom"]

		# Get UOM whole number info
		uom_must_be_whole_number = frappe.db.get_value("UOM", uom, "must_be_whole_number") or False
		stock_uom_must_be_whole_number = (
			frappe.db.get_value("UOM", stock_uom, "must_be_whole_number") or False
		)

		# If the requested UOM is the same as stock UOM, return as is
		if uom == stock_uom:
			return {
				"stock_qty": stock_qty,
				"stock_uom": stock_uom,
				"converted_qty": stock_qty,
				"converted_uom": uom,
				"uom_must_be_whole_number": uom_must_be_whole_number,
				"stock_uom_must_be_whole_number": stock_uom_must_be_whole_number,
				"display_text": f"{stock_qty} {stock_uom}",
			}

		# Get conversion factor
		conversion_result = get_uom_conversion_factor(item_code, stock_uom, uom)
		conversion_factor = conversion_result["conversion_factor"]

		# Convert quantity (stock_qty is in stock UOM, convert to target UOM)
		converted_qty = stock_qty * conversion_factor

		# Handle display format for whole number UOMs
		display_text = ""
		if uom_must_be_whole_number:
			# Calculate whole units and remaining stock units
			whole_units = int(converted_qty)
			remaining_stock_units = stock_qty - (whole_units / conversion_factor)

			if whole_units > 0 and remaining_stock_units > 0:
				display_text = f"{whole_units} {uom} {remaining_stock_units} {stock_uom}"
			elif whole_units > 0:
				display_text = f"{whole_units} {uom}"
			else:
				display_text = f"{stock_qty} {stock_uom}"
		else:
			# For non-whole number UOMs, show decimal
			display_text = f"{converted_qty:.2f} {uom}"

		return {
			"stock_qty": stock_qty,
			"stock_uom": stock_uom,
			"converted_qty": converted_qty,
			"converted_uom": uom,
			"conversion_factor": conversion_factor,
			"uom_must_be_whole_number": uom_must_be_whole_number,
			"stock_uom_must_be_whole_number": stock_uom_must_be_whole_number,
			"display_text": display_text,
		}

	except Exception as e:
		frappe.logger().error(f"Error getting stock info in UOM: {e!s}")
		return {
			"stock_qty": 0,
			"stock_uom": "Unknown",
			"converted_qty": 0,
			"converted_uom": uom,
			"conversion_factor": 1.0,
			"uom_must_be_whole_number": False,
			"stock_uom_must_be_whole_number": False,
			"display_text": f"0 {uom}",
		}


@frappe.whitelist()
def create_transfer_stock_entry(
	source_warehouse,
	target_warehouse,
	in_transit_warehouse,
	items,
	company,
	session_name=None,
	remarks=None,
	pow_profile=None,
	batch_serial_data=None,
	via_transit=None,
	request_id=None,
):
	"""Send stock from one warehouse to another.

	With the transit switch in WMSuite Settings on, the stock goes to the transit warehouse
	and has to be received. With it off the stock moves straight to the target, unless
	``via_transit`` asks for transit. ``company`` is ignored: it is the profile's company.
	"""
	from warehousesuite.utils.pow_requests import run_once

	return run_once(
		request_id,
		lambda: _create_transfer(
			source_warehouse,
			target_warehouse,
			in_transit_warehouse,
			items,
			session_name=session_name,
			remarks=remarks,
			pow_profile=pow_profile,
			batch_serial_data=batch_serial_data,
			via_transit=via_transit,
		),
	)


def _create_transfer(
	source_warehouse,
	target_warehouse,
	in_transit_warehouse,
	items,
	session_name=None,
	remarks=None,
	pow_profile=None,
	batch_serial_data=None,
	via_transit=None,
):
	from warehousesuite.services.pow_batch_serial_service import (
		assert_batch_qty_matches,
		group_batch_serial_entries,
	)
	from warehousesuite.utils.pow_transit import is_transit_compulsory
	from warehousesuite.utils.pow_uom import get_conversion_factor
	from warehousesuite.utils.pow_warehouse_scope import (
		assert_warehouses_in_scope,
		get_pow_profile_delivery_warehouse_scope,
		validate_pow_profile_access,
	)

	try:
		profile, source_allowed = validate_pow_profile_access(
			pow_profile, scope="source", operation="material_transfer"
		)
		if not source_warehouse or not target_warehouse:
			frappe.throw(_("Source and Target warehouses are required"))
		if source_warehouse == target_warehouse:
			frappe.throw(_("Source and Target warehouses must be different"))
		assert_warehouses_in_scope([source_warehouse], source_allowed, label="Source warehouse")
		delivery_allowed = get_pow_profile_delivery_warehouse_scope(pow_profile)
		assert_warehouses_in_scope([target_warehouse], delivery_allowed, label="Target warehouse")

		items = frappe.parse_json(items)
		if not items or not isinstance(items, list):
			frappe.throw(_("Items list is required"))
		bs_data = (frappe.parse_json(batch_serial_data) if batch_serial_data else None) or {}

		use_transit = is_transit_compulsory() or bool(cint(via_transit))
		if use_transit:
			in_transit_warehouse = in_transit_warehouse or profile.in_transit_warehouse
			if not in_transit_warehouse:
				frappe.throw(_("Transit warehouse is required for this transfer"))
			if profile.in_transit_warehouse and in_transit_warehouse != profile.in_transit_warehouse:
				frappe.throw(
					_("In-Transit warehouse '{0}' does not match POW Profile '{1}'.").format(
						in_transit_warehouse, pow_profile
					),
					frappe.PermissionError,
				)
		to_warehouse = in_transit_warehouse if use_transit else target_warehouse

		stock_entry = frappe.new_doc("Stock Entry")
		stock_entry.stock_entry_type = "Material Transfer"
		stock_entry.company = profile.company
		stock_entry.from_warehouse = source_warehouse
		stock_entry.to_warehouse = to_warehouse
		stock_entry.add_to_transit = 1 if use_transit else 0
		stock_entry.posting_date = frappe.utils.today()
		stock_entry.posting_time = frappe.utils.nowtime()
		stock_entry.custom_for_which_warehouse_to_transfer = target_warehouse
		if session_name:
			stock_entry.custom_pow_session_id = session_name
		if remarks:
			stock_entry.remarks = remarks

		for item in items:
			item_code = item.get("item_code")
			qty = flt(item.get("qty"))
			if not item_code or not item.get("uom") or qty <= 0:
				frappe.throw(_("Item Code, a quantity above 0 and UOM are required for all items"))

			item_doc = frappe.get_cached_doc("Item", item_code)
			conversion_factor = get_conversion_factor(item_code, item["uom"])
			valuation_rate = flt(
				frappe.db.get_value(
					"Stock Ledger Entry",
					{"item_code": item_code, "warehouse": source_warehouse, "is_cancelled": 0},
					"valuation_rate",
					order_by="posting_date desc, posting_time desc, creation desc",
				)
			)

			# The line's own picks win; the map by item code is what older clients send.
			picks = group_batch_serial_entries(item.get("batch_serial") or bs_data.get(item_code))
			if picks:
				assert_batch_qty_matches(item_code, picks, qty)
			for pick in picks or [{"qty": qty}]:
				row = {
					"item_code": item_code,
					"item_name": item_doc.item_name,
					"description": item_doc.description,
					"qty": pick["qty"],
					"transfer_qty": flt(pick["qty"] * conversion_factor),
					"uom": item["uom"],
					"stock_uom": item_doc.stock_uom,
					"conversion_factor": conversion_factor,
					"s_warehouse": source_warehouse,
					"t_warehouse": to_warehouse,
					"basic_rate": valuation_rate,
					"basic_amount": flt(valuation_rate * pick["qty"] * conversion_factor),
					"valuation_rate": valuation_rate,
					"allow_zero_valuation_rate": 1 if valuation_rate == 0 else 0,
				}
				if pick.get("batch_no") or pick.get("serial_no"):
					row.update(
						batch_no=pick.get("batch_no"),
						serial_no=pick.get("serial_no"),
						use_serial_batch_fields=1,
					)
				stock_entry.append("items", row)

		return _insert_and_submit_transfer(stock_entry, _("Transfer created: {0}"))

	except frappe.PermissionError:
		raise
	except frappe.ValidationError as e:
		return {"status": "error", "error_type": "validation_error", "message": str(e)}
	except Exception:
		frappe.log_error(title="POW transfer could not be prepared")
		return {
			"status": "error",
			"error_type": "system_error",
			"message": _("An error occurred while preparing the transfer data. Please try again."),
		}


def _insert_and_submit_transfer(stock_entry, message):
	"""Save and submit a transfer completely or not at all; answer in the shape the app expects."""
	try:
		stock_entry.insert(ignore_permissions=True)
		stock_entry.submit()
		frappe.db.commit()
	except frappe.ValidationError as e:
		frappe.db.rollback()
		error_msg = str(e)
		lowered = error_msg.lower()
		error_type = "validation_error"
		if "insufficient stock" in lowered:
			error_type = "insufficient_stock"
		elif "negative stock" in lowered:
			error_type = "negative_stock"
		return {"status": "error", "error_type": error_type, "message": error_msg}
	except Exception:
		frappe.db.rollback()
		frappe.log_error(title="POW transfer could not be saved")
		return {
			"status": "error",
			"error_type": "system_error",
			"message": _("An error occurred while saving the transfer. Please try again."),
		}
	return {
		"status": "success",
		"stock_entry": stock_entry.name,
		"message": message.format(stock_entry.name),
	}


@frappe.whitelist()
def get_transfer_receive_data(default_warehouse=None, warehouses=None, pow_profile=None):
	"""Transfers on their way to the profile's own warehouses, with what is still pending.

	``default_warehouse`` and ``warehouses`` are ignored: the profile decides the scope, so a
	client cannot widen it. They are kept so that older clients do not break.
	"""
	from warehousesuite.utils.pow_transit import MAYBE_PENDING_SQL, add_pending_qty
	from warehousesuite.utils.pow_warehouse_scope import validate_pow_profile_access

	_p, allowed = validate_pow_profile_access(pow_profile, scope="source")
	if not allowed:
		return []

	rows = frappe.db.sql(
		f"""
		SELECT
			se.posting_date,
			se.creation AS sent_datetime,
			se.name AS stock_entry,
			sei.name AS ste_detail,
			sei.s_warehouse AS source_warehouse,
			sei.t_warehouse AS in_transit_warehouse,
			se.custom_for_which_warehouse_to_transfer AS dest_warehouse,
			sei.item_code,
			sei.item_name,
			sei.qty,
			sei.transfer_qty,
			sei.conversion_factor,
			sei.uom,
			i.stock_uom,
			u.full_name AS created_by,
			se.custom_pow_session_id AS pow_session_id,
			se.remarks,
			sei.serial_and_batch_bundle,
			sei.batch_no,
			i.has_batch_no,
			i.has_serial_no
		FROM `tabStock Entry` se
		INNER JOIN `tabStock Entry Detail` sei ON se.name = sei.parent
		INNER JOIN `tabItem` i ON sei.item_code = i.name
		LEFT JOIN `tabUser` u ON se.owner = u.name
		WHERE se.add_to_transit = 1
			AND se.docstatus = 1
			AND {MAYBE_PENDING_SQL}
			AND (se.outgoing_stock_entry IS NULL OR se.outgoing_stock_entry = '')
			AND se.custom_for_which_warehouse_to_transfer IN %s
		ORDER BY se.posting_date DESC, se.creation DESC, sei.idx
		""",
		(tuple(allowed),),
		as_dict=True,
	)
	rows = [r for r in add_pending_qty(rows, name_field="ste_detail") if r.remaining_qty > 0]
	if not rows:
		return []

	whole_uoms = set(frappe.get_all("UOM", filters={"must_be_whole_number": 1}, pluck="name"))
	groups = {}
	for row in rows:
		group = groups.setdefault(
			row.stock_entry,
			{
				"stock_entry": row.stock_entry,
				"posting_date": row.posting_date,
				"sent_datetime": str(row.sent_datetime) if row.sent_datetime else None,
				"source_warehouse": row.source_warehouse,
				"in_transit_warehouse": row.in_transit_warehouse,
				"dest_warehouse": row.dest_warehouse,
				"ref_so": None,
				"created_by": row.created_by,
				"pow_session_id": row.pow_session_id,
				"remarks": row.remarks,
				"items": [],
			},
		)
		group["items"].append(
			{
				"ste_detail": row.ste_detail,
				"item_code": row.item_code,
				"item_name": row.item_name,
				"qty": row.qty,
				"uom": row.uom,
				"stock_uom": row.stock_uom or row.uom,
				"conversion_factor": flt(row.conversion_factor) or 1.0,
				"uom_must_be_whole_number": row.uom in whole_uoms,
				"stock_uom_must_be_whole_number": row.stock_uom in whole_uoms,
				"transferred_qty": row.transferred_qty,
				"remaining_qty": row.remaining_qty,
				"has_batch_no": row.has_batch_no,
				"has_serial_no": row.has_serial_no,
				"serial_and_batch_bundle": row.serial_and_batch_bundle,
				"batch_no": row.batch_no,
			}
		)

	open_concerns = {}
	for concern in frappe.get_all(
		"POW Stock Concern",
		filters={
			"source_document_type": "Stock Entry",
			"source_document": ["in", list(groups)],
			"status": "Open",
			"docstatus": 1,
		},
		fields=[
			"name",
			"concern_description",
			"priority",
			"reported_by",
			"reported_date",
			"source_document",
		],
	):
		open_concerns.setdefault(concern.pop("source_document"), []).append(concern)

	for name, group in groups.items():
		items = group["items"]
		done = sum(flt(i["transferred_qty"]) / flt(i["qty"]) for i in items if flt(i["qty"]))
		group["completion_percentage"] = flt(done / len(items) * 100, 1)
		group["status"] = "Partial" if done > 0 else "Pending"
		group["completed_items"] = 0
		group["total_items"] = len(items)
		group["open_concerns"] = open_concerns.get(name, [])
		group["concern_count"] = len(group["open_concerns"])
		group["has_open_concerns"] = bool(group["open_concerns"])

	return list(groups.values())


@frappe.whitelist()
def receive_transfer_stock_entry(
	stock_entry_name,
	items_data,
	company,
	session_name=None,
	pow_profile=None,
	batch_serial_data=None,
	request_id=None,
):
	"""Receive a transfer: from the transit warehouse into the destination of the shipment.

	Works whether the transit switch is on or off, so that stock already on the way can
	always be received.

	Args:
	    stock_entry_name: outbound transit Stock Entry name.
	    items_data: JSON list of ``{item_code, qty, ste_detail}``, qty in the unit of the row.
	    company: ignored, the shipment's company is used.
	    session_name: optional POW Session reference.
	    pow_profile: POW Profile name; the destination must be one of its own warehouses.
	    request_id: id of the screen, a repeat returns the first receipt.
	"""
	from warehousesuite.utils.pow_requests import run_once

	return run_once(
		request_id,
		lambda: _receive_transfer(
			stock_entry_name,
			items_data,
			session_name=session_name,
			pow_profile=pow_profile,
			batch_serial_data=batch_serial_data,
		),
	)


def _receive_transfer(
	stock_entry_name, items_data, session_name=None, pow_profile=None, batch_serial_data=None
):
	from erpnext.stock.doctype.stock_entry.stock_entry import make_stock_in_entry

	from warehousesuite.services.pow_batch_serial_service import group_batch_serial_entries
	from warehousesuite.utils.pow_requests import lock_document
	from warehousesuite.utils.pow_transit import get_pending_rows
	from warehousesuite.utils.pow_warehouse_scope import validate_pow_profile_access

	already_received = {
		"status": "error",
		"error_type": "already_received",
		"message": _("All items have already been received for this transfer."),
	}
	try:
		_p, allowed = validate_pow_profile_access(pow_profile, scope="source", operation="material_transfer")
		items_data = frappe.parse_json(items_data) or []
		picks = (frappe.parse_json(batch_serial_data) if batch_serial_data else None) or {}

		lock_document("Stock Entry", stock_entry_name)
		dest_wh = frappe.db.get_value(
			"Stock Entry", stock_entry_name, "custom_for_which_warehouse_to_transfer"
		)
		if not dest_wh:
			frappe.throw(
				_("This transfer has no destination warehouse set. Cannot verify permissions."),
				frappe.PermissionError,
			)
		if dest_wh not in (allowed or []):
			frappe.throw(
				_("You are not allowed to receive at warehouse {0} under this profile.").format(dest_wh),
				frappe.PermissionError,
			)

		pending = {r.name: r for r in get_pending_rows(stock_entry_name) if r.remaining_qty > 0}
		wanted = {}
		for item in items_data:
			qty = flt(item.get("qty"))
			if qty <= 0:
				continue
			ste_detail = item.get("ste_detail") or next(
				(r.name for r in pending.values() if r.item_code == item.get("item_code")), None
			)
			row = pending.get(ste_detail)
			if row and row.item_code == item.get("item_code"):
				wanted[ste_detail] = min(flt(wanted.get(ste_detail)) + qty, row.remaining_qty)
		if not wanted:
			return already_received

		new_se = make_stock_in_entry(stock_entry_name)
		new_se.set("items", [d for d in new_se.items if d.ste_detail in wanted])
		if not new_se.items:
			return already_received

		new_se.to_warehouse = dest_wh
		if session_name:
			new_se.custom_pow_session_id = session_name
		for i, item in enumerate(new_se.items, start=1):
			item.idx = i
			item.qty = wanted[item.ste_detail]
			item.transfer_qty = flt(item.qty * (flt(item.conversion_factor) or 1))
			item.t_warehouse = dest_wh
			entries = group_batch_serial_entries(picks.get(item.ste_detail))
			if len(entries) > 1:
				frappe.throw(
					_("A shipment row holds one batch; {0} batches were given.").format(len(entries))
				)
			if entries:
				item.batch_no = entries[0]["batch_no"] or item.batch_no
				item.serial_no = entries[0]["serial_no"] or item.serial_no
				item.use_serial_batch_fields = 1

		return _insert_and_submit_transfer(new_se, _("Transfer received: {0}"))

	except frappe.PermissionError:
		raise
	except frappe.ValidationError as e:
		return {"status": "error", "error_type": "validation_error", "message": str(e)}
	except Exception:
		frappe.log_error(title="POW receive could not be prepared")
		return {
			"status": "error",
			"error_type": "system_error",
			"message": _("An error occurred while preparing the transfer receive data. Please try again."),
		}


@frappe.whitelist()
def create_pow_stock_count(warehouse, company, session_name=None, pow_profile=None):
	"""Create a new POW Stock Count"""
	try:
		from warehousesuite.utils.pow_warehouse_scope import (
			assert_warehouses_in_scope,
			validate_pow_profile_access,
		)

		profile, allowed = validate_pow_profile_access(pow_profile, scope="source", operation="stock_count")
		assert_warehouses_in_scope([warehouse], allowed, label="Warehouse")
		# Create new POW Stock Count
		stock_count = frappe.new_doc("POW Stock Count")
		stock_count.company = profile.company
		stock_count.warehouse = warehouse
		stock_count.status = "Draft"

		# Set POW Session ID if provided
		if session_name:
			stock_count.pow_session_id = session_name

		stock_count.insert()

		return {
			"status": "success",
			"stock_count": stock_count.name,
			"message": f"Stock count created: {stock_count.name}",
		}

	except frappe.PermissionError:
		raise
	except Exception as e:
		frappe.logger().error(f"Error in create_pow_stock_count: {e!s}")
		return {"status": "error", "message": str(e)}


@frappe.whitelist()
def get_pow_stock_counts(session_name=None, status=None):
	"""Get POW Stock Counts for the current user or session"""
	try:
		filters = {"counted_by": frappe.session.user}

		if session_name:
			filters = {"pow_session_id": session_name}
			if "System Manager" not in frappe.get_roles():
				filters["counted_by"] = frappe.session.user

		if status:
			filters["status"] = status

		# Get all stock counts including submitted ones
		stock_counts = frappe.get_all(
			"POW Stock Count",
			filters=filters,
			fields=["name", "warehouse", "count_date", "status", "company", "docstatus"],
			order_by="creation desc",
		)

		# For submitted documents, get the actual status from database
		for count in stock_counts:
			if count.docstatus == 1:  # Submitted document
				# Get the current status from database
				actual_status = frappe.db.get_value("POW Stock Count", count.name, "status")
				if actual_status:
					count.status = actual_status

		return stock_counts

	except Exception as e:
		frappe.logger().error(f"Error in get_pow_stock_counts: {e!s}")
		return []


@frappe.whitelist()
def get_warehouse_items_for_stock_count(warehouse, pow_profile=None):
	"""Get all items with stock in the specified warehouse for stock count."""
	try:
		if not warehouse:
			return []

		from warehousesuite.utils.pow_warehouse_scope import (
			assert_warehouses_in_scope,
			validate_pow_profile_access,
		)

		_profile, allowed = validate_pow_profile_access(pow_profile, scope="source", operation="stock_count")
		assert_warehouses_in_scope([warehouse], allowed, label="Warehouse")

		# Get items with stock in the warehouse, including batch/serial flags
		items = frappe.db.sql(
			"""
            SELECT
                b.item_code,
                i.item_name,
                i.stock_uom,
                b.actual_qty as current_qty,
                i.has_batch_no,
                i.has_serial_no
            FROM `tabBin` b
            INNER JOIN `tabItem` i ON b.item_code = i.name
            WHERE b.warehouse = %s AND b.actual_qty > 0
            ORDER BY i.item_name
        """,
			warehouse,
			as_dict=True,
		)

		# Expand batched items: one line per batch instead of one line per item
		from warehousesuite.services.pow_batch_serial_service import get_available_batches

		result = []
		for item in items:
			if item.get("has_batch_no"):
				batches = get_available_batches(item["item_code"], warehouse)
				if batches:
					for batch in batches:
						result.append(
							{
								"item_code": item["item_code"],
								"item_name": item["item_name"],
								"stock_uom": item["stock_uom"],
								"current_qty": batch["qty"],
								"has_batch_no": item["has_batch_no"],
								"has_serial_no": item["has_serial_no"],
								"batch_no": batch["batch_no"],
							}
						)
				else:
					# Batch item but no batches found — show aggregate line
					result.append(item)
			else:
				result.append(item)

		return result

	except frappe.PermissionError:
		raise
	except Exception as e:
		frappe.logger().error(f"Error in get_warehouse_items_for_stock_count: {e!s}")
		return []


@frappe.whitelist()
def create_pow_stock_count_with_items(warehouse, company, session_name, items_data, pow_profile=None):
	"""Create a new POW Stock Count with items"""
	try:
		from warehousesuite.utils.pow_warehouse_scope import (
			assert_warehouses_in_scope,
			validate_pow_profile_access,
		)

		profile, allowed = validate_pow_profile_access(pow_profile, scope="source", operation="stock_count")
		assert_warehouses_in_scope([warehouse], allowed, label="Warehouse")
		items_data = frappe.parse_json(items_data)

		# Create new POW Stock Count
		stock_count = frappe.new_doc("POW Stock Count")
		stock_count.company = profile.company
		stock_count.warehouse = warehouse
		stock_count.status = "Draft"

		# Set POW Session ID if provided
		if session_name:
			stock_count.pow_session_id = session_name

		# Add items — variance rows only (counted vs system)
		appended = 0
		for item in items_data:
			if item.get("physical_qty") is None:
				continue
			phy = float(item["physical_qty"])
			if not item_row_has_difference(phy, item.get("current_qty")):
				continue
			row_data = {
				"item_code": item["item_code"],
				"item_name": item["item_name"],
				"warehouse": warehouse,
				"current_stock": item["current_qty"],
				"counted_qty": phy,
				"uom": item["stock_uom"],
			}
			if item.get("batch_no"):
				row_data["batch_no"] = item["batch_no"]
			stock_count.append("items", row_data)
			appended += 1

		stock_count.insert()

		return {
			"status": "success",
			"stock_count": stock_count.name,
			"message": _("Stock count created with {0} variance line(s): {1}").format(
				appended, stock_count.name
			),
		}

	except frappe.PermissionError:
		raise
	except Exception as e:
		frappe.logger().error(f"Error in create_pow_stock_count_with_items: {e!s}")
		return {"status": "error", "message": str(e)}


@frappe.whitelist()
def check_existing_draft_stock_count(warehouse, session_name, pow_profile=None):
	"""Tell whether this user has an unfinished stock count for this warehouse."""
	try:
		if pow_profile:
			from warehousesuite.utils.pow_warehouse_scope import (
				assert_warehouses_in_scope,
				validate_pow_profile_access,
			)

			_p, allowed = validate_pow_profile_access(pow_profile, scope="source", operation="stock_count")
			assert_warehouses_in_scope([warehouse], allowed, label="Warehouse")
		elif not frappe.has_permission("POW Stock Count", "read"):
			frappe.throw(_("Not permitted"), frappe.PermissionError)

		draft = _get_own_draft(warehouse, session_name)
		return {"has_draft": bool(draft), "draft_info": draft}

	except frappe.PermissionError:
		raise
	except Exception as e:
		frappe.logger().error(f"Error in check_existing_draft_stock_count: {e!s}")
		return {"has_draft": False, "draft_info": None}


def _get_own_draft(warehouse, session_name=None):
	"""The user's own draft count. Never a colleague's: a draft found here is overwritten or deleted.

	The app has no sessions, so a blank session matches drafts saved with none.
	"""
	drafts = frappe.get_all(
		"POW Stock Count",
		filters={
			"warehouse": warehouse,
			"owner": frappe.session.user,
			"pow_session_id": session_name or ["is", "not set"],
			"status": "Draft",
			"docstatus": 0,
		},
		fields=["name", "warehouse", "creation"],
		order_by="creation desc",
		limit=1,
	)
	return drafts[0] if drafts else None


def _delete_own_draft(draft):
	"""Remove the draft once its count is submitted, so a failed submit does not lose the work."""
	if draft:
		frappe.delete_doc("POW Stock Count", draft.name, force=True, ignore_permissions=True)


@frappe.whitelist()
def save_pow_stock_count_draft(warehouse, company, session_name, items_data, pow_profile=None):
	"""Save a POW Stock Count as draft"""
	try:
		from warehousesuite.utils.pow_warehouse_scope import (
			assert_warehouses_in_scope,
			validate_pow_profile_access,
		)

		profile, allowed = validate_pow_profile_access(pow_profile, scope="source", operation="stock_count")
		assert_warehouses_in_scope([warehouse], allowed, label="Warehouse")

		items_data = frappe.parse_json(items_data)

		# Check for existing draft
		existing_draft = _get_own_draft(warehouse, session_name)
		if existing_draft:
			# Update existing draft
			stock_count = frappe.get_doc("POW Stock Count", existing_draft.name)
			# Clear existing items
			stock_count.items = []
		else:
			# Create new draft
			stock_count = frappe.new_doc("POW Stock Count")
			stock_count.company = profile.company
			stock_count.warehouse = warehouse
			stock_count.status = "Draft"

			# Set POW Session ID if provided
			if session_name:
				stock_count.pow_session_id = session_name

		# Add items — variance rows only
		for item in items_data:
			phy = float(item["physical_qty"])
			if not item_row_has_difference(phy, item.get("current_qty")):
				continue
			row_data = {
				"item_code": item["item_code"],
				"item_name": item["item_name"],
				"warehouse": warehouse,
				"current_stock": item["current_qty"],
				"counted_qty": phy,
				"uom": item["stock_uom"],
			}
			if item.get("batch_no"):
				row_data["batch_no"] = item["batch_no"]
			stock_count.append("items", row_data)

		# Save as draft (don't submit) - this will have docstatus = 0
		stock_count.flags.ignore_draft_validation = True  # Skip draft validation during save
		stock_count.save()

		return {
			"status": "success",
			"stock_count": stock_count.name,
			"message": _("Stock count draft saved: {0}").format(stock_count.name),
		}

	except frappe.PermissionError:
		raise
	except Exception as e:
		frappe.logger().error(f"Error in save_pow_stock_count_draft: {e!s}")
		return {"status": "error", "message": str(e)}


@frappe.whitelist()
def create_and_submit_pow_stock_count(
	warehouse, company, session_name, items_data, pow_profile=None, request_id=None
):
	"""Create and submit a new POW Stock Count with items"""
	from warehousesuite.utils.pow_requests import run_once

	return run_once(
		request_id,
		lambda: _create_and_submit_pow_stock_count(warehouse, session_name, items_data, pow_profile),
	)


def _create_and_submit_pow_stock_count(warehouse, session_name, items_data, pow_profile):
	try:
		from warehousesuite.utils.pow_warehouse_scope import (
			assert_warehouses_in_scope,
			validate_pow_profile_access,
		)

		profile, allowed = validate_pow_profile_access(pow_profile, scope="source", operation="stock_count")
		assert_warehouses_in_scope([warehouse], allowed, label="Warehouse")

		items_data = frappe.parse_json(items_data)

		existing_draft = _get_own_draft(warehouse, session_name)

		# Create new POW Stock Count
		stock_count = frappe.new_doc("POW Stock Count")
		stock_count.company = profile.company
		stock_count.warehouse = warehouse
		stock_count.status = "Draft"  # Start as draft, will be updated on submit

		# Set POW Session ID if provided
		if session_name:
			stock_count.pow_session_id = session_name

		# Variance lines only (counted vs system)
		diff_rows = []
		for item in items_data:
			if item.get("physical_qty") is None:
				continue
			phy = float(item["physical_qty"])
			if not item_row_has_difference(phy, item.get("current_qty")):
				continue
			diff_rows.append(item)

		if not diff_rows:
			frappe.throw(_("No stock differences to submit."))

		for item in diff_rows:
			row_data = {
				"item_code": item["item_code"],
				"item_name": item["item_name"],
				"warehouse": warehouse,
				"current_stock": item["current_qty"],
				"counted_qty": float(item["physical_qty"]),
				"uom": item["stock_uom"],
			}
			if item.get("batch_no"):
				row_data["batch_no"] = item["batch_no"]
			stock_count.append("items", row_data)

		# Insert and submit the stock count
		stock_count.flags.ignore_draft_validation = True  # Skip draft validation during creation
		stock_count.insert()
		stock_count.submit()  # This will trigger the on_submit method and set status to "Submitted"
		_delete_own_draft(existing_draft)

		# Refresh to get updated status and count_date from on_submit
		stock_count.reload()
		count_dt = stock_count.count_date

		time_hint = format_datetime(count_dt) if count_dt else ""
		return {
			"status": "success",
			"stock_count": stock_count.name,
			"count_date": str(count_dt) if count_dt else None,
			"count_date_formatted": time_hint or None,
			"message": _("Stock count {0} submitted. Count recorded at: {1}. Variance line(s): {2}.").format(
				stock_count.name, time_hint or _("(time pending)"), len(diff_rows)
			),
		}

	except frappe.PermissionError:
		raise
	except Exception as e:
		frappe.logger().error(f"Error in create_and_submit_pow_stock_count: {e!s}")
		return {"status": "error", "message": str(e)}


@frappe.whitelist()
def create_stock_match_entry(
	warehouse, company, session_name, items_count, pow_profile=None, request_id=None
):
	"""Create a POW Stock Count entry for when all quantities match (no differences)"""
	from warehousesuite.utils.pow_requests import run_once

	return run_once(
		request_id,
		lambda: _create_stock_match_entry(warehouse, session_name, items_count, pow_profile),
	)


def _create_stock_match_entry(warehouse, session_name, items_count, pow_profile):
	try:
		from warehousesuite.utils.pow_warehouse_scope import (
			assert_warehouses_in_scope,
			validate_pow_profile_access,
		)

		profile, allowed = validate_pow_profile_access(pow_profile, scope="source", operation="stock_count")
		assert_warehouses_in_scope([warehouse], allowed, label="Warehouse")

		existing_draft = _get_own_draft(warehouse, session_name)

		# Create new POW Stock Count for stock match
		stock_count = frappe.new_doc("POW Stock Count")
		stock_count.company = profile.company
		stock_count.warehouse = warehouse
		stock_count.status = "Submitted"  # Auto-submit since no differences
		stock_count.count_date = frappe.utils.now_datetime()
		stock_count.counted_by = frappe.session.user

		# Add a note about the stock match
		stock_count.remarks = f"Stock count completed for {items_count} items. All physical quantities match current stock levels. No discrepancies found."

		# Set POW Session ID if provided
		if session_name:
			stock_count.pow_session_id = session_name

		# Insert and submit the stock count
		stock_count.flags.ignore_draft_validation = True  # Skip draft validation during creation
		stock_count.insert()
		stock_count.submit()  # Submit immediately since submitted
		_delete_own_draft(existing_draft)
		stock_count.reload()
		count_dt = stock_count.count_date
		time_hint = format_datetime(count_dt) if count_dt else ""

		return {
			"status": "success",
			"stock_count": stock_count.name,
			"count_date": str(count_dt) if count_dt else None,
			"count_date_formatted": time_hint or None,
			"message": _("Stock verification recorded as {0}. All {1} items match. Count time: {2}.").format(
				stock_count.name, items_count, time_hint or _("(time pending)")
			),
		}

	except frappe.PermissionError:
		raise
	except Exception as e:
		frappe.logger().error(f"Error in create_stock_match_entry: {e!s}")
		return {"status": "error", "message": str(e)}


@frappe.whitelist()
def create_concerns_from_discrepancies(
	concern_data, source_document_type, source_document, pow_session_id=None, pow_profile=None
):
	"""Create stock concerns from transfer discrepancies"""
	try:
		from warehousesuite.utils.pow_warehouse_scope import (
			assert_warehouses_in_scope,
			validate_pow_profile_access,
		)

		_p, allowed = validate_pow_profile_access(pow_profile, scope="source")
		if source_document_type == "Stock Entry" and source_document:
			dest_wh = frappe.db.get_value(
				"Stock Entry", source_document, "custom_for_which_warehouse_to_transfer"
			)
			if dest_wh:
				assert_warehouses_in_scope([dest_wh], allowed, label="Destination warehouse")

		from warehousesuite.warehousesuite.utils.validation import create_api_response, validate_concern_data

		concern_data = frappe.parse_json(concern_data)

		# Validate concern data
		validation_result = validate_concern_data(concern_data)

		if not validation_result.is_valid:
			return create_api_response(validation_result)

		company = _p.company
		if source_document_type == "Stock Entry" and source_document:
			company = frappe.db.get_value("Stock Entry", source_document, "company") or company

		# Create concern for the entire stock entry
		concern = frappe.new_doc("POW Stock Concern")
		concern.company = company
		concern.concern_type = concern_data.get("concern_type", "Quantity Mismatch")
		concern.priority = concern_data.get("priority", "Medium")
		concern.source_document_type = source_document_type
		concern.source_document = source_document
		concern.pow_session_id = pow_session_id
		concern.concern_description = concern_data.get(
			"concern_description", f"Concern raised for {source_document_type}: {source_document}"
		)
		concern.receiver_notes = concern_data.get("receiver_notes", "")

		# Validate concern before insert
		concern.validate()

		# Insert and submit the concern
		concern.insert()
		concern.submit()

		# Commit the transaction
		frappe.db.commit()

		return {
			"status": "success",
			"concern_ids": [concern.name],
			"message": f"Stock concern created successfully: {concern.name}",
		}

	except frappe.PermissionError:
		raise
	except Exception as e:
		frappe.logger().error(f"Error creating concern: {e!s}")
		return {
			"status": "error",
			"message": "An error occurred while creating the concern. Please try again.",
		}


@frappe.whitelist()
def get_item_inquiry_data(item_code, allowed_warehouses=None, pow_profile=None):
	"""Get comprehensive item information for inquiry modal.

	Derives warehouse scope server-side from ``pow_profile`` (source scope).
	The ``allowed_warehouses`` argument is ignored; kept so older clients do not break.
	"""
	try:
		from warehousesuite.utils.pow_warehouse_scope import validate_pow_profile_access

		_p, allowed_warehouses = validate_pow_profile_access(pow_profile, scope="source")

		item = frappe.get_doc("Item", item_code)

		item_data = {
			"item_code": item.name,
			"item_name": item.item_name,
			"item_group": item.item_group,
			"description": item.description,
			"image": item.image,
			"brand": item.brand,
			"stock_uom": item.stock_uom,
			"weight": item.weight_per_unit or 0,
			"weight_uom": item.weight_uom or "",
			"disabled": item.disabled,
			"has_variants": item.has_variants,
			"variant_of": item.variant_of,
			"is_stock_item": item.is_stock_item,
		}

		# Get barcodes
		barcodes = frappe.get_all(
			"Item Barcode",
			filters={"parent": item_code},
			fields=["barcode", "barcode_type", "uom"],
			order_by="idx",
		)
		item_data["barcodes"] = barcodes

		# Get UOM conversions
		uom_conversions = []
		if item.uoms:
			for uom_entry in item.uoms:
				uom_conversions.append(
					{"uom": uom_entry.uom, "conversion_factor": uom_entry.conversion_factor}
				)
		item_data["uom_conversions"] = uom_conversions

		stock_info = []
		warehouse_filter = {"item_code": item_code}

		if allowed_warehouses:
			if isinstance(allowed_warehouses, str):
				allowed_warehouses = frappe.parse_json(allowed_warehouses)
			warehouse_filter["warehouse"] = ["in", allowed_warehouses]
		else:
			warehouse_filter["warehouse"] = ["in", []]

		bins = frappe.get_all(
			"Bin",
			filters=warehouse_filter,
			fields=["warehouse", "actual_qty", "ordered_qty", "planned_qty", "reserved_qty", "projected_qty"],
			order_by="warehouse",
		)

		for bin_data in bins:
			# Get warehouse type
			warehouse_type = (
				frappe.db.get_value("Warehouse", bin_data.warehouse, "warehouse_type") or "Standard"
			)

			stock_info.append(
				{
					"warehouse": bin_data.warehouse,
					"warehouse_type": warehouse_type,
					"actual_qty": bin_data.actual_qty or 0,
					"ordered_qty": bin_data.ordered_qty or 0,
					"planned_qty": bin_data.planned_qty or 0,
					"reserved_qty": bin_data.reserved_qty or 0,
					"projected_qty": bin_data.projected_qty or 0,
					"available_qty": (bin_data.actual_qty or 0) - (bin_data.reserved_qty or 0),
				}
			)

		item_data["stock_info"] = stock_info

		# Calculate total stock across allowed warehouses only
		total_stock = sum(s["actual_qty"] for s in stock_info)
		total_available = sum(s["available_qty"] for s in stock_info)
		item_data["total_stock"] = total_stock
		item_data["total_available"] = total_available

		# Get item attributes if any
		attributes = []
		if hasattr(item, "attributes") and item.attributes:
			for attr in item.attributes:
				attributes.append({"attribute": attr.attribute, "attribute_value": attr.attribute_value})
		item_data["attributes"] = attributes

		# Get supplier information
		suppliers = frappe.get_all(
			"Item Supplier",
			filters={"parent": item_code},
			fields=["supplier", "supplier_part_no"],
			order_by="idx",
			limit=5,
		)
		item_data["suppliers"] = suppliers

		return {"status": "success", "data": item_data}

	except frappe.PermissionError:
		raise
	except Exception as e:
		frappe.logger().error(f"Error getting item inquiry data: {e!s}")
		return {"status": "error", "message": str(e)}


@frappe.whitelist()
def get_company_info_for_labels(company=None, address_name=None):
	"""Get company information from WMS Settings and Company doctype for label printing"""
	try:
		company_info = {
			"company_name": "",
			"address": "",
			"email": "",
			"customer_care_number": "",
			"website": "",
		}

		# Get company (use provided or default)
		if not company:
			company = frappe.defaults.get_global_default("company")
		if not company:
			company = frappe.db.get_single_value("Global Defaults", "default_company")

		if company:
			# Get company name
			company_info["company_name"] = frappe.db.get_value("Company", company, "company_name") or company

			# Get company address (use provided address or default)
			from frappe.contacts.doctype.address.address import get_default_address, render_address

			if address_name:
				try:
					address_doc = frappe.get_doc("Address", address_name)
					# Verify address is linked to the company
					linked_companies = [
						link.link_name for link in address_doc.links if link.link_doctype == "Company"
					]
					if company in linked_companies:
						company_info["address"] = render_address(address_doc, check_permissions=False) or ""
				except Exception:
					pass

			# If no address set, get default
			if not company_info["address"]:
				company_address = get_default_address("Company", company)
				if company_address:
					address_doc = frappe.get_doc("Address", company_address)
					company_info["address"] = render_address(address_doc, check_permissions=False) or ""

			# Get company website if available
			company_website = frappe.db.get_value("Company", company, "website")
			if company_website:
				company_info["website"] = company_website

		# Get WMS Settings for email and customer care
		if frappe.db.exists("WMSuite Settings"):
			wms_settings = frappe.get_single("WMSuite Settings")
			company_info["email"] = getattr(wms_settings, "company_email", "") or "Not Available"
			company_info["customer_care_number"] = (
				getattr(wms_settings, "customer_care_number", "") or "Not Available"
			)
			company_info["website"] = getattr(wms_settings, "company_website", "") or company_info.get(
				"website", "Not Available"
			)
		else:
			company_info["email"] = "Not Available"
			company_info["customer_care_number"] = "Not Available"
			if not company_info.get("website"):
				company_info["website"] = "Not Available"

		return company_info

	except Exception as e:
		frappe.logger().error(f"Error getting company info for labels: {e!s}")
	return {
		"company_name": "Not Available",
		"address": "Not Available",
		"email": "Not Available",
		"customer_care_number": "Not Available",
		"website": "Not Available",
	}


@frappe.whitelist()
def analyze_print_format_variables(print_format_name):
	"""Analyze print format raw_commands to detect which variables are used"""
	try:
		print_format_doc = frappe.get_doc("Print Format", print_format_name)

		if not print_format_doc.raw_printing or not print_format_doc.raw_commands:
			return {"uses_selected_uom": False, "uses_company_info": False, "uses_company_address": False}

		raw_commands = print_format_doc.raw_commands or ""

		# Check for selected_uom variable usage
		uses_selected_uom = (
			"selected_uom" in raw_commands
			or "{{ selected_uom }}" in raw_commands
			or "{{selected_uom}}" in raw_commands
		)

		# Check for company_info variable usage
		uses_company_info = (
			"company_info" in raw_commands
			or "{{ company_info }}" in raw_commands
			or "{{company_info}}" in raw_commands
			or "company_name" in raw_commands
			or "{{ company_name }}" in raw_commands
			or "{{company_name}}" in raw_commands
			or "company_email" in raw_commands
			or "{{ company_email }}" in raw_commands
			or "{{company_email}}" in raw_commands
			or "customer_care_number" in raw_commands
			or "{{ customer_care_number }}" in raw_commands
			or "{{customer_care_number}}" in raw_commands
			or "company_website" in raw_commands
			or "{{ company_website }}" in raw_commands
			or "{{company_website}}" in raw_commands
		)

		return {"uses_selected_uom": uses_selected_uom, "uses_company_info": uses_company_info}
	except Exception as e:
		frappe.logger().error(f"Error analyzing print format {print_format_name}: {e!s}")
		return {"uses_selected_uom": False, "uses_company_info": False}


@frappe.whitelist()
def get_item_print_formats():
	"""Get available print formats for Item doctype"""
	try:
		print_formats = frappe.get_all(
			"Print Format",
			filters={"doc_type": "Item", "disabled": 0, "docstatus": ["<", 2]},
			fields=["name", "print_format_type", "raw_printing"],
			order_by="name",
		)

		# Only return actual print formats (no Standard option)
		formats = []
		for pf in print_formats:
			format_info = {
				"name": pf.name,
				"print_format_type": pf.print_format_type or "Standard",
				"raw_printing": pf.raw_printing or 0,
			}

			# Analyze variables used in print format if it's raw printing
			if pf.raw_printing:
				variables = analyze_print_format_variables(pf.name)
				format_info.update(variables)

			formats.append(format_info)

		return {"status": "success", "formats": formats}
	except Exception as e:
		frappe.logger().error(f"Error getting print formats: {e!s}")
		return {"status": "error", "message": str(e), "formats": []}


@frappe.whitelist()
def get_companies():
	"""Get all companies for selection"""
	try:
		# Use get_list to respect permissions - returns list of dicts
		# Note: Company doctype doesn't have a 'disabled' field
		companies = frappe.get_list(
			"Company", fields=["name", "company_name"], order_by="name", ignore_permissions=False
		)

		# If no companies found, try with get_all (might have permission issues)
		if not companies:
			companies = frappe.get_all("Company", fields=["name", "company_name"], order_by="name")

		# Format companies list - ensure all fields are present
		company_list = []
		for company in companies:
			company_name = company.get("company_name") or company.get("name") or ""
			company_code = company.get("name") or ""
			if company_code:  # Only add if we have a name
				company_list.append({"name": company_code, "company_name": company_name})

		frappe.logger().info(f"Found {len(company_list)} companies: {[c['name'] for c in company_list]}")

		# Return directly as list (Frappe will wrap it in message)
		return company_list
	except Exception as e:
		frappe.logger().error(f"Error getting companies: {e!s}")
		import traceback

		frappe.logger().error(traceback.format_exc())
		frappe.throw(f"Error getting companies: {e!s}")


@frappe.whitelist()
def generate_label_zpl(
	item_code,
	quantity=1,
	selected_barcode=None,
	selected_uom=None,
	gross_weight=None,
	company_info=None,
	print_format=None,
	selected_company=None,
):
	"""Generate ZPL code for item labels"""
	from warehousesuite.utils.pow_warehouse_scope import assert_pow_or_desk_user

	assert_pow_or_desk_user("Item")
	try:
		# Convert quantity to integer
		quantity = int(quantity) if quantity else 1

		# Get item details
		item = frappe.get_doc("Item", item_code)

		# Get barcodes
		barcodes = frappe.get_all(
			"Item Barcode",
			filters={"parent": item_code},
			fields=["barcode", "barcode_type", "uom"],
			order_by="idx",
		)

		# Get UOM conversions
		uom_conversions = []
		if item.uoms:
			for uom_entry in item.uoms:
				uom_conversions.append(
					{"uom": uom_entry.uom, "conversion_factor": uom_entry.conversion_factor}
				)

		# Find selected barcode or default to stock UOM barcode
		selected_barcode_data = None
		if selected_barcode and selected_barcode.strip():  # Only if barcode is selected and not empty
			selected_barcode_data = next((b for b in barcodes if b.barcode == selected_barcode), None)
		elif (
			barcodes and not selected_barcode
		):  # If no barcode selected but barcodes exist, default to stock UOM
			# Default to stock UOM barcode if available
			stock_uom_barcode = next((b for b in barcodes if b.uom == item.stock_uom), None)
			if stock_uom_barcode:
				selected_barcode_data = stock_uom_barcode
			else:
				selected_barcode_data = barcodes[0]  # First barcode if no stock UOM match

		# Get company info if not provided
		if not company_info:
			company_info = get_company_info_for_labels(company=selected_company)
		elif isinstance(company_info, str):
			company_info = json.loads(company_info)

		# Use selected UOM or default to stock UOM
		display_uom = selected_uom if selected_uom else item.stock_uom

		# Calculate multiplier/conversion factor for selected UOM
		multiplier = 1.0  # Default multiplier is 1 for stock UOM
		if display_uom != item.stock_uom:
			# Find conversion factor for selected UOM
			selected_uom_conversion = next(
				(conv for conv in uom_conversions if conv.get("uom") == display_uom), None
			)
			if selected_uom_conversion:
				multiplier = selected_uom_conversion.get("conversion_factor", 1.0)

		# Calculate net weight (weight_per_unit * multiplier)
		net_weight = (item.weight_per_unit or 0) * multiplier

		# Generate ZPL code - print format is required
		if print_format:
			try:
				# Get print format document
				print_format_doc = frappe.get_doc("Print Format", print_format)

				# Check if it's a raw printing format
				if print_format_doc.raw_printing and print_format_doc.raw_commands:
					# Render raw commands directly as Jinja template
					from frappe.utils.jinja import get_jenv

					# Prepare context for Jinja template
					context = {
						"doc": item,
						"item": item,
						"item_code": item.name,
						"item_name": item.item_name,
						"stock_uom": item.stock_uom,
						"selected_uom": display_uom,
						"multiplier": multiplier,
						"weight_per_unit": item.weight_per_unit or 0,
						"net_weight": net_weight,  # Net weight with multiplier applied if selected UOM is used
						"weight_uom": item.weight_uom or "",
						"gross_weight": gross_weight,
						"selected_barcode": selected_barcode_data.barcode if selected_barcode_data else None,
						"barcode": selected_barcode_data.barcode if selected_barcode_data else None,
						"quantity": quantity,
						"company_info": company_info,
						"company_name": company_info.get("company_name", ""),
						"company_address": company_info.get("address", ""),
						"company_email": company_info.get("email", ""),
						"customer_care_number": company_info.get("customer_care_number", ""),
						"company_website": company_info.get("website", ""),
					}

					# Render the raw commands template
					jenv = get_jenv()
					template = jenv.from_string(print_format_doc.raw_commands)
					single_label_zpl = template.render(context)

					# Repeat the label code for the specified quantity
					# Ensure quantity is an integer and at least 1
					quantity = max(1, int(quantity)) if quantity else 1

					# Multiply the ZPL string by quantity to repeat the label
					zpl_code = single_label_zpl * quantity

					frappe.logger().info(
						f"Generated ZPL: quantity={quantity}, single_label_length={len(single_label_zpl)}, total_zpl_length={len(zpl_code)}"
					)

					frappe.logger().info(f"Successfully rendered ZPL from print format: {print_format}")
				else:
					# Not a raw printing format - throw error as print format is required
					frappe.throw(
						f"Print format '{print_format}' is not configured for raw printing. Please enable 'Raw Printing' and add ZPL commands."
					)
			except Exception as e:
				frappe.logger().error(f"Error using print format {print_format}: {e!s}")
				import traceback

				frappe.logger().error(traceback.format_exc())
				frappe.throw(f"Error generating ZPL from print format '{print_format}': {e!s}")
		else:
			# Print format is required
			frappe.throw("Print format is required. Please select a print format.")

		return {
			"status": "success",
			"zpl_code": zpl_code,
			"item_data": {
				"item_code": item.name,
				"item_name": item.item_name,
				"stock_uom": item.stock_uom,
				"weight": item.weight_per_unit or 0,
				"weight_uom": item.weight_uom or "",
				"barcodes": barcodes,
				"selected_barcode": selected_barcode_data,
				"selected_uom": display_uom,
			},
		}

	except Exception as e:
		frappe.logger().error(f"Error generating label ZPL: {e!s}")
		return {"status": "error", "message": str(e)}


def generate_zpl_label(
	item, barcode_data, uom_conversions, quantity, selected_uom=None, gross_weight=None, company_info=None
):
	"""Generate ZPL code for a single label matching the label design"""
	# Ensure quantity is an integer
	quantity = int(quantity) if quantity else 1

	# Default values
	company_info = company_info or {}
	company_name = company_info.get("company_name", "Not Available")
	company_address = company_info.get("address", "Not Available")
	company_email = company_info.get("email", "Not Available")
	customer_care = company_info.get("customer_care_number", "Not Available")
	company_website = company_info.get("website", "Not Available")

	# Net weight text
	net_weight_text = "Optional"
	if item.weight_per_unit and item.weight_per_unit > 0:
		net_weight_text = f"{item.weight_per_unit} {item.weight_uom or 'Gram'}"

	# Gross weight text
	gross_weight_text = "Optional"
	if gross_weight:
		gross_weight_text = f"{gross_weight} {item.weight_uom or 'Gram'}"

	# Item name
	item_name = item.item_name or item.name

	# UOM display
	display_uom = selected_uom if selected_uom else item.stock_uom

	# Pack details
	pack_details = f"Packed in {display_uom}"

	# Format address for display (remove HTML tags if present)
	address_display = re.sub("<[^<]+?>", "", company_address) if company_address else "Not Available"
	# Clean up address - take first few lines
	address_lines = [line.strip() for line in address_display.split("\n") if line.strip()][:3]
	address_display = "\n".join(address_lines) if address_lines else "Not Available"

	# Generate ZPL code based on whether barcode is available
	if barcode_data:
		# Format with barcode - matching the label design from image
		zpl_code = f"""^XA

^FX Top section with company name
^CF0,40
^FO50,20^FD{company_name}^FS

^FX Main section with item details
^CF0,50
^FO50,70^FDITEM CODE:^FS
^CF0,60
^FO50,120^FD{item.name}^FS

^CF0,30
^FO50,190^FDUOM: {display_uom}^FS
^FO50,220^FDPer Unit^FS

^FO50,260^FDNW: {net_weight_text}^FS
^FO50,290^FDGW (Approx): {gross_weight_text}^FS

^CF0,35
^FO50,330^FDITEM NAME:^FS
^CF0,30
^FO50,370^FD{item_name}^FS

^FO50,410^FDPACK DETAILS:^FS
^FO50,440^FD{pack_details}^FS

^FX Consumer information section
^CF0,25
^FO50,490^FDFor consumer complaints & feedback^FS
^FO50,520^FDPlease contact us on above mentioned address or^FS
^FO50,550^FDCustomer Care No.: {customer_care}^FS
^FO50,580^FDE-Mail: {company_email}^FS
^FO50,610^FDWebsite: {company_website}^FS

^FX Barcode at bottom
^FO50,680
^BCN,60,Y,N,N
^FD{barcode_data.barcode}^FS

^XZ"""
	else:
		# Format without barcode
		zpl_code = f"""^XA

^FX Top section with company name
^CF0,40
^FO50,20^FD{company_name}^FS

^FX Main section with item details
^CF0,50
^FO50,70^FDITEM CODE:^FS
^CF0,60
^FO50,120^FD{item.name}^FS

^CF0,30
^FO50,190^FDUOM: {display_uom}^FS
^FO50,220^FDPer Unit^FS

^FO50,260^FDNW: {net_weight_text}^FS
^FO50,290^FDGW (Approx): {gross_weight_text}^FS

^CF0,35
^FO50,330^FDITEM NAME:^FS
^CF0,30
^FO50,370^FD{item_name}^FS

^FO50,410^FDPACK DETAILS:^FS
^FO50,440^FD{pack_details}^FS

^FX Consumer information section
^CF0,25
^FO50,490^FDFor consumer complaints & feedback^FS
^FO50,520^FDPlease contact us on above mentioned address or^FS
^FO50,550^FDCustomer Care No.: {customer_care}^FS
^FO50,580^FDE-Mail: {company_email}^FS
^FO50,610^FDWebsite: {company_website}^FS

^XZ"""

	# Repeat for quantity
	return zpl_code * quantity


@frappe.whitelist()
def get_available_boms():
	"""Get available BOMs for Material Request"""
	try:
		boms = frappe.get_list(
			"BOM",
			filters={"is_active": 1, "is_default": 1},
			fields=["name", "item", "item_name"],
			order_by="item_name",
			limit_page_length=0,
		)

		return boms

	except Exception as e:
		frappe.logger().error(f"Error getting available BOMs: {e!s}")
		return []


@frappe.whitelist()
def get_bom_items(bom_name, qty_to_produce=1):
	"""Get BOM items for Material Request."""
	try:
		if not frappe.has_permission("BOM", "read", bom_name):
			frappe.throw(_("Not permitted to access BOM {0}").format(bom_name), frappe.PermissionError)
		bom = frappe.get_doc("BOM", bom_name)
		items = []

		for item in bom.items:
			# Calculate required quantity based on BOM quantity and production quantity
			required_qty = (item.qty / bom.quantity) * float(qty_to_produce)

			items.append(
				{
					"item_code": item.item_code,
					"item_name": item.item_name,
					"qty": required_qty,
					"uom": item.uom,
					"description": f"From BOM: {bom_name}",
				}
			)

		return items

	except Exception as e:
		frappe.logger().error(f"Error getting BOM items: {e!s}")
		return []


@frappe.whitelist()
def create_material_request(warehouse, delivery_date, items, session_name=None, pow_profile=None):
	"""Create Material Request from POW Dashboard"""
	try:
		from warehousesuite.utils.pow_warehouse_scope import (
			assert_warehouses_in_scope,
			validate_pow_profile_access,
		)

		_p, allowed = validate_pow_profile_access(pow_profile, scope="source")
		assert_warehouses_in_scope([warehouse], allowed, label="Warehouse")

		# Validate inputs
		if not warehouse:
			return {"status": "error", "message": "Warehouse is required"}

		if not items:
			return {"status": "error", "message": "At least one item is required"}

		# Parse items if it's a string
		if isinstance(items, str):
			items = frappe.parse_json(items)

		company = _p.company

		# Create Material Request
		material_request = frappe.new_doc("Material Request")
		material_request.material_request_type = "Purchase"
		material_request.company = company
		material_request.warehouse = warehouse
		material_request.schedule_date = delivery_date
		material_request.status = "Draft"

		# Add items
		for item_data in items:
			material_request.append(
				"items",
				{
					"item_code": item_data.get("item_code"),
					"qty": item_data.get("qty", 0),
					"uom": frappe.db.get_value("Item", item_data.get("item_code"), "stock_uom"),
					"description": item_data.get("description", ""),
					"warehouse": warehouse,
				},
			)

		# Insert and submit
		material_request.insert()
		material_request.submit()

		return {
			"status": "success",
			"material_request": material_request.name,
			"message": f"Material Request created successfully: {material_request.name}",
		}

	except frappe.PermissionError:
		raise
	except Exception as e:
		frappe.logger().error(f"Error creating Material Request: {e!s}")
		return {"status": "error", "message": str(e)}


@frappe.whitelist()
def get_pending_sent_transfers(source_warehouse=None, warehouses=None, pow_profile=None):
	"""Transfers sent from the profile's warehouses that are not fully received yet.

	``source_warehouse`` and ``warehouses`` are ignored: the profile decides the scope. They
	are kept so that older clients do not break.
	"""
	from warehousesuite.utils.pow_transit import MAYBE_PENDING_SQL, add_pending_qty
	from warehousesuite.utils.pow_warehouse_scope import validate_pow_profile_access

	_p, allowed = validate_pow_profile_access(pow_profile, scope="source")
	if not allowed:
		return []

	rows = frappe.db.sql(
		f"""
		SELECT
			se.name,
			se.posting_date,
			se.to_warehouse,
			se.owner,
			se.remarks,
			se.custom_pow_session_id AS pow_session_id,
			se.custom_for_which_warehouse_to_transfer AS final_destination,
			sei.name AS ste_detail,
			sei.item_code,
			sei.item_name,
			sei.qty,
			sei.transfer_qty,
			sei.conversion_factor,
			sei.uom
		FROM `tabStock Entry` se
		INNER JOIN `tabStock Entry Detail` sei ON se.name = sei.parent
		WHERE se.docstatus = 1
			AND se.add_to_transit = 1
			AND se.from_warehouse IN %s
			AND {MAYBE_PENDING_SQL}
		ORDER BY se.posting_date DESC, se.creation DESC, sei.idx
		""",
		(tuple(allowed),),
		as_dict=True,
	)

	transfers = {}
	for r in add_pending_qty(rows, name_field="ste_detail"):
		if r.remaining_qty <= 0:
			continue
		transfer = transfers.setdefault(
			r.name,
			{
				"name": r.name,
				"posting_date": r.posting_date,
				"to_warehouse": r.to_warehouse,
				"final_destination": r.final_destination,
				"owner": r.owner,
				"remarks": r.remarks,
				"pow_session_id": r.pow_session_id,
				"items": [],
				"total_items": 0,
				"pending_items": 0,
			},
		)
		transfer["items"].append(
			{
				"item_code": r.item_code,
				"item_name": r.item_name,
				"qty": r.qty,
				"transferred_qty": r.transferred_qty,
				"remaining_qty": r.remaining_qty,
				"uom": r.uom,
			}
		)
		transfer["pending_items"] += 1
		transfer["total_items"] += 1

	return list(transfers.values())


@frappe.whitelist()
def get_warehouse_analytics(pow_profile=None):
	"""Warehouse-level analytics: transfer acceptance times and stock count variance.

	Args:
		pow_profile: POW Profile name. When set, restricts to target warehouses
			on that profile (+ descendants). Asserts user is on the profile.
	"""
	from datetime import datetime, timedelta

	now = datetime.now()
	d7 = now - timedelta(days=7)
	d30 = now - timedelta(days=30)
	d180 = now - timedelta(days=180)

	if not pow_profile:
		frappe.throw("pow_profile is required", frappe.PermissionError)

	from warehousesuite.utils.pow_warehouse_scope import (
		assert_user_on_pow_profile,
		get_pow_profile_source_warehouse_scope,
	)

	assert_user_on_pow_profile(pow_profile)
	wh_list = get_pow_profile_source_warehouse_scope(pow_profile)
	wh_list = [w.strip() for w in (wh_list or []) if w and w.strip()]
	if not wh_list:
		return {
			"transfer_stats": [],
			"stock_count_stats": [],
			"hourly_heatmap": [],
			"concern_rates": [],
			"daily_volumes": [],
		}

	# Use `IN %s` with a tuple — pymysql expands the tuple inline at bind
	# time, so the SQL strings stay literal (no f-string / .format on SQL).
	wh_tuple = tuple(wh_list)

	transfer_stats = frappe.db.sql(
		"""
		SELECT
			send.custom_for_which_warehouse_to_transfer AS warehouse,
			COUNT(*) AS total_transfers,
			ROUND(AVG(TIMESTAMPDIFF(MINUTE, send.creation, recv.creation)), 1) AS avg_mins_all,
			ROUND(AVG(CASE WHEN send.creation >= %s THEN TIMESTAMPDIFF(MINUTE, send.creation, recv.creation) END), 1) AS avg_mins_6m,
			ROUND(AVG(CASE WHEN send.creation >= %s THEN TIMESTAMPDIFF(MINUTE, send.creation, recv.creation) END), 1) AS avg_mins_30d,
			ROUND(AVG(CASE WHEN send.creation >= %s THEN TIMESTAMPDIFF(MINUTE, send.creation, recv.creation) END), 1) AS avg_mins_7d,
			COUNT(CASE WHEN send.creation >= %s THEN 1 END) AS count_6m,
			COUNT(CASE WHEN send.creation >= %s THEN 1 END) AS count_30d,
			COUNT(CASE WHEN send.creation >= %s THEN 1 END) AS count_7d,
			ROUND(MIN(CASE WHEN send.creation >= %s THEN TIMESTAMPDIFF(MINUTE, send.creation, recv.creation) END), 1) AS min_mins_30d,
			ROUND(MAX(CASE WHEN send.creation >= %s THEN TIMESTAMPDIFF(MINUTE, send.creation, recv.creation) END), 1) AS max_mins_30d
		FROM `tabStock Entry` recv
		INNER JOIN `tabStock Entry` send ON recv.outgoing_stock_entry = send.name
		WHERE send.add_to_transit = 1
			AND recv.docstatus = 1
			AND send.docstatus = 1
			AND send.custom_for_which_warehouse_to_transfer IS NOT NULL
			AND send.custom_for_which_warehouse_to_transfer != ''
			AND send.custom_for_which_warehouse_to_transfer IN %s
		GROUP BY send.custom_for_which_warehouse_to_transfer
		ORDER BY count_30d DESC
	""",
		(d180, d30, d7, d180, d30, d7, d30, d30, wh_tuple),
		as_dict=True,
	)

	from warehousesuite.utils.pow_transit import MAYBE_PENDING_SQL, add_pending_qty

	pending_rows = frappe.db.sql(
		f"""
		SELECT
			se.name,
			se.custom_for_which_warehouse_to_transfer AS warehouse,
			sei.name AS ste_detail,
			sei.qty,
			sei.transfer_qty,
			sei.conversion_factor
		FROM `tabStock Entry` se
		INNER JOIN `tabStock Entry Detail` sei ON se.name = sei.parent
		WHERE se.add_to_transit = 1
			AND se.docstatus = 1
			AND {MAYBE_PENDING_SQL}
			AND (se.outgoing_stock_entry IS NULL OR se.outgoing_stock_entry = '')
			AND se.custom_for_which_warehouse_to_transfer IN %s
		""",
		(wh_tuple,),
		as_dict=True,
	)
	pending_names = {}
	for r in add_pending_qty(pending_rows, name_field="ste_detail"):
		if r.remaining_qty > 0:
			pending_names.setdefault(r.warehouse, set()).add(r.name)
	pending_map = {warehouse: len(names) for warehouse, names in pending_names.items()}

	for row in transfer_stats:
		row["pending_count"] = pending_map.get(row["warehouse"], 0)

	stock_count_stats = frappe.db.sql(
		"""
		SELECT
			sc.warehouse,
			COUNT(DISTINCT sc.name) AS total_counts,
			COUNT(sci.name) AS total_items_counted,
			SUM(CASE WHEN sci.difference != 0 THEN 1 ELSE 0 END) AS items_with_variance,
			ROUND(SUM(ABS(sci.difference)), 2) AS total_abs_variance,
			ROUND(AVG(ABS(sci.difference)), 2) AS avg_abs_variance,
			MAX(sc.creation) AS last_count_date
		FROM `tabPOW Stock Count` sc
		INNER JOIN `tabPOW Stock Count Item` sci ON sci.parent = sc.name
		WHERE sc.docstatus = 1
			AND sc.warehouse IN %s
		GROUP BY sc.warehouse
		ORDER BY total_counts DESC
	""",
		(wh_tuple,),
		as_dict=True,
	)

	for row in stock_count_stats:
		row["last_count_date"] = str(row["last_count_date"]) if row.get("last_count_date") else None
		row["accuracy_pct"] = (
			round((1 - (row["items_with_variance"] or 0) / row["total_items_counted"]) * 100, 1)
			if row["total_items_counted"]
			else 0
		)

	hourly_heatmap = frappe.db.sql(
		"""
		SELECT
			HOUR(send.creation) AS hour,
			COUNT(*) AS count
		FROM `tabStock Entry` send
		WHERE send.add_to_transit = 1
			AND send.docstatus = 1
			AND send.creation >= %s
			AND send.custom_for_which_warehouse_to_transfer IS NOT NULL
			AND send.custom_for_which_warehouse_to_transfer IN %s
		GROUP BY HOUR(send.creation)
		ORDER BY hour
	""",
		(d30, wh_tuple),
		as_dict=True,
	)

	concern_rates = frappe.db.sql(
		"""
		SELECT
			send.custom_for_which_warehouse_to_transfer AS warehouse,
			COUNT(DISTINCT send.name) AS total_transfers,
			COUNT(DISTINCT sc.source_document) AS transfers_with_concerns
		FROM `tabStock Entry` send
		LEFT JOIN `tabPOW Stock Concern` sc
			ON sc.source_document = send.name
			AND sc.source_document_type = 'Stock Entry'
			AND sc.docstatus = 1
		WHERE send.add_to_transit = 1
			AND send.docstatus = 1
			AND send.creation >= %s
			AND send.custom_for_which_warehouse_to_transfer IS NOT NULL
			AND send.custom_for_which_warehouse_to_transfer IN %s
		GROUP BY send.custom_for_which_warehouse_to_transfer
		ORDER BY transfers_with_concerns DESC
	""",
		(d30, wh_tuple),
		as_dict=True,
	)

	for row in concern_rates:
		row["concern_pct"] = (
			round((row["transfers_with_concerns"] / row["total_transfers"]) * 100, 1)
			if row["total_transfers"]
			else 0
		)

	daily_volumes = frappe.db.sql(
		"""
		SELECT
			send.custom_for_which_warehouse_to_transfer AS warehouse,
			DATE(send.creation) AS day,
			COUNT(*) AS count
		FROM `tabStock Entry` send
		WHERE send.add_to_transit = 1
			AND send.docstatus = 1
			AND send.creation >= %s
			AND send.custom_for_which_warehouse_to_transfer IS NOT NULL
			AND send.custom_for_which_warehouse_to_transfer IN %s
		GROUP BY send.custom_for_which_warehouse_to_transfer, DATE(send.creation)
		ORDER BY send.custom_for_which_warehouse_to_transfer, day
	""",
		(d30, wh_tuple),
		as_dict=True,
	)

	for row in daily_volumes:
		row["day"] = str(row["day"])

	return {
		"transfer_stats": transfer_stats,
		"stock_count_stats": stock_count_stats,
		"hourly_heatmap": hourly_heatmap,
		"concern_rates": concern_rates,
		"daily_volumes": daily_volumes,
	}


@frappe.whitelist()
def create_pow_barcode_generation(
	item_code, mode, batch_no=None, existing_batch=None, manufacturing_date=None, expiry_date=None
):
	"""Create and submit a Barcode Generation Tool doc to generate pre-batches"""
	doc = frappe.new_doc("Barcode Generation Tool")
	doc.item_code = item_code
	doc.mode = mode
	if mode == "New Pre-Batch":
		doc.batch_no = batch_no
	else:
		doc.existing_batch = existing_batch

	doc.manufacturing_date = manufacturing_date
	doc.expiry_date = expiry_date

	doc.insert()
	doc.submit()
	return doc.name
