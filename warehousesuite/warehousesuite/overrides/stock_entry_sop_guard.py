"""Stock Entry In-Transit SOP and POW Profile ownership guard.

Enforces on ``Stock Entry`` ``validate`` and ``before_submit``:
- R1 (Transit Out): Stock may only leave a Transit warehouse via a linked
  receive (``outgoing_stock_entry``) into the shipment's declared destination,
  by a maker who owns that destination warehouse, within pending qty.
- R2 (Transit In): Stock may only enter a Transit warehouse via a
  ``Material Transfer`` with ``add_to_transit = 1`` and a non-group,
  non-transit destination warehouse set.
- R3 (Ownership): Stock in a warehouse owned by an enabled POW Profile may
  only be consumed or transferred by a maker whose POW Profile owns it.
- R4 (Force In-Transit): Every inter-warehouse ``Material Transfer`` involving
  POW-controlled warehouses or a POW user must go through In-Transit. Only while the
  transit switch in WMSuite Settings is on.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

from warehousesuite.utils.pow_transit import get_received_stock_qty, is_transit_compulsory
from warehousesuite.utils.pow_warehouse_scope import get_pow_ownership_context


def validate_stock_entry_sop(doc, method=None):
	"""Validate Stock Entry against In-Transit SOP and POW Profile ownership."""
	if doc.doctype != "Stock Entry" or doc.docstatus == 2:
		return
	if frappe.flags.in_install or frappe.flags.in_migrate:
		return
	# On submit Frappe runs validate and then before_submit; check once, in before_submit.
	if method == "validate" and getattr(doc, "_action", None) == "submit":
		return

	mode, override_roles = _get_sop_settings()
	if mode not in ("Warn only", "Block"):
		return

	actors = [
		u
		for u in _get_sop_actors(doc)
		if u != "Administrator" and not (override_roles and (set(frappe.get_roles(u)) & override_roles))
	]
	if not actors:
		return

	ctx = get_pow_ownership_context()
	if _is_verified_concern_reversal(doc, ctx["transit_warehouses"]):
		return

	violations = []
	for actor in actors:
		actor_violations = _collect_sop_violations(doc, actor, ctx)
		if actor_violations and len(actors) > 1:
			violations.append(_("<b>User {0}:</b>").format(actor))
		violations.extend(actor_violations)
	if not violations:
		return

	summary = "<br>".join(violations)
	if mode == "Block":
		frappe.throw(summary, title=_("Stock Entry SOP Violation"))

	# Warn only: surface warning to user and record audit entry on submit
	frappe.msgprint(summary, title=_("Stock Entry SOP Warning"), indicator="orange", alert=True)
	if method == "before_submit":
		_log_sop_violation(doc, actors, violations)


def _log_sop_violation(doc, actors, violations):
	"""Keep a Warn only violation in SOP Violation Log for review before switching to Block."""
	log = frappe.get_doc(
		{
			"doctype": "SOP Violation Log",
			"stock_entry": doc.name,
			"purpose": doc.purpose,
			"users": ", ".join(actors),
			"posting_date": getattr(doc, "posting_date", None),
			"violations": "\n".join(frappe.utils.strip_html(v) for v in violations),
		}
	)
	# Written for floor users who cannot create this doctype; the Stock Entry may not be in DB yet.
	log.flags.ignore_permissions = True
	log.flags.ignore_links = True
	log.insert()


def _get_sop_actors(doc):
	"""Return the users whose warehouse rights must cover this Stock Entry.

	The owner is always checked. The session user (who is saving or submitting
	now) is also checked, so nobody can edit or submit someone else's draft to
	borrow their rights. The one exception is a workflow approver acting on a
	document that sits in an approval state they own (e.g. Repack "Pending
	Approval" for Accounts User) without changing any stock-relevant field.
	"""
	owner = (doc.owner or frappe.session.user or "").strip()
	session_user = (frappe.session.user or "").strip()
	actors = [owner] if owner else []
	if session_user and session_user != owner and not _is_untouched_workflow_approval(doc, session_user):
		actors.append(session_user)
	return actors


# Roles every user has; a workflow state editable by these is not an approval step.
_GENERIC_ROLES = {"All", "Guest", "Desk User"}


def _is_untouched_workflow_approval(doc, user):
	"""True when ``user`` approves ``doc`` from a restricted workflow state with rows unchanged."""
	get_before = getattr(doc, "get_doc_before_save", None)
	before = get_before() if callable(get_before) else None
	if not before:
		return False

	from frappe.model.workflow import get_workflow_name

	workflow_name = get_workflow_name("Stock Entry")
	if not workflow_name:
		return False

	workflow = frappe.get_cached_doc("Workflow", workflow_name)
	prev_state = before.get(workflow.workflow_state_field or "workflow_state")
	edit_role = next((s.allow_edit for s in workflow.states if s.state == prev_state), None)
	if not edit_role or edit_role in _GENERIC_ROLES or edit_role not in frappe.get_roles(user):
		return False

	return _sop_fingerprint(doc) == _sop_fingerprint(before)


def _sop_fingerprint(doc):
	"""Stock-relevant content of a Stock Entry, for detecting edits between saves."""
	header = (
		*(
			(getattr(doc, f, None) or "")
			for f in (
				"purpose",
				"stock_entry_type",
				"outgoing_stock_entry",
				"custom_for_which_warehouse_to_transfer",
				"pow_stock_concern",
			)
		),
		cint(getattr(doc, "add_to_transit", 0)),
	)
	rows = sorted(
		(
			row.item_code or "",
			row.s_warehouse or "",
			row.t_warehouse or "",
			round(flt(row.transfer_qty) or flt(row.qty) * flt(row.conversion_factor or 1), 6),
			getattr(row, "ste_detail", None) or "",
			getattr(row, "against_stock_entry", None) or "",
		)
		for row in (doc.items or [])
	)
	return header, tuple(rows)


def _get_sop_settings():
	"""Return (sop_enforcement_mode, set_of_override_roles) from WMSuite Settings."""
	if not frappe.db.exists("WMSuite Settings"):
		return "Off", set()

	try:
		settings = frappe.get_cached_doc("WMSuite Settings")
	except Exception:
		return "Off", set()

	mode = getattr(settings, "sop_enforcement_mode", None) or "Off"
	roles = {
		row.role
		for row in (getattr(settings, "sop_override_roles", None) or [])
		if getattr(row, "role", None)
	}
	return mode, roles


def _is_verified_concern_reversal(doc, transit_warehouses):
	"""Return True only when doc is a genuine POW Stock Concern revert transfer."""
	concern_name = (getattr(doc, "pow_stock_concern", None) or "").strip()
	out_se_name = (getattr(doc, "outgoing_stock_entry", None) or "").strip()
	if not concern_name or not out_se_name:
		return False

	purpose = doc.purpose or frappe.db.get_value("Stock Entry Type", doc.stock_entry_type, "purpose")
	if purpose != "Material Transfer":
		return False

	concern = frappe.db.get_value(
		"POW Stock Concern",
		concern_name,
		["status", "source_document_type", "source_document", "pow_revert_stock_entry"],
		as_dict=True,
	)
	if not concern or concern.source_document_type != "Stock Entry":
		return False
	if concern.source_document != out_se_name:
		return False
	if concern.status != "Open" and concern.pow_revert_stock_entry != doc.name:
		return False

	orig_rows = {
		r.name: r
		for r in frappe.get_all(
			"Stock Entry Detail",
			filters={"parent": out_se_name},
			fields=["name", "item_code", "s_warehouse", "t_warehouse"],
		)
	}
	if not orig_rows or not (doc.items or []):
		return False

	for row in doc.items:
		s_wh = (row.s_warehouse or "").strip()
		t_wh = (row.t_warehouse or "").strip()
		ste_detail = (getattr(row, "ste_detail", None) or "").strip()
		orig = orig_rows.get(ste_detail)
		if not orig or orig.item_code != row.item_code:
			return False
		if s_wh not in transit_warehouses and s_wh != (orig.t_warehouse or "").strip():
			return False
		if t_wh != (orig.s_warehouse or "").strip():
			return False

	return True


def _collect_sop_violations(doc, maker, ctx):
	"""Evaluate R1-R4 across all rows of a Stock Entry and return violation strings."""
	purpose = doc.purpose or frappe.db.get_value("Stock Entry Type", doc.stock_entry_type, "purpose") or ""
	transit = ctx["transit_warehouses"]
	warehouse_owners = ctx["warehouse_owners"]
	maker_own = ctx["user_own_warehouses"].get(maker, set())
	has_profile = maker in ctx["users_with_profile"]

	out_se_name = (getattr(doc, "outgoing_stock_entry", None) or "").strip()
	out_se = None
	out_rows = {}
	if out_se_name:
		out_se = frappe.db.get_value(
			"Stock Entry",
			out_se_name,
			["name", "docstatus", "add_to_transit", "custom_for_which_warehouse_to_transfer"],
			as_dict=True,
		)
		if out_se:
			out_rows = {
				r.name: r
				for r in frappe.get_all(
					"Stock Entry Detail",
					filters={"parent": out_se_name},
					fields=["name", "item_code", "t_warehouse", "transfer_qty", "transferred_qty"],
				)
			}

	transit_compulsory = is_transit_compulsory()
	violations = []
	ste_detail_totals = {}

	for row in doc.items or []:
		idx = row.idx or "?"
		s_wh = (row.s_warehouse or "").strip()
		t_wh = (row.t_warehouse or "").strip()

		if out_se_name and s_wh not in transit:
			violations.append(
				_(
					"Row {0}: Outgoing Stock Entry link can only be used when receiving from an In-Transit warehouse."
				).format(idx)
			)
			continue

		# R1: Stock leaving Transit
		if s_wh in transit:
			_check_transit_out(
				row,
				idx,
				s_wh,
				t_wh,
				purpose,
				out_se_name,
				out_se,
				out_rows,
				maker_own,
				warehouse_owners,
				ste_detail_totals,
				violations,
			)
			continue

		# R2: Stock entering Transit
		if t_wh in transit:
			_check_transit_in(doc, idx, purpose, out_se_name, transit, violations)

		# R3: Own-warehouse consumption / outflow
		if s_wh and s_wh in warehouse_owners and s_wh not in maker_own:
			owners = ", ".join(warehouse_owners[s_wh])
			violations.append(
				_(
					"Row {0}: Warehouse '{1}' belongs to POW Profile ({2}). Ask them to send stock via In-Transit."
				).format(idx, s_wh, owners)
			)

		if purpose == "Material Transfer for Manufacture" and t_wh and t_wh not in transit:
			if t_wh in warehouse_owners and t_wh not in maker_own:
				owners = ", ".join(warehouse_owners[t_wh])
				violations.append(
					_("Row {0}: WIP Warehouse '{1}' belongs to POW Profile ({2}).").format(idx, t_wh, owners)
				)

		# R4: Force In-Transit on all Material Transfers involving POW-controlled WHs or POW users,
		# unless the transit switch in WMSuite Settings allows direct transfers
		if (
			transit_compulsory
			and purpose == "Material Transfer"
			and not out_se_name
			and s_wh
			and t_wh
			and t_wh not in transit
		):
			if s_wh in warehouse_owners or t_wh in warehouse_owners or has_profile:
				violations.append(
					_(
						"Row {0}: Direct transfer from '{1}' to '{2}' skips In-Transit. Send via In-Transit and receive at destination."
					).format(idx, s_wh, t_wh)
				)

	return violations


def _check_transit_out(
	row,
	idx,
	s_wh,
	t_wh,
	purpose,
	out_se_name,
	out_se,
	out_rows,
	maker_own,
	warehouse_owners,
	ste_detail_totals,
	violations,
):
	"""Validate Rule R1 for a row taking stock out of a Transit warehouse."""
	if purpose != "Material Transfer":
		violations.append(
			_("Row {0}: Cannot perform '{1}' directly from In-Transit warehouse '{2}'.").format(
				idx, purpose, s_wh
			)
		)
		return

	if not out_se_name or not out_se or out_se.docstatus != 1 or not cint(out_se.add_to_transit):
		violations.append(
			_(
				"Row {0}: Stock in In-Transit warehouse '{1}' can only leave via a linked Transfer Receive."
			).format(idx, s_wh)
		)
		return

	dest_wh = (getattr(out_se, "custom_for_which_warehouse_to_transfer", None) or "").strip()
	if not dest_wh:
		violations.append(
			_("Row {0}: Outgoing shipment '{1}' has no destination warehouse set.").format(idx, out_se_name)
		)
		return

	if t_wh != dest_wh:
		violations.append(
			_("Row {0}: Shipment '{1}' must be received into '{2}', not '{3}'.").format(
				idx, out_se_name, dest_wh, t_wh or "-"
			)
		)

	if dest_wh in warehouse_owners and dest_wh not in maker_own:
		owners = ", ".join(warehouse_owners.get(dest_wh, []))
		violations.append(
			_(
				"Row {0}: Only an owner of destination warehouse '{1}' ({2}) may receive shipment '{3}'."
			).format(idx, dest_wh, owners, out_se_name)
		)

	against_se = (getattr(row, "against_stock_entry", None) or "").strip()
	if against_se and against_se != out_se_name:
		violations.append(
			_("Row {0}: Reference Stock Entry '{1}' does not match Outgoing Stock Entry '{2}'.").format(
				idx, against_se, out_se_name
			)
		)

	ste_detail = (getattr(row, "ste_detail", None) or "").strip()
	out_row = out_rows.get(ste_detail)
	if not out_row or out_row.item_code != row.item_code or (out_row.t_warehouse or "").strip() != s_wh:
		violations.append(
			_("Row {0}: Must reference a matching item row in outgoing shipment '{1}'.").format(
				idx, out_se_name
			)
		)
		return

	row_stock_qty = flt(row.transfer_qty) or (flt(row.qty) * flt(row.conversion_factor or 1))
	ste_detail_totals[ste_detail] = ste_detail_totals.get(ste_detail, 0.0) + row_stock_qty
	pending = flt(out_row.transfer_qty) - get_received_stock_qty([ste_detail]).get(ste_detail, 0.0)
	if ste_detail_totals[ste_detail] > pending + 1e-6:
		violations.append(
			_("Row {0}: Receive qty ({1}) exceeds pending transit qty ({2}) on shipment '{3}'.").format(
				idx, ste_detail_totals[ste_detail], max(pending, 0.0), out_se_name
			)
		)


def _check_transit_in(doc, idx, purpose, out_se_name, transit, violations):
	"""Validate Rule R2 for a row putting stock into a Transit warehouse."""
	if purpose != "Material Transfer" or out_se_name:
		violations.append(
			_(
				"Row {0}: Stock can only enter an In-Transit warehouse via an outgoing Material Transfer."
			).format(idx)
		)
		return

	if not cint(getattr(doc, "add_to_transit", 0)):
		violations.append(
			_(
				"Row {0}: 'Add to Transit' must be enabled when sending stock to an In-Transit warehouse."
			).format(idx)
		)

	dest_wh = (getattr(doc, "custom_for_which_warehouse_to_transfer", None) or "").strip()
	if not dest_wh:
		violations.append(
			_(
				"Row {0}: Destination warehouse ('For Which Warehouse To Transfer') is mandatory for In-Transit transfers."
			).format(idx)
		)
	elif dest_wh in transit:
		violations.append(
			_("Row {0}: Destination warehouse '{1}' cannot be an In-Transit warehouse.").format(idx, dest_wh)
		)
	elif cint(frappe.db.get_value("Warehouse", dest_wh, "is_group")):
		violations.append(
			_("Row {0}: Destination warehouse '{1}' cannot be a group warehouse.").format(idx, dest_wh)
		)
