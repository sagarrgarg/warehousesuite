"""Find our item for the name on a supplier's bill.

In this order, and never by guessing: a name learned for this supplier; the exact supplier
part number or barcode; the open Purchase Order lines that agree in rate, quantity, unit,
HSN or name. The last step only suggests, a person chooses.
"""

import re
import unicodedata
from difflib import SequenceMatcher

import frappe
from frappe.utils import flt

DOCTYPE = "POW Supplier Item Name"
MAX_SUGGESTIONS = 3
_SAME_UNIT = {
	"gm": "g",
	"gms": "g",
	"grm": "g",
	"gram": "g",
	"grams": "g",
	"kgs": "kg",
	"ltr": "l",
	"pcs": "pc",
}


def name_key(text):
	"""Letters and digits only, so that case, spaces and punctuation make no difference.

	Marks are kept: they are the vowels of Hindi and other Indian scripts.
	"""
	text = unicodedata.normalize("NFKC", str(text or "")).lower()
	text = "".join(c if unicodedata.category(c)[0] in "LNM" else " " for c in text)
	return " ".join(text.split())[:140]


def find_item(supplier, bill, order_lines):
	"""Match one line of the bill.

	Args:
	    bill: {name, part_no, qty, uom, rate, hsn}
	    order_lines: open Purchase Order lines of this supplier (with rate and hsn).

	Returns:
	    {"status": matched | choose | none, "by": str, "candidates": [...]}
	"""
	learned = _learned(supplier, bill)
	if learned:
		return _answer("Learned name", learned, order_lines, bill)
	exact = _by_part_no(supplier, bill.get("part_no"))
	if exact:
		return _answer("Part number or barcode", [{"item_code": c} for c in exact], order_lines, bill)

	suggestions = shortlist(bill, order_lines)[:MAX_SUGGESTIONS]
	return {
		"status": "choose" if suggestions else "none",
		"by": "Order line" if suggestions else "",
		"candidates": suggestions,
	}


def _learned(supplier, bill):
	key = name_key(bill.get("name"))
	if not key:
		return []
	rows = frappe.get_all(
		DOCTYPE,
		filters={"supplier": supplier, "name_key": key, "disabled": 0},
		fields=["item_code", "uom", "bill_uom", "factor"],
	)
	active = set(_active_items([r.item_code for r in rows]))
	out = []
	for row in rows:
		if row.item_code not in active:
			continue
		# A conversion only holds for the unit it was learned with.
		same_unit = name_key(row.bill_uom) == name_key(bill.get("uom")) or not bill.get("uom")
		out.append(
			{
				"item_code": row.item_code,
				"uom": row.uom if same_unit else None,
				"factor": flt(row.factor) if same_unit else None,
			}
		)
	return out


def _by_part_no(supplier, part_no):
	part_no = str(part_no or "").strip()
	if not part_no:
		return []
	items = frappe.get_all(
		"Item Supplier",
		filters={"supplier": supplier, "supplier_part_no": part_no, "parenttype": "Item"},
		pluck="parent",
	)
	items += frappe.get_all(
		"Item Barcode", filters={"barcode": part_no, "parenttype": "Item"}, pluck="parent"
	)
	return _active_items(sorted(set(items)))


def _active_items(codes):
	if not codes:
		return []
	return frappe.get_all(
		"Item",
		filters={"name": ["in", codes], "disabled": 0, "is_purchase_item": 1, "has_variants": 0},
		pluck="name",
		order_by="name",
	)


def _answer(by, found, order_lines, bill):
	"""One item on at most one open order line is a match. Anything else is a question."""
	candidates = []
	for item in found:
		lines = [line for line in order_lines if line["item_code"] == item["item_code"]]
		for line in lines or [None]:
			candidates.append(_candidate(item["item_code"], line, bill, item))
	return {"status": "matched" if len(candidates) == 1 else "choose", "by": by, "candidates": candidates}


def _candidate(item_code, line, bill, learned=None, why=None):
	info = frappe.get_cached_value("Item", item_code, ["item_name", "stock_uom"], as_dict=True)
	uom = line["uom"] if line else (learned or {}).get("uom") or info.stock_uom
	return {
		"item_code": item_code,
		"item_name": info.item_name,
		"uom": uom,
		"po_detail": line["po_detail"] if line else None,
		"purchase_order": line["purchase_order"] if line else None,
		"pending": line["pending"] if line else 0,
		"factor": _factor(item_code, uom, bill.get("uom"), learned),
		"why": why or [],
	}


