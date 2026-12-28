"""Purchase Receipt events for documents that came from the GRN screen.

Every handler does nothing on a site that is not migrated yet, and nothing for receipts
that were not made there.
"""

import frappe
from frappe.utils import cint

from warehousesuite.services import pow_grn_service as service


def purchase_receipt_after_insert(doc, method=None):
	"""A receipt that was cancelled and amended carries its GRN along."""
	if not doc.get("amended_from") or not service.is_ready():
		return
	name = frappe.db.get_value("POW GRN", {"purchase_receipt": doc.amended_from})
	if name:
		frappe.db.set_value("POW GRN", name, "purchase_receipt", doc.name, update_modified=False)


def purchase_receipt_before_submit(doc, method=None):
	if not cint(doc.is_return) and service.is_ready():
		service.check_before_submit(doc)


def purchase_receipt_on_submit(doc, method=None):
	if not cint(doc.is_return) and service.is_ready():
		service.learn_names(doc)


def purchase_receipt_on_cancel(doc, method=None):
	if service.is_ready():
		service.forget_names(doc)


def purchase_receipt_on_trash(doc, method=None):
	if service.is_ready():
		for name in frappe.get_all("POW GRN", filters={"purchase_receipt": doc.name}, pluck="name"):
			frappe.delete_doc("POW GRN", name, ignore_permissions=True, force=True)
