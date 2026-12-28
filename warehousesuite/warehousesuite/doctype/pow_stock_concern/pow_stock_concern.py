import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, now_datetime, nowtime, today


class POWStockConcern(Document):
	def validate(self):
		if not self.reported_by:
			self.reported_by = frappe.session.user
		if not self.reported_date:
			self.reported_date = now_datetime()

	def before_submit(self):
		self.status = "Open"

	def on_submit(self):
		self.create_assignment_notification()

	def create_assignment_notification(self):
		try:
			managers = frappe.get_all(
				"User",
				filters={"enabled": 1},
				or_filters=[
					["Has Role", "role", "=", "POW Manager"],
					["Has Role", "role", "=", "Stock User"],
				],
				pluck="name",
			)
			if not managers:
				managers = ["Administrator"]

			frappe.get_doc(
				{
					"doctype": "ToDo",
					"description": f"Stock Concern: {self.name} - {self.source_document}",
					"reference_type": "POW Stock Concern",
					"reference_name": self.name,
					"assigned_by": frappe.session.user,
					"assigned_to": managers[0],
					"priority": "Medium",
					"status": "Open",
				}
			).insert(ignore_permissions=True)
		except Exception as e:
			frappe.log_error(f"Error creating assignment for POW Stock Concern {self.name}: {e}")

	def get_concern_warehouses(self):
		"""Derive warehouses from the linked Stock Entry."""
		if self.source_document_type != "Stock Entry" or not self.source_document:
			return []
		try:
			se = frappe.db.get_value(
				"Stock Entry",
				self.source_document,
				["from_warehouse", "to_warehouse", "custom_for_which_warehouse_to_transfer"],
				as_dict=True,
			)
			if not se:
				return []
			warehouses = set()
			for w in [se.from_warehouse, se.to_warehouse, se.custom_for_which_warehouse_to_transfer]:
				if w:
					warehouses.add(w)
			return list(warehouses)
		except Exception:
			return []

	def can_change_status(self):
		"""POW Profile-based permission check.

		Rules:
		  1. DENY sender (Stock Entry owner) — always.
		  2. ALLOW if user's POW Profile has "POW Stock Concern" in Allowed
		     Operations AND any of the concern's warehouses is in the user's
		     Warehouses Allowed (source_warehouse). Direct match only, no
		     descendant tree walking.
		"""
		current_user = frappe.session.user

		# Always allow Administrator
		if current_user == "Administrator":
			return True

		# DENY sender — the person who created the Stock Entry
		if self.source_document_type == "Stock Entry" and self.source_document:
			try:
				se_owner = frappe.db.get_value("Stock Entry", self.source_document, "owner")
				if se_owner == current_user:
					return False
			except Exception:
				pass

		# Find user's POW Profile(s) that have Stock Concern allowed
		profiles = frappe.get_all(
			"POW Profile User",
			filters={"user": current_user},
			fields=["parent"],
		)
		if not profiles:
			return False

		concern_warehouses = set(self.get_concern_warehouses())
		if not concern_warehouses:
			# No warehouse to scope against — fall back to profile-has-operation check
			return _profile_has_stock_concern_operation(profiles)

		for row in profiles:
			profile_name = row.parent
			profile = frappe.get_cached_doc("POW Profile", profile_name)

			if not profile or profile.disabled:
				continue

			# Check stock_concern is enabled on profile
			if not getattr(profile, "stock_concern", 0):
				continue

			# Check warehouse overlap — direct match, no descendants
			allowed_warehouses = {
				(r.warehouse or "").strip()
				for r in (profile.source_warehouse or [])
				if (r.warehouse or "").strip()
			}
			if concern_warehouses & allowed_warehouses:
				return True

		return False


def _profile_has_stock_concern_operation(profiles):
	"""Check if any of the user's profiles has stock_concern enabled."""
	for row in profiles:
		profile = frappe.get_cached_doc("POW Profile", row.parent)
		if profile and not profile.disabled and getattr(profile, "stock_concern", 0):
			return True
	return False


@frappe.whitelist()
def can_change_status(concern_name):
	try:
		concern = frappe.get_doc("POW Stock Concern", concern_name)
		return concern.can_change_status()
	except Exception as e:
		frappe.log_error(f"Error checking status permission for {concern_name}: {e}")
		return False


