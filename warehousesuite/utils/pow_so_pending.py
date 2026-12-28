"""What is still to be delivered on a Sales Order line.

ERPNext keeps ``delivered_qty`` in the unit of the order line. ``pow_closed_qty`` is ours:
the part that will not be delivered because dispatch changed the item or closed the rest.
The ordered and delivered quantities themselves are never touched.
"""

import frappe

CLOSED_FIELD = "pow_closed_qty"
EPSILON = 0.0005


def has_closed_field():
	"""False on a site that runs this code but is not migrated yet."""
	return frappe.db.has_column("Sales Order Item", CLOSED_FIELD)


def pending_expr(alias):
	"""SQL for the quantity still to deliver, in the unit of the line. ``alias`` is a constant."""
	closed = f" - IFNULL({alias}.{CLOSED_FIELD}, 0)" if has_closed_field() else ""
	return f"GREATEST(IFNULL({alias}.qty, 0) - IFNULL({alias}.delivered_qty, 0){closed}, 0)"
