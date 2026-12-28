"""Delivery Note and Sales Invoice events for documents that came from Dispatch.

Every handler does nothing on a site that is not migrated yet, and nothing for documents
that have no dispatch behind them.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

from warehousesuite.services import pow_dispatch_service as service


def delivery_note_after_insert(doc, method=None):
	"""A Delivery Note that was cancelled and amended carries its dispatch along."""
	if not doc.get("amended_from") or not service.is_ready():
		return
	name = frappe.db.get_value("POW Dispatch", {"delivery_note": doc.amended_from})
	if name:
		frappe.db.set_value("POW Dispatch", name, "delivery_note", doc.name, update_modified=False)


def delivery_note_before_submit(doc, method=None):
	if not service.is_ready() or not frappe.db.exists("POW Dispatch", {"delivery_note": doc.name}):
		return
	free = [str(r.idx) for r in doc.items if not flt(r.rate) and not cint(r.is_free_item)]
	if free:
		frappe.msgprint(
			_("Submitted with no price in row {0}. These goods will be billed at zero.").format(
				", ".join(free)
			),
			title=_("Lines without a price"),
			indicator="orange",
		)


def delivery_note_on_submit(doc, method=None):
	if not cint(doc.is_return) and service.is_ready():
		service.settle_dispatch(doc)


def delivery_note_on_cancel(doc, method=None):
	if not cint(doc.is_return) and service.is_ready():
		service._refresh_orders(doc)


def delivery_note_on_trash(doc, method=None):
	"""A deleted draft was never loaded as far as the order is concerned."""
	if service.is_ready():
		for name in frappe.get_all("POW Dispatch", filters={"delivery_note": doc.name}, pluck="name"):
			frappe.delete_doc("POW Dispatch", name, ignore_permissions=True, force=True)


def before_cancel(doc, method=None):
	if not cint(doc.is_return) and service.is_ready():
		service.reopen_orders(doc)


def sales_invoice_on_submit(doc, method=None):
	if not cint(doc.is_return) and service.is_ready():
		service.close_settled_orders(doc)