@frappe.whitelist()
def update_concern_status(concern_name, new_status, resolver_notes=None):
	try:
		concern = frappe.get_doc("POW Stock Concern", concern_name)

		if not concern.can_change_status():
			current_user = frappe.session.user
			msg = _("You don't have permission to change the status of this concern.")

			if concern.source_document_type == "Stock Entry" and concern.source_document:
				try:
					se_owner = frappe.db.get_value("Stock Entry", concern.source_document, "owner")
					if se_owner == current_user:
						msg = _("You cannot resolve concerns from transfers you created.")
				except Exception:
					pass

			return {"status": "error", "message": msg}

		valid_transitions = {
			"Open": ["Resolve Will Receive", "Resolve Reverted", "Resolve Partial"],
		}

		if concern.status not in valid_transitions or new_status not in valid_transitions.get(
			concern.status, []
		):
			return {
				"status": "error",
				"message": _("Invalid status transition from '{0}' to '{1}'").format(
					concern.status, new_status
				),
			}

		update_fields = {
			"status": new_status,
			"resolved_by": frappe.session.user,
			"resolved_date": now_datetime(),
		}
		if resolver_notes:
			update_fields["resolver_notes"] = resolver_notes

		frappe.db.set_value("POW Stock Concern", concern_name, update_fields, update_modified=False)
		close_todo_assignment(concern_name)

		return {"status": "success", "message": _("Concern resolved as '{0}'").format(new_status)}

	except Exception as e:
		frappe.log_error(f"Error updating POW Stock Concern status: {e}")
		return {"status": "error", "message": str(e)}


def close_todo_assignment(concern_name):
	try:
		todos = frappe.get_all(
			"ToDo",
			filters={"reference_type": "POW Stock Concern", "reference_name": concern_name, "status": "Open"},
		)
		for todo in todos:
			frappe.db.set_value("ToDo", todo.name, "status", "Closed")
	except Exception as e:
		frappe.log_error(f"Error closing ToDo for POW Stock Concern {concern_name}: {e}")


@frappe.whitelist()
def get_concern_status_options(concern_name):
	try:
		concern = frappe.get_doc("POW Stock Concern", concern_name)
		valid_transitions = {
			"Open": ["Resolve Will Receive", "Resolve Reverted", "Resolve Partial"],
		}
		return valid_transitions.get(concern.status, [])
	except Exception as e:
		frappe.log_error(f"Error getting status options for {concern_name}: {e}")
		return []


@frappe.whitelist()
def get_source_entry_items(concern_name):
	"""Get items from the source Stock Entry for revert selection.

	Returns list of items with item_code, item_name, qty, uom, stock_uom,
	s_warehouse (transit), t_warehouse (original source for reverse).
	"""
	concern = frappe.get_doc("POW Stock Concern", concern_name)

	if not concern.can_change_status():
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	if concern.source_document_type != "Stock Entry" or not concern.source_document:
		return []

	from warehousesuite.utils.pow_transit import get_pending_rows

	se = frappe.get_doc("Stock Entry", concern.source_document)
	# Only what is still on the way can be sent back, in the unit of the row.
	result = [
		{
			"ste_detail": row.name,
			"item_code": row.item_code,
			"item_name": row.item_name,
			"batch_no": row.batch_no,
			"qty": row.remaining_qty,
			"transfer_qty": row.pending_stock_qty,
			"uom": row.uom,
			"stock_uom": row.stock_uom,
			"conversion_factor": row.conversion_factor,
			"s_warehouse": row.s_warehouse,
			"t_warehouse": row.t_warehouse,
			"valuation_rate": row.valuation_rate or 0,
		}
		for row in get_pending_rows(se.name)
		if row.remaining_qty > 0
	]

	transit_wh = se.to_warehouse
	source_wh = se.from_warehouse
	if (not transit_wh or not source_wh) and se.items:
		first = se.items[0]
		transit_wh = transit_wh or first.t_warehouse
		source_wh = source_wh or first.s_warehouse

	return {
		"items": result,
		"from_warehouse": source_wh,
		"to_warehouse": transit_wh,
		"transit_warehouse": transit_wh,
		"source_warehouse": source_wh,
		"company": se.company,
	}


