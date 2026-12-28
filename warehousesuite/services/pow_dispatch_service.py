"""Dispatch: what was loaded against a Sales Order, as a draft Delivery Note.

The Sales Order stays what the party asked for, the Delivery Note is what was loaded.

- The ordered part goes on rows linked to the order, so ERPNext counts the delivery.
- Extra quantity, changed items and items that were never ordered go on rows without a
  link. They are not limited by the over delivery or over billing allowance.
- What will not be delivered any more ("closed") is kept in ``pow_closed_qty`` on the order
  line, and only counts once the Delivery Note is submitted.
- ERPNext refuses to invoice a Closed order. So the order itself is closed when its last
  Delivery Note is billed, and opened again before one of those documents is cancelled.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, today

from warehousesuite.utils.pow_so_pending import CLOSED_FIELD, EPSILON, has_closed_field, pending_expr
from warehousesuite.utils.pow_system_context import set_author, system_context
from warehousesuite.utils.pow_uom import get_conversion_factor

KEEP = "Keep pending"
CLOSE = "Close the rest"
DISCOUNT_FIELDS = ("custom_d1_", "custom_d2_", "custom_d3_")
_CLOSED_STATUSES = ("Closed", "On Hold", "Completed", "Cancelled")
_REMARK_FIELD = "oms_delivery_remarks"


def is_ready():
	"""False until the site is migrated: the bench may run this code for older sites too."""
	return bool(frappe.db.table_exists("POW Dispatch") and has_closed_field())


def default_rest():
	value = frappe.db.get_single_value("WMSuite Settings", "dispatch_rest_default")
	return value if value in (KEEP, CLOSE) else KEEP


# ── reading ─────────────────────────────────────────────────────────────


def get_open_orders(company, warehouses):
	"""Submitted orders of the company with something to load in ``warehouses``."""
	if not warehouses:
		return []
	hold = _held_qty()
	rows = frappe.db.sql(
		"""
		select so.name as sales_order, so.customer, so.customer_name, so.transaction_date,
			so.delivery_date, so.po_no, soi.name as so_detail, """
		+ pending_expr("soi")
		+ """ as pending
		from `tabSales Order` so
		inner join `tabSales Order Item` soi on soi.parent = so.name
		where so.docstatus = 1 and so.company = %(company)s
			and so.status not in %(statuses)s and so.per_delivered < 100
			and ifnull(soi.delivered_by_supplier, 0) = 0
			and coalesce(nullif(soi.warehouse, ''), so.set_warehouse) in %(warehouses)s
		order by so.transaction_date, so.name
		""",
		{"company": company, "statuses": _CLOSED_STATUSES, "warehouses": tuple(warehouses)},
		as_dict=True,
	)
	orders = {}
	for row in rows:
		order = orders.setdefault(
			row.sales_order,
			{
				"sales_order": row.sales_order,
				"customer": row.customer,
				"customer_name": row.customer_name or row.customer,
				"transaction_date": str(row.transaction_date or ""),
				"delivery_date": str(row.delivery_date or ""),
				"po_no": row.po_no or "",
				"lines": 0,
				"waiting": 0,
			},
		)
		held = flt(hold.get(row.so_detail))
		if held > EPSILON:
			order["waiting"] = 1
		if flt(row.pending) - held > EPSILON:
			order["lines"] += 1
	return [o for o in orders.values() if o["lines"] or o["waiting"]]


def get_order_lines(sales_order, warehouses):
	"""Lines of one order that are still to be loaded, without any rate."""
	so = frappe.get_doc("Sales Order", sales_order)
	remarks = frappe.get_meta("Sales Order Item").has_field(_REMARK_FIELD)
	hold = _held_qty(sales_order)
	allowed = set(warehouses)
	rows = []
	for item in so.items:
		warehouse = item.warehouse or so.set_warehouse
		if warehouse not in allowed or cint(item.delivered_by_supplier):
			continue
		held = flt(hold.get(item.name))
		pending = _clean(max(_open_qty(item) - held, 0))
		if pending <= EPSILON and held <= EPSILON:
			continue
		rows.append(
			{
				"so_detail": item.name,
				"idx": item.idx,
				"item_code": item.item_code,
				"item_name": item.item_name,
				"uom": item.uom,
				"ordered": flt(item.qty),
				"delivered": flt(item.delivered_qty),
				"closed": flt(item.get(CLOSED_FIELD)),
				"waiting": _clean(held),
				"pending": pending,
				"warehouse": warehouse,
				"remark": (item.get(_REMARK_FIELD) or "") if remarks else "",
				"_cf": flt(item.conversion_factor) or 1.0,
			}
		)
	_add_stock_and_units(rows)
	return so, rows


def _open_qty(so_item):
	return flt(so_item.qty) - flt(so_item.delivered_qty) - flt(so_item.get(CLOSED_FIELD))


def _add_stock_and_units(rows):
	if not rows:
		return
	bins = frappe.get_all(
		"Bin",
		filters={
			"item_code": ["in", list({r["item_code"] for r in rows})],
			"warehouse": ["in", list({r["warehouse"] for r in rows})],
		},
		fields=["item_code", "warehouse", "actual_qty"],
	)
	stock = {(b.item_code, b.warehouse): flt(b.actual_qty) for b in bins}
	whole = set(
		frappe.get_all(
			"UOM",
			filters={"must_be_whole_number": 1, "name": ["in", list({r["uom"] for r in rows})]},
			pluck="name",
		)
	)
	for row in rows:
		row["in_stock"] = flt(stock.get((row["item_code"], row["warehouse"]), 0) / row.pop("_cf"), 2)
		row["whole"] = 1 if row["uom"] in whole else 0


def _held_qty(sales_order=None):
	"""{order line: quantity} that waits in draft Delivery Notes.

	Counts what those drafts deliver and what their dispatch will close, so that a second
	truck is not loaded with the same goods while accounts has not submitted yet.
	"""
	condition = "and dni.against_sales_order = %(so)s" if sales_order else ""
	held = {}
	for name, qty in frappe.db.sql(
		"select dni.so_detail, sum(dni.qty) from `tabDelivery Note Item` dni "
		"where dni.docstatus = 0 and ifnull(dni.so_detail, '') != '' "
		+ condition
		+ " group by dni.so_detail",
		{"so": sales_order},
	):
		held[name] = flt(qty)

	condition = "and d.sales_order = %(so)s" if sales_order else ""
	for name, qty in frappe.db.sql(
		"select l.so_detail, sum(l.closed_qty) from `tabPOW Dispatch Line` l "
		"inner join `tabPOW Dispatch` d on d.name = l.parent "
		"inner join `tabDelivery Note` dn on dn.name = d.delivery_note and dn.docstatus = 0 "
		"where l.closed_qty > 0 " + condition + " group by l.so_detail",
		{"so": sales_order},
	):
		held[name] = held.get(name, 0) + flt(qty)
	return held


def _clean(qty):
	return flt(qty, 6)


# ── saving ──────────────────────────────────────────────────────────────


def create_dispatch(
	profile, sales_order, entries, extras, warehouses, rest=None, warehouse=None, details=None
):
	"""Make the draft Delivery Note of one loading.

	Args:
	    entries: [{so_detail, pending, loaded, other_item, other_uom, other_qty}] for every line shown.
	        ``pending`` is what the screen showed; if it is no longer true nothing is saved.
	    extras: [{item_code, uom, qty}] that were never ordered.
	    details: {vehicle_no, driver_name, lr_no}
	"""
	from warehousesuite.utils.pow_requests import lock_document

	# Two people may have the same order open: the second one waits here and then sees the change.
	lock_document("Sales Order", sales_order)
	so, lines = get_order_lines(sales_order, warehouses)
	if so.docstatus != 1 or so.status in _CLOSED_STATUSES:
		frappe.throw(_("Order {0} is {1} and can not be loaded.").format(so.name, _(so.status)))
	if so.company != profile.company:
		frappe.throw(_("Order {0} belongs to another company.").format(so.name), frappe.PermissionError)

	open_lines = {row["so_detail"]: row for row in lines if row["pending"] > EPSILON}
	entries = {e.get("so_detail"): e for e in entries or []}
	if set(entries) != set(open_lines) or any(
		abs(flt(entries[name].get("pending")) - row["pending"]) > EPSILON for name, row in open_lines.items()
	):
		return {
			"status": "changed",
			"message": _("Someone else has loaded part of this order meanwhile. Check the lines again."),
		}

	dispatch = _new_dispatch(profile, so, rest, warehouse, details)
	for name, row in open_lines.items():
		dispatch.append("lines", _read_line(row, entries[name]))
	default_warehouse = warehouse or next(iter(open_lines.values()), {}).get("warehouse")
	for extra in extras or []:
		qty = _read_qty(extra.get("qty"))
		if qty:
			dispatch.append(
				"lines", {"kind": "Extra", **_other_item(extra.get("item_code"), extra.get("uom"), qty)}
			)
	if not any(flt(line.loaded_qty) or flt(line.other_qty) for line in dispatch.lines):
		frappe.throw(_("Nothing is loaded. To drop an order completely, ask the office to close it."))
	_check_orders_optional(dispatch)

	plan_closed_qty(dispatch)
	dispatch.insert(ignore_permissions=True)
	with system_context() as user:
		note = _make_delivery_note(so, dispatch, open_lines, default_warehouse)
		set_author(note, user)
	dispatch.db_set("delivery_note", note.name, update_modified=False)
	return {
		"status": "success",
		"delivery_note": note.name,
		"dispatch": dispatch.name,
		"counts": count_kinds(dispatch.lines),
	}


def _new_dispatch(profile, so, rest, warehouse, details):
	details = details or {}
	vehicle = "".join(str(details.get("vehicle_no") or "").upper().split())[:20]
	return frappe.get_doc(
		{
			"doctype": "POW Dispatch",
			"sales_order": so.name,
			"customer": so.customer,
			"customer_name": so.customer_name,
			"company": so.company,
			"pow_profile": profile.name,
			"warehouse": warehouse,
			"rest": rest if rest in (KEEP, CLOSE) else default_rest(),
			"vehicle_no": vehicle,
			"driver_name": str(details.get("driver_name") or "").strip()[:140],
			"lr_no": str(details.get("lr_no") or "").strip()[:140],
		}
	)


def _read_qty(value):
	qty = flt(value, 3)
	if qty < 0:
		frappe.throw(_("A loaded quantity can not be negative."))
	return qty


def _read_line(row, entry):
	loaded = _read_qty(entry.get("loaded"))
	line = {
		"so_detail": row["so_detail"],
		"item_code": row["item_code"],
		"item_name": row["item_name"],
		"uom": row["uom"],
		"pending_qty": row["pending"],
		"loaded_qty": loaded,
	}
	other_qty = _read_qty(entry.get("other_qty"))
	if entry.get("other_item") and other_qty:
		if entry["other_item"] == row["item_code"]:
			frappe.throw(
				_("Choose a different item than {0}, or enter the loaded quantity.").format(row["item_name"])
			)
		line.update(_other_item(entry["other_item"], entry.get("other_uom"), other_qty), kind="Changed")
	elif not loaded:
		line["kind"] = "Not loaded"
	elif abs(loaded - row["pending"]) <= EPSILON:
		line["kind"] = "As ordered"
	else:
		line["kind"] = "More" if loaded > row["pending"] else "Less"
	return line


def _other_item(item_code, uom, qty):
	item = frappe.db.get_value(
		"Item",
		item_code,
		["item_name", "stock_uom", "disabled", "is_sales_item", "has_variants"],
		as_dict=True,
	)
	if not item or item.disabled or not item.is_sales_item or item.has_variants:
		frappe.throw(_("Item {0} can not be sold. Choose another one.").format(item_code))
	uom = uom or item.stock_uom
	get_conversion_factor(item_code, uom)  # refuses a unit the item does not have
	return {"loaded_item": item_code, "loaded_item_name": item.item_name, "other_uom": uom, "other_qty": qty}


def _check_orders_optional(dispatch):
	if frappe.db.get_single_value("Selling Settings", "so_required") != "Yes":
		return
	if any(line.kind in ("More", "Changed", "Extra") for line in dispatch.lines):
		frappe.throw(
			_(
				"Selling Settings asks for a Sales Order on every line of a Delivery Note, so extra and changed items can not be saved. Ask the office to set 'Sales Order Required' to No."
			)
		)


def plan_closed_qty(dispatch):
	"""Work out how much of each line will not stay pending."""
	for line in dispatch.lines:
		line.closed_qty = 0
		if line.so_detail and (dispatch.rest == CLOSE or line.kind == "Changed"):
			line.closed_qty = _clean(max(flt(line.pending_qty) - flt(line.loaded_qty), 0))


def count_kinds(lines):
	counts = {}
	for line in lines:
		counts[line.kind] = counts.get(line.kind, 0) + 1
	return counts


# ── Delivery Note ───────────────────────────────────────────────────────


def _make_delivery_note(so, dispatch, open_lines, default_warehouse):
	by_detail = {line.so_detail: line for line in dispatch.lines if line.so_detail}

	def ordered_part(line):
		return min(flt(line.loaded_qty), flt(line.pending_qty))

	def update_item(source, target, source_parent):
		line = by_detail[source.name]
		target.qty = ordered_part(line)
		target.warehouse = open_lines[source.name]["warehouse"]
		target.pow_dispatch_line = line.name
		target.pricing_rules = ""

	from frappe.model.mapper import get_mapped_doc

	# Same mapping as ERPNext's own "Create > Delivery Note", for the quantities loaded.
	note = get_mapped_doc(
		"Sales Order",
		so.name,
		{
			"Sales Order": {"doctype": "Delivery Note", "validation": {"docstatus": ["=", 1]}},
			"Sales Taxes and Charges": {"doctype": "Sales Taxes and Charges", "reset_value": True},
			"Sales Team": {"doctype": "Sales Team", "add_if_empty": True},
			"Sales Order Item": {
				"doctype": "Delivery Note Item",
				"field_map": {"rate": "rate", "name": "so_detail", "parent": "against_sales_order"},
				"condition": lambda d: d.name in by_detail and ordered_part(by_detail[d.name]) > EPSILON,
				"postprocess": update_item,
			},
		},
		ignore_permissions=True,
	)
	note.flags.ignore_permissions = True
	note.packed_items = []
	note.ignore_pricing_rule = 1  # the ordered part keeps the rate of the order
	note.vehicle_no = dispatch.vehicle_no
	note.driver_name = dispatch.driver_name
	note.lr_no = dispatch.lr_no

	loose = _append_loose_rows(note, so, dispatch, open_lines, default_warehouse)
	note.run_method("set_missing_values")
	note.run_method("set_po_nos")
	_set_loose_rates(loose)
	_set_company_address(note, so)
	_avoid_duplicate_refusal(loose)
	note.run_method("calculate_taxes_and_totals")
	if note.meta.has_field("use_serial_batch_fields") or hasattr(note, "set_use_serial_batch_fields"):
		note.run_method("set_use_serial_batch_fields")

	# Prices are for accounts to judge. ERPNext checks both again when they save or submit.
	note.validate_selling_price = lambda: None
	note.validate_max_discount = lambda: None
	note.insert(ignore_permissions=True)
	return note


def _append_loose_rows(note, so, dispatch, open_lines, default_warehouse):
	"""Rows without a link to the order. Returns [(row, order line or None, same item)]."""
	so_items = {d.name: d for d in so.items}
	loose = []

	def add(line, item_code, uom, qty, warehouse, mark, source=None, same_item=False):
		factor = flt(source.conversion_factor) if same_item else get_conversion_factor(item_code, uom)
		row = note.append(
			"items",
			{
				"item_code": item_code,
				"qty": qty,
				"uom": uom,
				"conversion_factor": factor,
				"warehouse": warehouse,
				"pow_dispatch_line": line.name,
				"pow_dispatch_mark": mark[:140],
			},
		)
		loose.append((row, source, same_item))

	for line in dispatch.lines:
		source = so_items.get(line.so_detail)
		warehouse = open_lines[line.so_detail]["warehouse"] if source else default_warehouse
		extra = flt(line.loaded_qty) - flt(line.pending_qty) if source else 0
		if extra > EPSILON:
			add(line, line.item_code, line.uom, _clean(extra), warehouse, _("Extra quantity"), source, True)
		if flt(line.other_qty):
			mark = _("Instead of {0}").format(line.item_name) if source else _("Extra item, not ordered")
			add(line, line.loaded_item, line.other_uom, line.other_qty, warehouse, mark, source)
	return loose


def _set_loose_rates(loose):
	"""Extra quantity: the rate of the order line. Another item: its own price, with the
	discount of the line it replaces as a suggestion. No price: rate 0, shown to accounts."""
	meta = frappe.get_meta("Delivery Note Item")
	triple = _is_triple_discount() and all(meta.has_field(f) for f in DISCOUNT_FIELDS)
	for row, source, same_item in loose:
		row.pricing_rules = ""
		if same_item:
			for field in (
				"price_list_rate",
				"margin_type",
				"margin_rate_or_amount",
				"discount_percentage",
				"discount_amount",
				"rate",
				*DISCOUNT_FIELDS,
			):
				if meta.has_field(field):
					row.set(field, source.get(field))
			continue

		price = flt(row.price_list_rate)
		row.discount_percentage = 0
		row.discount_amount = 0
		rate = price
		if source and price:
			if triple:
				for field in DISCOUNT_FIELDS:
					row.set(field, flt(source.get(field)))
					rate *= 1 - flt(source.get(field)) / 100
				row.discount_percentage = flt(100 - rate / price * 100, 6)
			else:
				row.discount_percentage = flt(source.discount_percentage)
				rate = price * (1 - row.discount_percentage / 100)
			row.discount_amount = price - rate
		row.rate = flt(rate, row.precision("rate"))


def _is_triple_discount():
	if not frappe.db.exists("DocType", "BNS Settings"):
		return False
	if not frappe.get_meta("BNS Settings").has_field("discount_type"):
		return False
	return frappe.db.get_single_value("BNS Settings", "discount_type") == "Triple Compounded"


def _set_company_address(note, so):
	from frappe.contacts.doctype.address.address import get_company_address
	from frappe.model.utils import get_fetch_values

	if so.company_address:
		note.company_address = so.company_address
	else:
		note.update(get_company_address(note.company))
	if note.company_address:
		note.update(get_fetch_values("Delivery Note", "company_address", note.company_address))


def _avoid_duplicate_refusal(loose):
	"""Without 'Allow Item to Be Added Multiple Times' ERPNext refuses equal unlinked rows."""
	if cint(frappe.db.get_single_value("Selling Settings", "allow_multiple_items")):
		return
	seen = set()
	for row, _source, _same_item in loose:
		key = (row.item_code, row.warehouse)
		if key in seen:
			row.description = f"{row.description or row.item_name} ({row.idx})"
		seen.add(key)


# ── accounts submits or cancels ─────────────────────────────────────────


def settle_dispatch(note):
	"""On submit: what counts is the Delivery Note as accounts submitted it."""
	dispatch = _dispatch_of(note)
	if dispatch:
		linked, other = {}, {}
		for row in note.items:
			if row.so_detail:
				linked[row.so_detail] = linked.get(row.so_detail, 0) + flt(row.qty)
			elif row.get("pow_dispatch_line"):
				other[row.pow_dispatch_line] = other.get(row.pow_dispatch_line, 0) + flt(row.qty)
		for line in dispatch.lines:
			if not line.so_detail:
				continue
			# Accounts may have taken the other item off again: then the ordered one is still due.
			closes = dispatch.rest == CLOSE or (line.kind == "Changed" and other.get(line.name))
			short = flt(line.pending_qty) - linked.get(line.so_detail, 0) if closes else 0
			line.db_set("closed_qty", _clean(max(short, 0)), update_modified=False)
	_refresh_orders(note)


def _dispatch_of(note):
	name = frappe.db.get_value("POW Dispatch", {"delivery_note": note.name})
	return frappe.get_doc("POW Dispatch", name) if name else None


def _orders_of(doc):
	field = "sales_order" if doc.doctype == "Sales Invoice" else "against_sales_order"
	orders = {row.get(field) for row in doc.items if row.get(field)}
	if doc.doctype == "Delivery Note":
		# A dispatch of changed items only has no linked row at all.
		orders.update(
			frappe.get_all("POW Dispatch", filters={"delivery_note": doc.name}, pluck="sales_order")
		)
	else:
		notes = {row.get("delivery_note") for row in doc.items if row.get("delivery_note")}
		if notes:
			orders.update(
				frappe.get_all(
					"POW Dispatch", filters={"delivery_note": ["in", list(notes)]}, pluck="sales_order"
				)
			)
	return sorted(o for o in orders if o)


def _refresh_orders(note):
	for order in _orders_of(note):
		refresh_closed_qty(order)


def refresh_closed_qty(sales_order):
	"""Set ``pow_closed_qty`` from the submitted dispatches; never more than is undelivered."""
	closed = dict(
		frappe.db.sql(
			"""
			select l.so_detail, sum(l.closed_qty)
			from `tabPOW Dispatch Line` l
			inner join `tabPOW Dispatch` d on d.name = l.parent
			inner join `tabDelivery Note` dn on dn.name = d.delivery_note and dn.docstatus = 1
			where d.sales_order = %s and l.closed_qty > 0
			group by l.so_detail
			""",
			sales_order,
		)
	)
	for item in frappe.get_all(
		"Sales Order Item",
		filters={"parent": sales_order, "parenttype": "Sales Order"},
		fields=["name", "qty", "delivered_qty", CLOSED_FIELD],
	):
		value = _clean(min(flt(closed.get(item.name)), max(flt(item.qty) - flt(item.delivered_qty), 0)))
		if abs(value - flt(item.get(CLOSED_FIELD))) > EPSILON:
			frappe.db.set_value("Sales Order Item", item.name, CLOSED_FIELD, value, update_modified=False)


def close_settled_orders(doc):
	"""Close an order in ERPNext once nothing is left to deliver or to bill."""
	for order in _orders_of(doc):
		if _is_settled(order):
			_close_order(order)


def _is_settled(sales_order):
	so = frappe.db.get_value("Sales Order", sales_order, ["docstatus", "status"], as_dict=True)
	if not so or so.docstatus != 1 or so.status in _CLOSED_STATUSES:
		return False
	items = frappe.get_all(
		"Sales Order Item",
		filters={"parent": sales_order, "parenttype": "Sales Order"},
		fields=["name", "qty", "delivered_qty", CLOSED_FIELD],
	)
	if not any(flt(i.get(CLOSED_FIELD)) > EPSILON for i in items):
		return False
	if any(_open_qty(i) > EPSILON for i in items) or _held_qty(sales_order):
		return False

	notes = set(
		frappe.get_all(
			"Delivery Note Item", filters={"against_sales_order": sales_order, "docstatus": 1}, pluck="parent"
		)
	)
	notes.update(frappe.get_all("POW Dispatch", filters={"sales_order": sales_order}, pluck="delivery_note"))
	unbilled = frappe.get_all(
		"Delivery Note",
		filters={
			"name": ["in", [n for n in notes if n]],
			"docstatus": ["<", 2],
			"is_return": 0,
			"per_billed": ["<", 99.99],
			"status": ["!=", "Closed"],
		},
		limit=1,
	)
	return not unbilled


def _close_order(sales_order):
	last = frappe.get_all(
		"POW Dispatch",
		filters={"sales_order": sales_order, "delivery_note": ["is", "set"]},
		order_by="creation desc",
		limit=1,
		pluck="name",
	)
	frappe.db.savepoint("pow_close_order")
	try:
		frappe.get_doc("Sales Order", sales_order).update_status("Closed")
	except frappe.ValidationError:
		# For example reserved stock. The invoice must not fail because of that.
		frappe.db.rollback(save_point="pow_close_order")
		frappe.clear_last_message()
		frappe.msgprint(
			_(
				"Nothing is pending on order {0} any more, but it could not be closed. Close it by hand."
			).format(sales_order),
			indicator="orange",
		)
		return
	for name in last:
		frappe.db.set_value("POW Dispatch", name, "closed_order", 1, update_modified=False)


def reopen_orders(doc):
	"""Before a Delivery Note or invoice is cancelled: ERPNext refuses that on a closed order.

	Only orders a dispatch has closed. One that a person closed stays closed.
	"""
	for order in _orders_of(doc):
		names = frappe.get_all(
			"POW Dispatch", filters={"sales_order": order, "closed_order": 1}, pluck="name"
		)
		if not names:
			continue
		if frappe.db.get_value("Sales Order", order, "status") == "Closed":
			frappe.get_doc("Sales Order", order).update_status("Draft")
		for name in names:
			frappe.db.set_value("POW Dispatch", name, "closed_order", 0, update_modified=False)


# ── for accounts ────────────────────────────────────────────────────────


def get_differences(note):
	"""Compare the order with the Delivery Note as it is now. ``None`` if it is not from Dispatch."""
	dispatch = _dispatch_of(note)
	if not dispatch:
		return None

	order_rates = {
		d.name: flt(d.rate)
		for d in frappe.get_all(
			"Sales Order Item",
			filters={"parent": dispatch.sales_order, "parenttype": "Sales Order"},
			fields=["name", "rate"],
		)
	}
	rows_by_line = {}
	for row in note.items:
		rows_by_line.setdefault(row.get("pow_dispatch_line") or "", []).append(row)

	counts, lines = {}, []
	before = 0.0
	for line in dispatch.lines:
		rows = rows_by_line.pop(line.name, [])
		same = [r for r in rows if r.item_code == line.item_code]
		others = [r for r in rows if r.item_code != line.item_code]
		loaded = _clean(sum(flt(r.qty) for r in same))
		value_before = flt(line.pending_qty) * order_rates.get(line.so_detail, 0)
		before += value_before
		if not line.so_detail:
			kind = "Extra" if rows else "Removed"
		elif others:
			kind = "Changed"
		elif not loaded:
			kind = "Not loaded"
		elif abs(loaded - flt(line.pending_qty)) <= EPSILON:
			kind = "As ordered"
		else:
			kind = "More" if loaded > flt(line.pending_qty) else "Less"
		counts[kind] = counts.get(kind, 0) + 1
		if kind == "As ordered":
			continue
		lines.append(
			{
				"kind": kind,
				"item_code": line.item_code or "",
				"item_name": line.item_name or "",
				"ordered": flt(line.pending_qty),
				"uom": line.uom or "",
				"loaded": loaded,
				"others": [_describe(r) for r in others],
				"closed": flt(line.closed_qty),
				"before": value_before,
				"after": sum(flt(r.amount) for r in rows),
				"no_price": int(any(not flt(r.rate) and not cint(r.is_free_item) for r in rows)),
			}
		)
	for row in (r for rows in rows_by_line.values() for r in rows):
		counts["Added"] = counts.get("Added", 0) + 1
		lines.append(
			{
				"kind": "Added",
				"item_code": "",
				"item_name": "",
				"ordered": 0,
				"uom": "",
				"loaded": 0,
				"others": [_describe(row)],
				"closed": 0,
				"before": 0,
				"after": flt(row.amount),
				"no_price": int(not flt(row.rate) and not cint(row.is_free_item)),
			}
		)
	return {
		"dispatch": dispatch.name,
		"sales_order": dispatch.sales_order,
		"rest": dispatch.rest,
		"loaded_by": frappe.db.get_value("User", dispatch.owner, "full_name") or dispatch.owner,
		"counts": counts,
		"lines": lines,
		"before": before,
		"after": sum(flt(r.amount) for r in note.items),
		"no_price": sum(line["no_price"] for line in lines),
		"currency": note.currency,
	}


def _describe(row):
	return {
		"item_code": row.item_code,
		"item_name": row.item_name,
		"qty": flt(row.qty),
		"uom": row.uom,
		"rate": flt(row.rate),
		"discount": flt(row.discount_percentage),
	}


def list_recent(profile, limit=20):
	"""The last loadings of this profile, for the dispatch person. No rates."""
	return frappe.db.sql(
		"""
		select d.name, d.customer_name, d.sales_order, d.delivery_note, d.vehicle_no, d.creation, dn.docstatus
		from `tabPOW Dispatch` d inner join `tabDelivery Note` dn on dn.name = d.delivery_note
		where d.pow_profile = %s and d.creation >= date_sub(%s, interval 7 day)
		order by d.creation desc limit %s
		""",
		(profile.name, today(), cint(limit)),
		as_dict=True,
	)


def get_items(warehouses):
	"""Items that can be loaded instead or on top, with the stock in the profile's warehouses."""
	stock = {}
	if warehouses:
		stock = dict(
			frappe.db.sql(
				"select item_code, sum(actual_qty) from `tabBin` where warehouse in %s and actual_qty > 0 group by item_code",
				(tuple(warehouses),),
			)
		)
	items = frappe.get_all(
		"Item",
		filters={"disabled": 0, "is_sales_item": 1, "has_variants": 0},
		fields=["name as item_code", "item_name", "stock_uom"],
		order_by="item_name",
	)
	for item in items:
		item["stock_qty"] = flt(stock.get(item.item_code), 3)
	items.sort(key=lambda i: not i["stock_qty"])  # stable: in stock first, each part by name
	return items
