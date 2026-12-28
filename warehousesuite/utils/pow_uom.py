"""Unit conversion for quantities typed on the floor."""

import frappe
from frappe import _
from frappe.utils import flt


def get_conversion_factor(item_code, uom, known=None):
	"""Return how many stock units one ``uom`` of the item is; refuse a unit without a factor.

	Args:
	    known: optional {uom: factor}, e.g. from the source document's own row, which wins.
	"""
	stock_uom = frappe.get_cached_value("Item", item_code, "stock_uom")
	factor = flt((known or {}).get(uom)) if uom and uom != stock_uom else 0
	factor = factor or find_conversion_factor(item_code, uom)
	if not factor:
		frappe.throw(
			_("Item {0} has no conversion from {1} to {2}. Add it on the item, or use {2}.").format(
				item_code, uom, stock_uom
			)
		)
	return factor


def find_conversion_factor(item_code, uom):
	"""Like ``get_conversion_factor``, but 0 for a unit the item does not have."""
	if not uom or uom == frappe.get_cached_value("Item", item_code, "stock_uom"):
		return 1.0
	return _from_item(item_code, uom)


def _from_item(item_code, uom):
	filters = {"parenttype": "Item", "uom": uom}
	factor = frappe.db.get_value(
		"UOM Conversion Detail", {**filters, "parent": item_code}, "conversion_factor"
	)
	if not factor:
		template = frappe.get_cached_value("Item", item_code, "variant_of")
		if template:
			factor = frappe.db.get_value(
				"UOM Conversion Detail", {**filters, "parent": template}, "conversion_factor"
			)
	return flt(factor)