@frappe.whitelist()
def create_revert_transfer(concern_name, items, resolver_notes=None):
	"""Create a reverse Stock Entry: transit → original source warehouse.

	Args:
		concern_name: POW Stock Concern name
		items: JSON array of {ste_detail, item_code, qty, uom}, qty in the unit of the row.
			Without ste_detail the quantity is spread over the rows of that item.
		resolver_notes: optional notes

	Returns:
		dict with status, stock_entry name, concern status
	"""
	from warehousesuite.utils.pow_requests import lock_document
	from warehousesuite.utils.pow_transit import get_pending_rows

	# Locked, so that two people (or two taps) cannot both send the same stock back.
	lock_document("POW Stock Concern", concern_name)
	concern = frappe.get_doc("POW Stock Concern", concern_name)

	if not concern.can_change_status():
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	if concern.status != "Open":
		return {"status": "error", "message": _("Concern is not Open")}

	if concern.source_document_type != "Stock Entry" or not concern.source_document:
		return {"status": "error", "message": _("No source Stock Entry linked")}

	if isinstance(items, str):
		items = frappe.parse_json(items)

	if not items:
		return {"status": "error", "message": _("No items selected for revert")}

	frappe.db.get_value("Stock Entry", concern.source_document, "name", for_update=True)
	original_se = frappe.get_doc("Stock Entry", concern.source_document)
	pending = [r for r in get_pending_rows(original_se.name) if r.remaining_qty > 0]
	revert = _allocate_revert(items, pending)
	if not revert:
		return {"status": "error", "message": _("No valid items to revert")}

	first = revert[0][0]
	transit_wh = original_se.to_warehouse or first.t_warehouse
	source_wh = original_se.from_warehouse or first.s_warehouse
	if not transit_wh or not source_wh:
		return {
			"status": "error",
			"message": _("Cannot determine transit/source warehouses. SE {0}: from={1}, to={2}").format(
				original_se.name, original_se.from_warehouse, original_se.to_warehouse
			),
		}

	# Direct transfer, NOT through transit. Linked to the outward SE, so ERPNext counts it there.
	se = frappe.new_doc("Stock Entry")
	se.stock_entry_type = "Material Transfer"
	se.company = original_se.company
	se.from_warehouse = transit_wh
	se.to_warehouse = source_wh
	se.add_to_transit = 0
	se.outgoing_stock_entry = original_se.name
	se.posting_date = today()
	se.posting_time = nowtime()
	se.pow_stock_concern = concern_name
	se.remarks = _("Revert transfer for concern {0}").format(concern_name)

	for row, qty in revert:
		cf = flt(row.conversion_factor) or 1.0
		item = {
			"item_code": row.item_code,
			"item_name": row.item_name,
			"qty": qty,
			"transfer_qty": flt(qty * cf),
			"uom": row.uom,
			"stock_uom": row.stock_uom,
			"conversion_factor": cf,
			"s_warehouse": row.t_warehouse or transit_wh,
			"t_warehouse": row.s_warehouse or source_wh,
			"basic_rate": flt(row.valuation_rate),
			"valuation_rate": flt(row.valuation_rate),
			"allow_zero_valuation_rate": 1 if not row.valuation_rate else 0,
			"against_stock_entry": original_se.name,
			"ste_detail": row.name,
		}
		if row.batch_no or row.serial_no:
			item.update(batch_no=row.batch_no, serial_no=row.serial_no, use_serial_batch_fields=1)
		se.append("items", item)

	se.insert(ignore_permissions=True)
	se.submit()

	left_over = sum(r.remaining_qty for r in pending) - sum(qty for _row, qty in revert)
	new_status = "Resolve Reverted" if left_over < 0.0001 else "Resolve Partial"
	update_fields = {
		"status": new_status,
		"pow_revert_stock_entry": se.name,
		"resolved_by": frappe.session.user,
		"resolved_date": now_datetime(),
	}
	if resolver_notes:
		update_fields["resolver_notes"] = resolver_notes

	# Same transaction as the transfer: a concern left Open could be reverted a second time.
	frappe.db.set_value("POW Stock Concern", concern_name, update_fields, update_modified=False)
	close_todo_assignment(concern_name)

	return {
		"status": "success",
		"stock_entry": se.name,
		"concern_status": new_status,
		"message": _("Revert transfer {0} created. {1} items sent back to {2}").format(
			se.name, len(se.items), source_wh
		),
	}


