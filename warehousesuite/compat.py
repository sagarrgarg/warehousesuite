"""ERPNext v15 / v16 compatibility helpers.

ERPNext v16 (PR #53975) renamed "scrap" items to "secondary" items:

- Stock Entry Detail ``is_scrap_item`` (Check) was removed. Non-FG output rows now
  carry ``secondary_item_type`` (Co-Product / By-Product / Scrap / Additional
  Finished Good) and/or ``valuation_type``.
- BOM ``scrap_items`` (BOM Scrap Item) became ``secondary_items`` (BOM Secondary Item).

Capability is detected from the doctype meta, never from version strings. On v15
every helper returns exactly what the original code read.
"""

import frappe


def is_scrap_item_row(row):
	"""Return the v15 ``is_scrap_item`` meaning for a Stock Entry Detail row:
	a non-finished output row of a Manufacture / Repack entry.

	v15: ``row.is_scrap_item`` unchanged.

	v16: every v15 scrap row is a v16 *secondary* row (of any type). ERPNext v16 itself
	replaced ``d.is_scrap_item`` with ``d.secondary_item_type or d.valuation_type``
	(stock_entry.py validate_warehouse); ``valuation_type`` alone marks legacy scrap
	rows migrated by patches/v16_0/co_by_product_patch.py. Returns 1/0 so callers
	that wrap it in ``cint()`` keep working.
	"""
	if frappe.get_meta("Stock Entry Detail").has_field("is_scrap_item"):
		return row.is_scrap_item

	return 1 if (row.get("secondary_item_type") or row.get("valuation_type")) else 0


def get_bom_scrap_items(bom):
	"""Return the BOM's non-FG output rows (v15 ``bom.scrap_items``).

	v16 moved them to ``secondary_items``; all types are returned because in v15 the
	scrap table was the only place to define any by-/co-product, and v16 adds every
	secondary item to the Manufacture entry. Rows keep item_code, item_name,
	stock_qty and stock_uom.
	"""
	if frappe.get_meta("BOM").has_field("scrap_items"):
		return bom.scrap_items

	return bom.get("secondary_items")
