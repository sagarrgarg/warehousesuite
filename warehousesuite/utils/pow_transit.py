"""How much of an outgoing transit shipment is still on the way.

``Stock Entry Detail.transferred_qty`` cannot be used for this: older ERPNext keeps it in
the unit of the row, newer ERPNext in the stock unit. The receipts themselves are the same
in every version, so what was received is summed from them, in the stock unit.
"""

import frappe
from frappe.utils import cint, flt

# A row passing neither test is fully received whichever unit transferred_qty is in.
MAYBE_PENDING_SQL = (
	"IFNULL(sei.transferred_qty, 0) < GREATEST(IFNULL(sei.qty, 0), IFNULL(sei.transfer_qty, 0))"
)
_PRECISION = 6
_TOLERANCE = 0.0001


def is_transit_compulsory():
	"""WMSuite Settings switch: must every transfer pass through the transit warehouse?

	Read from the stored value, because a setting that was never saved reads as 0 through
	``get_single_value`` although its default is on.
	"""
	stored = frappe.db.get_value(
		"Singles",
		{"doctype": "WMSuite Settings", "field": "auto_set_transit"},
		"value",
		order_by=None,
	)
	return True if stored in (None, "") else bool(cint(stored))


def get_received_stock_qty(ste_details):
	"""Return {outgoing row name: quantity already received or sent back, in stock unit}."""
	ste_details = [d for d in set(ste_details or []) if d]
	if not ste_details:
		return {}
	return {
		r.ste_detail: flt(r.received)
		for r in frappe.db.sql(
			"""
			SELECT ste_detail, SUM(transfer_qty) AS received
			FROM `tabStock Entry Detail`
			WHERE docstatus = 1 AND ste_detail IN %s
			GROUP BY ste_detail
			""",
			(tuple(ste_details),),
			as_dict=True,
		)
	}


def add_pending_qty(rows, name_field="name"):
	"""Set ``pending_stock_qty``, ``remaining_qty`` and ``transferred_qty`` (row unit) on rows.

	Rows need ``qty``, ``transfer_qty`` and ``conversion_factor``.
	"""
	received = get_received_stock_qty([r.get(name_field) for r in rows])
	for r in rows:
		cf = flt(r.get("conversion_factor")) or 1.0
		sent = flt(r.get("transfer_qty")) or flt(r.get("qty")) * cf
		pending = flt(sent - flt(received.get(r.get(name_field))), _PRECISION)
		if pending < _TOLERANCE:
			pending = 0.0
		r["pending_stock_qty"] = pending
		r["remaining_qty"] = flt(pending / cf, _PRECISION)
		r["transferred_qty"] = flt(flt(r.get("qty")) - r["remaining_qty"], _PRECISION)
	return rows


def get_pending_rows(stock_entry):
	"""Item rows of an outgoing Stock Entry with their pending quantities."""
	return add_pending_qty(
		frappe.get_all(
			"Stock Entry Detail",
			filters={"parent": stock_entry, "parenttype": "Stock Entry"},
			fields=[
				"name",
				"item_code",
				"item_name",
				"qty",
				"transfer_qty",
				"conversion_factor",
				"uom",
				"stock_uom",
				"s_warehouse",
				"t_warehouse",
				"valuation_rate",
				"batch_no",
				"serial_no",
			],
			order_by="idx",
			limit_page_length=0,
		)
	)