def order_line_candidate(line, bill, why):
	return _candidate(line["item_code"], line, bill, why=why)


def _factor(item_code, uom, bill_uom, learned):
	"""How many of our units are one unit of the bill. ``None``: ask."""
	from warehousesuite.utils.pow_uom import find_conversion_factor

	ours = find_conversion_factor(item_code, uom) or 1.0
	if learned and learned.get("factor") and learned.get("uom"):
		theirs = find_conversion_factor(item_code, learned["uom"])
		if theirs:
			return flt(learned["factor"] * theirs / ours, 6)
	if not bill_uom or name_key(bill_uom) == name_key(uom):
		return 1.0
	for unit in _units(item_code):
		if name_key(unit) == name_key(bill_uom):
			return flt(find_conversion_factor(item_code, unit) / ours, 6)
	return None


def _units(item_code):
	units = {frappe.get_cached_value("Item", item_code, "stock_uom")}
	units.update(
		frappe.get_all(
			"UOM Conversion Detail", filters={"parent": item_code, "parenttype": "Item"}, pluck="uom"
		)
	)
	return units


def shortlist(bill, order_lines):
	"""Open order lines that agree with the bill, best first. The reasons are shown to the person."""
	key = name_key(bill.get("name"))
	rate, qty = flt(bill.get("rate")), flt(bill.get("qty"))
	hsn = "".join(c for c in str(bill.get("hsn") or "") if c.isdigit())
	scored = []
	for line in order_lines:
		why, score, strong = [], 0.0, False
		likeness = _likeness(key, name_key(line["item_name"]), name_key(line["item_code"]))
		if likeness >= 0.5:
			score += 3 * likeness
			strong = True
			why.append("similar name")
		if rate and line.get("rate") and abs(rate - line["rate"]) <= 0.01 * line["rate"]:
			score += 2
			strong = True
			why.append("same rate")
		line_hsn = str(line.get("hsn") or "")
		if len(hsn) >= 4 and len(line_hsn) >= 4 and (hsn.startswith(line_hsn) or line_hsn.startswith(hsn)):
			score += 1
			why.append("same HSN")
		if qty and abs(qty - line["pending"]) < 0.001:
			score += 1
			why.append("same quantity")
		if bill.get("uom") and name_key(bill["uom"]) == name_key(line["uom"]):
			score += 0.5
			why.append("same unit")
		if (strong and score >= 1.5) or score >= 2:
			scored.append((score, line, why))
	scored.sort(key=lambda s: -s[0])
	return [_candidate(line["item_code"], line, bill, why=why) for _score, line, why in scored]


def _likeness(bill_key, *ours):
	if not bill_key:
		return 0.0
	best = 0.0
	words = _words(bill_key)
	for key in ours:
		if not key:
			continue
		theirs = _words(key)
		shared = len(words & theirs) / max(len(words | theirs), 1)
		best = max(best, shared, SequenceMatcher(None, bill_key, key).ratio() - 0.15)
	return best


def _words(key):
	"""'100gm', '100 g' and '100 GMS' are the same size."""
	words = re.findall(r"\d+|[^\d\s]+", key)
	return {_SAME_UNIT.get(word, word) for word in words}


# ── learning ────────────────────────────────────────────────────────────


def learn(supplier, line, item_code, uom, receipt):
	"""Remember what this supplier calls our item. Called when accounts submits, never before."""
	key = name_key(line.bill_name)
	if not key:
		return
	known = frappe.db.get_value(
		DOCTYPE,
		{"supplier": supplier, "name_key": key, "item_code": item_code},
		["name", "disabled"],
		as_dict=True,
	)
	if known:
		return  # accounts may have corrected or disabled it; that stands
	frappe.get_doc(
		{
			"doctype": DOCTYPE,
			"supplier": supplier,
			"bill_name": line.bill_name,
			"item_code": item_code,
			"bill_uom": line.bill_uom,
			"uom": uom,
			"factor": flt(line.bill_factor) or 1,
			"learned_from": receipt,
		}
	).insert(ignore_permissions=True)


def unlearn(receipt):
	for name in frappe.get_all(DOCTYPE, filters={"learned_from": receipt}, pluck="name"):
		frappe.delete_doc(DOCTYPE, name, ignore_permissions=True, force=True)
