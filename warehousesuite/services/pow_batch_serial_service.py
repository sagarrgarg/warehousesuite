"""Batch and serial number lookup service for POW operations."""

import frappe
from frappe import _
from frappe.utils import flt, nowdate


def get_item_batch_serial_info(item_code):
	"""Check if item has batch/serial tracking enabled."""
	item = frappe.db.get_value(
		"Item",
		item_code,
		["has_batch_no", "has_serial_no", "create_new_batch", "batch_number_series", "serial_no_series"],
		as_dict=True,
	)
	if not item:
		return {"has_batch_no": 0, "has_serial_no": 0}
	return item


def get_available_batches(item_code, warehouse, posting_date=None):
	"""Get batches with available qty for an item in a warehouse.

	Returns list of {batch_no, qty, expiry_date, manufacturing_date},
	sorted by expiry_date ASC (FEFO).
	"""
	from erpnext.stock.doctype.batch.batch import get_batch_qty
	from frappe.utils import nowtime

	if not posting_date:
		posting_date = nowdate()

	batch_qty = get_batch_qty(
		item_code=item_code,
		warehouse=warehouse,
		posting_date=posting_date,
		posting_time=nowtime(),
	)

	result = []
	for b in batch_qty or []:
		if flt(b.get("qty")) <= 0:
			continue
		batch_doc = (
			frappe.db.get_value(
				"Batch",
				b["batch_no"],
				["expiry_date", "manufacturing_date"],
				as_dict=True,
			)
			or {}
		)
		result.append(
			{
				"batch_no": b["batch_no"],
				"qty": b["qty"],
				"expiry_date": str(batch_doc.get("expiry_date") or ""),
				"manufacturing_date": str(batch_doc.get("manufacturing_date") or ""),
			}
		)

	return sorted(result, key=lambda x: x.get("expiry_date") or "9999")


def get_available_serial_nos(item_code, warehouse):
	"""Get active serial numbers for an item in a warehouse."""
	return frappe.get_all(
		"Serial No",
		filters={
			"item_code": item_code,
			"warehouse": warehouse,
			"status": "Active",
		},
		fields=["name as serial_no", "batch_no", "warranty_expiry_date"],
		order_by="creation asc",
		limit=500,
	)


def create_serial_and_batch_bundle(
	item_code,
	warehouse,
	entries,
	type_of_transaction,
	company,
	voucher_type=None,
	voucher_no=None,
):
	"""Create a Serial and Batch Bundle document.

	Args:
		item_code: Item code
		warehouse: Warehouse name
		entries: list of {batch_no, serial_no, qty}
		type_of_transaction: "Inward" or "Outward"
		company: Company name

	Returns:
		SBB document name or None if no entries.
	"""
	if not entries:
		return None

	sbb = frappe.new_doc("Serial and Batch Bundle")
	sbb.item_code = item_code
	sbb.warehouse = warehouse
	sbb.type_of_transaction = type_of_transaction
	sbb.company = company
	if voucher_type:
		sbb.voucher_type = voucher_type
	if voucher_no:
		sbb.voucher_no = voucher_no

	for entry in entries:
		sbb.append(
			"entries",
			{
				"batch_no": entry.get("batch_no"),
				"serial_no": entry.get("serial_no"),
				"qty": flt(entry.get("qty", 1)),
				"warehouse": warehouse,
			},
		)

	sbb.save(ignore_permissions=True)
	return sbb.name


def group_batch_serial_entries(entries):
	"""Merge a screen's batch / serial picks into one entry per batch.

	Serial numbers arrive one per entry; a stock row takes them as one text, a line each.
	"""
	if isinstance(entries, dict):
		entries = [entries]
	groups = {}
	for entry in entries or []:
		qty = flt(entry.get("qty"))
		if qty <= 0 and not entry.get("serial_no"):
			continue
		group = groups.setdefault(entry.get("batch_no") or None, {"qty": 0.0, "serials": []})
		group["qty"] += qty or 1.0
		if entry.get("serial_no"):
			group["serials"].append(str(entry["serial_no"]).strip())
	return [
		{"batch_no": batch_no, "serial_no": "\n".join(g["serials"]) or None, "qty": flt(g["qty"], 6)}
		for batch_no, g in groups.items()
	]


def assert_batch_qty_matches(item_code, entries, qty):
	total = flt(sum(flt(e["qty"]) for e in entries), 6)
	if abs(total - flt(qty)) > 0.001:
		frappe.throw(
			_("{0}: the chosen batches add up to {1}, but the quantity is {2}.").format(
				item_code, total, flt(qty)
			)
		)


def apply_batch_serial_selection(doc, selections, skip=None):
	"""Put the picked batches on the item rows of a Stock Entry, one row per batch.

	Args:
	    doc: unsaved Stock Entry.
	    selections: {item_code: [{batch_no, serial_no, qty}]}.
	    skip: optional function(row) telling which rows to leave alone.
	"""
	if not selections:
		return

	rows = []
	for row in list(doc.items):
		entries = [] if skip and skip(row) else group_batch_serial_entries(selections.get(row.item_code))
		if not entries:
			rows.append(row)
			continue
		if len(entries) > 1:
			assert_batch_qty_matches(row.item_code, entries, row.qty)

		total = flt(row.qty)
		for i, entry in enumerate(entries):
			target = row if i == 0 else frappe.copy_doc(row)
			target.qty = total if len(entries) == 1 else entry["qty"]
			target.transfer_qty = flt(target.qty * (flt(row.conversion_factor) or 1))
			target.batch_no = entry["batch_no"]
			target.serial_no = entry["serial_no"]
			target.use_serial_batch_fields = 1
			rows.append(target)

	doc.set("items", [])
	for i, row in enumerate(rows, start=1):
		row.idx = i
		doc.append("items", row)