def _allocate_revert(items, pending):
	"""Match the requested quantities to the shipment rows; refuse more than is still in transit.

	Returns:
		list of (shipment row, qty in the unit of the row)
	"""
	taken = {}
	for data in items:
		wanted = flt(data.get("qty"))
		if wanted <= 0:
			continue
		rows = [
			r
			for r in pending
			if r.item_code == data.get("item_code") and data.get("ste_detail") in (None, "", r.name)
		]
		if not data.get("ste_detail") and len({r.uom for r in rows}) > 1:
			frappe.throw(
				_("Item {0} was sent in different units. Refresh and choose the row.").format(
					data.get("item_code")
				)
			)
		for row in rows:
			qty = min(wanted, flt(row.remaining_qty - taken.get(row.name, 0), 6))
			if qty > 0:
				taken[row.name] = flt(taken.get(row.name, 0) + qty, 6)
				wanted = flt(wanted - qty, 6)
		if wanted > 0.0001:
			frappe.throw(
				_("Item {0}: {1} more than what is still in transit.").format(data.get("item_code"), wanted)
			)
	return [(r, taken[r.name]) for r in pending if taken.get(r.name)]


@frappe.whitelist()
def create_stock_concern_from_transfer(
	concern_data, source_document_type, source_document, pow_session_id=None
):
	try:
		concern_data = frappe.parse_json(concern_data)

		company = frappe.defaults.get_global_default("company")
		if not company:
			company = frappe.db.get_single_value("Global Defaults", "default_company")
		if not company:
			companies = frappe.get_all("Company", limit=1, pluck="name")
			company = companies[0] if companies else None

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

		concern.insert()
		concern.submit()

		return {
			"status": "success",
			"concern_name": concern.name,
			"message": f"Stock concern created: {concern.name}",
		}

	except Exception as e:
		frappe.log_error(f"Error creating stock concern from transfer: {e}")
		return {"status": "error", "message": str(e)}


@frappe.whitelist()
def get_concerns_for_profile(pow_profile=None, status=None):
	"""List stock concerns scoped to user's POW Profile warehouses.

	Args:
		pow_profile: POW Profile name (optional — auto-detect if omitted)
		status: filter by status (optional, default: Open)

	Returns:
		list of concern dicts with source document info
	"""
	current_user = frappe.session.user

	if pow_profile:
		from warehousesuite.utils.pow_warehouse_scope import assert_user_on_pow_profile

		profile = assert_user_on_pow_profile(pow_profile)
	else:
		profiles = frappe.get_all("POW Profile User", filters={"user": current_user}, fields=["parent"])
		if not profiles:
			return []
		profile = frappe.get_cached_doc("POW Profile", profiles[0].parent)

	# Check stock_concern is enabled on profile
	if not getattr(profile, "stock_concern", 0):
		return []

	# Get allowed warehouses — direct match only
	allowed_warehouses = [
		(r.warehouse or "").strip() for r in (profile.source_warehouse or []) if (r.warehouse or "").strip()
	]
	if not allowed_warehouses:
		return []

	# Get all open concerns
	filters = {"docstatus": 1}
	if status:
		filters["status"] = status
	else:
		filters["status"] = "Open"

	concerns = frappe.get_all(
		"POW Stock Concern",
		filters=filters,
		fields=[
			"name",
			"concern_type",
			"priority",
			"status",
			"source_document_type",
			"source_document",
			"pow_session_id",
			"concern_description",
			"receiver_notes",
			"resolver_notes",
			"reported_by",
			"reported_date",
			"resolved_by",
			"resolved_date",
			"company",
		],
		order_by="reported_date desc",
	)

	# Filter by warehouse scope
	allowed_set = set(allowed_warehouses)
	result = []
	for c in concerns:
		if c.source_document_type != "Stock Entry" or not c.source_document:
			continue
		se = frappe.db.get_value(
			"Stock Entry",
			c.source_document,
			["from_warehouse", "to_warehouse", "custom_for_which_warehouse_to_transfer", "owner"],
			as_dict=True,
		)
		if not se:
			continue
		concern_warehouses = {
			w for w in [se.from_warehouse, se.to_warehouse, se.custom_for_which_warehouse_to_transfer] if w
		}
		if not (concern_warehouses & allowed_set):
			continue

		c["source_warehouse"] = se.from_warehouse
		c["target_warehouse"] = se.custom_for_which_warehouse_to_transfer or se.to_warehouse
		c["sender"] = se.owner

		# Use the single source of truth for permission check
		concern_doc = frappe.get_doc("POW Stock Concern", c.name)
		c["can_resolve"] = concern_doc.can_change_status()

		result.append(c)

	return result
