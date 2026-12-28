"""Is an e-way bill compulsory for goods that came in?

Follows GST Settings of india_compliance and, for purchases, the rule Business Needed
Solutions already applies when a Purchase Receipt is submitted:

- e-way bills are switched on in GST Settings,
- the bill has stock items,
- its value **including GST** is at or above the limit (both apps compare
  ``base_grand_total >= threshold``). Within a state india_compliance has its own limits,
- not for an unregistered supplier, an internal branch, or goods that came by hand or cart.

Without india_compliance no limit is known, so the e-way bill stays optional.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt


def default_threshold():
	"""The general limit, or 0 if e-way bills are off or india_compliance is not there."""
	if not frappe.db.exists("DocType", "GST Settings"):
		return 0.0
	if not cint(frappe.db.get_single_value("GST Settings", "enable_e_waybill")):
		return 0.0
	return flt(frappe.db.get_single_value("GST Settings", "e_waybill_threshold"))


def is_required(receipt, bill_total=0, by_hand=False, unknown_goods=False):
	"""Judge a Purchase Receipt, and the total printed on the bill if that is higher.

	Args:
	    unknown_goods: the bill also has lines whose item is not known yet. They are goods.
	"""
	if not default_threshold() or by_hand:
		return False
	if (receipt.get("gst_category") or "").strip().lower() == "unregistered":
		return False
	if _is_internal(receipt) or _same_gstin(receipt):
		return False
	if not unknown_goods and not any(
		cint(frappe.get_cached_value("Item", row.item_code, "is_stock_item")) for row in receipt.items
	):
		return False
	threshold = _threshold_for(receipt)
	value = max(abs(flt(receipt.base_grand_total)), flt(bill_total))
	if threshold and value >= threshold:
		return True
	# With its own check on, that app would refuse the receipt later. Better to ask now.
	return enforced_by_bns() and value >= default_threshold()


def _threshold_for(receipt):
	try:
		from india_compliance.gst_india.utils.e_waybill import _get_e_waybill_threshold
	except ImportError:  # an older india_compliance has one limit only
		return default_threshold()
	if not receipt.get("supplier_gstin") or not receipt.get("place_of_supply"):
		return default_threshold()
	return flt(_get_e_waybill_threshold(receipt))


def _is_internal(receipt):
	if cint(receipt.get("is_bns_internal_supplier")):
		return True
	if not frappe.get_meta("Supplier").has_field("is_bns_internal_supplier"):
		return False
	return bool(cint(frappe.db.get_value("Supplier", receipt.supplier, "is_bns_internal_supplier")))


def _same_gstin(receipt):
	return bool(receipt.get("company_gstin")) and receipt.get("company_gstin") == receipt.get(
		"supplier_gstin"
	)


def enforced_by_bns():
	"""Business Needed Solutions asks for the bill and e-way bill files on submit."""
	if not frappe.db.exists("DocType", "BNS Settings"):
		return False
	if not frappe.get_meta("BNS Settings").has_field("enforce_purchase_document_attachments"):
		return False
	return bool(cint(frappe.db.get_single_value("BNS Settings", "enforce_purchase_document_attachments")))


def by_hand_is_known():
	return frappe.get_meta("Purchase Receipt").has_field("bns_mode_of_transport")


def missing_parts(number, date, file):
	"""What is still to be filled in when the e-way bill is compulsory."""
	number = "".join(str(number or "").split())
	missing = []
	if not (len(number) == 12 and number.isdigit()):
		missing.append(_("its 12 digit number"))
	if not date:
		missing.append(_("its date"))
	if not file:
		missing.append(_("a photo or PDF"))
	return missing
