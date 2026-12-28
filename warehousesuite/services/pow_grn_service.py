"""GRN: goods received from a supplier, as a draft Purchase Receipt for accounts.

- Lines of open Purchase Orders are linked to the order. More than ordered stays on the
  linked row, so ERPNext's own limit applies when accounts submits.
- Items that are not on an order go on rows without a link and are marked.
- A name on the bill nobody can match stays on the POW GRN as "Not matched". Accounts choose
  the item there; until then the receipt can not be submitted. No item is ever created.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, today

from warehousesuite.services import pow_eway
from warehousesuite.services.pow_item_matching import (
	find_item,
	learn,
	name_key,
	order_line_candidate,
	unlearn,
)
from warehousesuite.utils.pow_system_context import set_author, system_context
from warehousesuite.utils.pow_uom import get_conversion_factor

EPSILON = 0.0005
_CLOSED_STATUSES = ("Closed", "On Hold", "Completed", "Cancelled", "Delivered")
NOT_MATCHED = "Not matched"


def is_ready():
	"""False until the site is migrated: the bench may run this code for older sites too."""
	return bool(
		frappe.db.table_exists("POW GRN")
		and frappe.db.has_column("Purchase Receipt Item", "pow_grn_line")
		and frappe.db.has_column("POW Profile", "rejected_warehouse")
	)


# ── reading ─────────────────────────────────────────────────────────────


def get_suppliers(company, warehouses, txt=None):
	"""Suppliers with something to receive here; with ``txt`` any supplier, for goods without a PO."""
	waiting = {}
	for line in get_order_lines(company, warehouses):
		row = waiting.setdefault(line["supplier"], {"orders": set(), "lines": 0})
		row["orders"].add(line["purchase_order"])
		row["lines"] += 1
	filters = {"disabled": 0}
	or_filters = None
	if txt:
		or_filters = {"name": ["like", f"%{txt}%"], "supplier_name": ["like", f"%{txt}%"]}
	else:
		filters["name"] = ["in", list(waiting) or [""]]
	rows = frappe.get_all(
		"Supplier",
		filters=filters,
		or_filters=or_filters,
		fields=["name", "supplier_name"],
		order_by="supplier_name",
		limit=50 if txt else 0,
	)
	for row in rows:
		found = waiting.get(row.name)
		row["orders"] = len(found["orders"]) if found else 0
		row["lines"] = found["lines"] if found else 0
	rows.sort(key=lambda r: not r["lines"])
	return rows


def get_order_lines(company, warehouses, supplier=None):
	"""Open Purchase Order lines. ``rate`` and ``hsn`` are for matching and never leave the server."""
	if not warehouses:
		return []
	hsn = ", poi.gst_hsn_code as hsn" if frappe.db.has_column("Purchase Order Item", "gst_hsn_code") else ""
	rows = frappe.db.sql(
		"""
		select po.name as purchase_order, po.supplier, po.transaction_date, poi.name as po_detail, poi.idx,
			poi.item_code, poi.item_name, poi.uom, poi.qty as ordered, poi.received_qty as received,
			poi.rate, coalesce(nullif(poi.warehouse, ''), po.set_warehouse) as warehouse,
			ifnull(uom.must_be_whole_number, 0) as whole"""
		+ hsn
		+ """
		from `tabPurchase Order` po
		inner join `tabPurchase Order Item` poi on poi.parent = po.name
		left join `tabUOM` uom on uom.name = poi.uom
		where po.docstatus = 1 and po.company = %(company)s and po.status not in %(statuses)s
			and ifnull(po.is_subcontracted, 0) = 0 and ifnull(poi.delivered_by_supplier, 0) = 0
			and coalesce(nullif(poi.warehouse, ''), po.set_warehouse) in %(warehouses)s
			"""
		+ ("and po.supplier = %(supplier)s" if supplier else "")
		+ """
		order by po.transaction_date, po.name, poi.idx
		""",
		{
			"company": company,
			"statuses": _CLOSED_STATUSES,
			"warehouses": tuple(warehouses),
			"supplier": supplier,
		},
		as_dict=True,
	)
	drafts = dict(
		frappe.db.sql(
			"""select purchase_order_item, sum(received_qty) from `tabPurchase Receipt Item`
			where docstatus = 0 and ifnull(purchase_order_item, '') != '' group by purchase_order_item"""
		)
	)
	lines = []
	for row in rows:
		row["waiting"] = flt(drafts.get(row.po_detail), 6)
		row["pending"] = flt(max(flt(row.ordered) - flt(row.received) - row["waiting"], 0), 6)
		row["transaction_date"] = str(row.transaction_date or "")
		if row["pending"] > EPSILON:
			lines.append(row)
	return lines


def without_rates(lines):
	return [{k: v for k, v in line.items() if k not in ("rate", "hsn")} for line in lines]


def get_items():
	"""Items that can be received when they are not on an order."""
	return frappe.get_all(
		"Item",
		filters={"disabled": 0, "is_purchase_item": 1, "has_variants": 0},
		fields=["name as item_code", "item_name", "stock_uom"],
		order_by="item_name",
	)


def match_line(profile, warehouses, supplier, bill):
	return match_lines(profile, warehouses, supplier, [bill])[0]


def match_lines(profile, warehouses, supplier, bills):
	"""One answer per line of the bill. Photo reading, when it is on, may add suggestions at the end."""
	from warehousesuite.services import pow_photo_reading

	lines = get_order_lines(profile.company, warehouses, supplier)
	answers = [find_item(supplier, bill, lines) for bill in bills]
	open_names = [
		i for i, answer in enumerate(answers) if answer["status"] == "none" and bills[i].get("name")
	]
	if open_names and lines and pow_photo_reading.is_on():
		suggested = pow_photo_reading.suggest([bills[i]["name"] for i in open_names], lines)
		for position, found in suggested.items():
			index = open_names[position]
			answers[index] = {
				"status": "choose",
				"by": "AI suggestion",
				"candidates": [
					order_line_candidate(line, bills[index], [_("suggested by AI")]) for line in found
				],
			}
	return answers


def list_recent(profile, limit=20):
	return frappe.db.sql(
		"""
		select g.name, g.supplier_name, g.bill_no, g.purchase_receipt, g.not_matched, g.creation,
			ifnull(pr.docstatus, 0) as docstatus
		from `tabPOW GRN` g left join `tabPurchase Receipt` pr on pr.name = g.purchase_receipt
		where g.pow_profile = %s and g.creation >= date_sub(%s, interval 7 day)
		order by g.creation desc limit %s
		""",
		(profile.name, today(), cint(limit)),
		as_dict=True,
	)


# ── saving ──────────────────────────────────────────────────────────────


def create_grn(
	profile, supplier, entries, warehouses, warehouse, bill, eway, vehicle_no=None, duplicate_ok=False
):
	"""Make the draft Purchase Receipt of one delivery.

	Args:
	    entries: only lines that were received. See ``_read_line``.
	    bill: {no, date, total, file}
	    eway: {no, date, file, by_hand}

	Returns:
	    ``status`` success, changed (the order moved on), duplicate (this bill is already
	    there) or eway_required. Nothing is saved except on success.
	"""
	from warehousesuite.utils.pow_requests import lock_document

	# Two people may receive from the same supplier: the second waits and then sees the change.
	lock_document("Supplier", supplier)
	bill = _read_bill(bill or {})
	known = None if duplicate_ok else _same_bill(supplier, bill["no"])
	if known:
		return {
			"status": "duplicate",
			"message": _("Bill {0} of this supplier was already received on {1} ({2}).").format(
				bill["no"], frappe.format(known.creation, {"fieldtype": "Date"}), known.name
			),
		}

	order_lines = {line["po_detail"]: line for line in get_order_lines(profile.company, warehouses, supplier)}
	entries = [e for e in entries or [] if flt(e.get("received")) > 0 or flt(e.get("bill_qty")) > 0]
	if not entries:
		frappe.throw(_("Enter what was received."))
	for entry in entries:
		if entry.get("po_detail"):
			line = order_lines.get(entry["po_detail"])
			if not line or abs(flt(entry.get("pending")) - line["pending"]) > EPSILON:
				return {
					"status": "changed",
					"message": _(
						"Someone else has received part of these orders meanwhile. Check the lines again."
					),
				}

	grn = _new_grn(profile, supplier, warehouse, bill, eway or {}, vehicle_no)
	for entry in entries:
		grn.append("lines", _read_line(entry, order_lines))
	_check_damage(grn, profile)
	grn.no_po = 0 if any(line.po_detail for line in grn.lines) else 1
	if grn.no_po and frappe.db.get_single_value("Buying Settings", "po_required") == "Yes":
		frappe.throw(_("Buying Settings asks for a Purchase Order. Ask the office to make one first."))

	frappe.db.savepoint("pow_grn")
	grn.flags.from_app = True
	grn.insert(ignore_permissions=True)
	receipt = None
	with system_context() as user:
		if any(line.item_code for line in grn.lines):
			receipt = _make_receipt(grn, order_lines, profile)
			set_author(receipt, user)
		grn.eway_required = _eway_required(grn, receipt)
	missing = pow_eway.missing_parts(grn.eway_no, grn.eway_date, grn.eway_file) if grn.eway_required else []
	if missing:
		frappe.db.rollback(save_point="pow_grn")
		return {
			"status": "eway_required",
			"message": _("An e-way bill is compulsory for this bill. Still needed: {0}.").format(
				", ".join(missing)
			),
		}
	grn.db_set(
		{"purchase_receipt": receipt.name if receipt else None, "eway_required": grn.eway_required},
		update_modified=False,
	)
	_attach_files(grn, receipt)
	return {
		"status": "success",
		"grn": grn.name,
		"purchase_receipt": receipt.name if receipt else None,
		"not_matched": grn.not_matched,
	}


def _read_bill(bill):
	number = " ".join(str(bill.get("no") or "").split())[:140]
	if not number:
		frappe.throw(_("Enter the number of the supplier's bill."))
	if not bill.get("date"):
		frappe.throw(_("Enter the date of the supplier's bill."))
	date = getdate(bill["date"])
	if date > getdate(today()):
		frappe.throw(_("The bill date can not be in the future."))
	total = flt(bill.get("total"), 2)
	if total <= 0:
		frappe.throw(_("Enter the total of the bill including GST."))
	file = _own_file(bill.get("file"))
	if pow_eway.enforced_by_bns() and not file:
		frappe.throw(_("Take a photo of the supplier's bill."))
	return {"no": number, "date": date, "total": total, "file": file}


def _own_file(url):
	"""Only a private file this user has just uploaded may be attached, not any path."""
	if not url:
		return None
	if not frappe.db.exists("File", {"file_url": url, "owner": frappe.session.user, "is_private": 1}):
		frappe.throw(_("The photo was not found. Please add it again."))
	return url


def _same_bill(supplier, number):
	"""An earlier receipt with this bill number that was not cancelled."""
	key = name_key(number).replace(" ", "")
	for row in frappe.get_all(
		"POW GRN",
		filters={"supplier": supplier},
		fields=["name", "bill_no", "creation", "purchase_receipt"],
		order_by="creation desc",
		limit=2000,
	):
		if name_key(row.bill_no).replace(" ", "") != key:
			continue
		if (
			row.purchase_receipt
			and frappe.db.get_value("Purchase Receipt", row.purchase_receipt, "docstatus") == 2
		):
			continue
		return row
	return None


def _new_grn(profile, supplier, warehouse, bill, eway, vehicle_no):
	return frappe.get_doc(
		{
			"doctype": "POW GRN",
			"supplier": supplier,
			"supplier_name": frappe.db.get_value("Supplier", supplier, "supplier_name"),
			"company": profile.company,
			"pow_profile": profile.name,
			"warehouse": warehouse,
			"vehicle_no": "".join(str(vehicle_no or "").upper().split())[:20],
			"bill_no": bill["no"],
			"bill_date": bill["date"],
			"bill_total": bill["total"],
			"bill_file": bill["file"],
			"by_hand": 1 if cint(eway.get("by_hand")) and pow_eway.by_hand_is_known() else 0,
			"eway_no": "".join(str(eway.get("no") or "").split())[:20],
			"eway_date": eway.get("date") or None,
			"eway_file": _own_file(eway.get("file")),
		}
	)


def _read_line(entry, order_lines):
	"""entry: {po_detail | item_code + uom | neither, pending, received, damaged,
	bill_name, bill_part_no, bill_qty, bill_uom, bill_factor, bill_rate, bill_hsn, matched_by}.

	With ``bill_qty`` the received quantity is worked out here from the conversion.
	"""
	factor = flt(entry.get("bill_factor"), 6) or 1.0
	bill_qty = flt(entry.get("bill_qty"), 3)
	received = flt(bill_qty * factor, 3) if bill_qty else flt(entry.get("received"), 3)
	damaged = flt(entry.get("damaged"), 3)
	if received < 0 or damaged < 0 or factor < 0:
		frappe.throw(_("A quantity can not be negative."))
	if damaged > received + EPSILON:
		frappe.throw(
			_("More is damaged than was received. Check {0}.").format(
				entry.get("bill_name") or entry.get("item_code") or ""
			)
		)
	line = {
		"received_qty": received,
		"damaged_qty": damaged,
		"bill_name": str(entry.get("bill_name") or "").strip()[:140],
		"bill_part_no": str(entry.get("bill_part_no") or "").strip()[:140],
		"bill_qty": bill_qty,
		"bill_uom": str(entry.get("bill_uom") or "").strip()[:140],
		"bill_factor": factor,
		"bill_rate": flt(entry.get("bill_rate")),
		"bill_hsn": str(entry.get("bill_hsn") or "").strip()[:20],
		"matched_by": str(entry.get("matched_by") or "")[:140],
	}
	if entry.get("po_detail"):
		order = order_lines[entry["po_detail"]]
		pending = order["pending"]
		line.update(
			item_code=order["item_code"],
			item_name=order["item_name"],
			uom=order["uom"],
			po_detail=order["po_detail"],
			purchase_order=order["purchase_order"],
			pending_qty=pending,
			kind="As ordered"
			if abs(received - pending) <= EPSILON
			else "More"
			if received > pending
			else "Short",
		)
	elif entry.get("item_code"):
		line.update(_loose_item(entry["item_code"], entry.get("uom")), kind="Not on order")
	else:
		if not line["bill_name"]:
			frappe.throw(_("Enter the name printed on the bill for the item that is not known."))
		line.update(kind=NOT_MATCHED, matched_by="", bill_qty=bill_qty or received)
	return line


def _loose_item(item_code, uom):
	item = frappe.db.get_value(
		"Item",
		item_code,
		["item_name", "stock_uom", "disabled", "is_purchase_item", "has_variants"],
		as_dict=True,
	)
	if not item or item.disabled or not item.is_purchase_item or item.has_variants:
		frappe.throw(_("Item {0} can not be bought. Choose another one.").format(item_code))
	uom = uom or item.stock_uom
	get_conversion_factor(item_code, uom)  # refuses a unit the item does not have
	return {"item_code": item_code, "item_name": item.item_name, "uom": uom}


def _check_damage(grn, profile):
	if any(flt(line.damaged_qty) for line in grn.lines) and not profile.get("rejected_warehouse"):
		frappe.throw(
			_("Ask the office to set the warehouse for damaged goods on POW Profile {0}.").format(
				profile.name
			)
		)
	grn.not_matched = sum(line.kind == NOT_MATCHED for line in grn.lines)


# ── Purchase Receipt ────────────────────────────────────────────────────


def _make_receipt(grn, order_lines, profile):
	from frappe.model.mapper import get_mapped_doc

	linked = {line.po_detail: [] for line in grn.lines if line.po_detail}
	for line in grn.lines:
		if line.po_detail:
			linked[line.po_detail].append(line)

	def update_item(source, target, source_parent):
		lines = linked[source.name]
		_set_quantities(target, lines, profile)
		target.warehouse = order_lines[source.name]["warehouse"]
		target.pow_grn_line = lines[0].name

	receipt = None
	for order in sorted({line.purchase_order for line in grn.lines if line.purchase_order}):
		# Same mapping as ERPNext's own "Create > Purchase Receipt", for the quantities received.
		receipt = get_mapped_doc(
			"Purchase Order",
			order,
			{
				"Purchase Order": {
					"doctype": "Purchase Receipt",
					"field_map": {"supplier_warehouse": "supplier_warehouse"},
					"validation": {"docstatus": ["=", 1]},
				},
				"Purchase Order Item": {
					"doctype": "Purchase Receipt Item",
					"field_map": {
						"name": "purchase_order_item",
						"parent": "purchase_order",
						"bom": "bom",
						"material_request": "material_request",
						"material_request_item": "material_request_item",
						"sales_order": "sales_order",
						"sales_order_item": "sales_order_item",
					},
					"condition": lambda d: d.name in linked,
					"postprocess": update_item,
				},
				"Purchase Taxes and Charges": {"doctype": "Purchase Taxes and Charges", "reset_value": True},
			},
			receipt,
			ignore_permissions=True,
		)
	if not receipt:
		receipt = frappe.new_doc("Purchase Receipt")
		receipt.update({"supplier": grn.supplier, "company": grn.company})
	receipt.flags.ignore_permissions = True
	receipt.supplier_delivery_note = grn.bill_no
	for line in grn.lines:
		if line.item_code and not line.po_detail:
			_append_loose(receipt, grn, line, profile)
	_set_bill_fields(receipt, grn)
	receipt.run_method("set_missing_values")
	receipt.run_method("calculate_taxes_and_totals")
	receipt.run_method("set_use_serial_batch_fields")
	receipt.insert(ignore_permissions=True)
	return receipt


def _set_quantities(row, lines, profile):
	received = flt(sum(flt(line.received_qty) for line in lines), 3)
	damaged = flt(sum(flt(line.damaged_qty) for line in lines), 3)
	row.received_qty = received
	row.rejected_qty = damaged
	row.qty = flt(received - damaged, 3)
	if damaged:
		row.rejected_warehouse = profile.get("rejected_warehouse")


def _append_loose(receipt, grn, line, profile):
	same = next(
		(
			row
			for row in receipt.items
			if row.item_code == line.item_code and row.uom == line.uom and not row.get("purchase_order")
		),
		None,
	)
	if same:  # ERPNext refuses the same item twice; the bill may well have it twice
		both = frappe._dict(
			received_qty=flt(same.received_qty) + flt(line.received_qty),
			damaged_qty=flt(same.rejected_qty) + flt(line.damaged_qty),
		)
		_set_quantities(same, [both], profile)
		return
	row = receipt.append(
		"items",
		{
			"item_code": line.item_code,
			"uom": line.uom,
			"conversion_factor": get_conversion_factor(line.item_code, line.uom),
			"warehouse": grn.warehouse,
			"pow_grn_line": line.name,
		},
	)
	_set_quantities(row, [line], profile)


def _set_bill_fields(receipt, grn):
	"""The fields of Business Needed Solutions and india_compliance, where they exist."""
	values = {
		"vehicle_no": grn.vehicle_no,
		"bns_supplier_invoice_attachment": grn.bill_file,
		"bns_ewaybill_no": grn.eway_no if len(grn.eway_no or "") == 12 else None,
		"bns_ewaybill_date": grn.eway_date,
		"bns_ewaybill_attachment": grn.eway_file,
		"bns_mode_of_transport": "By Hand/By Cart"
		if grn.by_hand
		else ("By Ewaybill" if grn.eway_no else None),
	}
	for field, value in values.items():
		if value and receipt.meta.has_field(field):
			receipt.set(field, value)


def _eway_required(grn, receipt):
	receipt = receipt or frappe._dict(supplier=grn.supplier, items=[], base_grand_total=0)
	return int(
		pow_eway.is_required(
			receipt,
			bill_total=grn.bill_total,
			by_hand=cint(grn.by_hand),
			unknown_goods=any(line.kind == NOT_MATCHED and not cint(line.left_out) for line in grn.lines),
		)
	)


def _attach_files(grn, receipt):
	"""Give the photos to the receipt, so that whoever may read it can open them."""
	target = receipt or grn
	for url in (grn.bill_file, grn.eway_file):
		if url:
			frappe.db.set_value(
				"File",
				{"file_url": url, "owner": frappe.session.user},
				{"attached_to_doctype": target.doctype, "attached_to_name": target.name},
				update_modified=False,
			)


# ── accounts ────────────────────────────────────────────────────────────


def apply_accounts_changes(grn, before):
	"""Accounts chose an item for a line nobody could match, or filled in bill details."""
	old = {line.name: line for line in before.lines} if before else {}
	profile = frappe.get_cached_doc("POW Profile", grn.pow_profile)
	matched = []
	for line in grn.lines:
		was = old.get(line.name)
		if line.kind != NOT_MATCHED:
			if was and (was.item_code, was.uom) != (line.item_code, line.uom):
				frappe.throw(
					_("Line {0} is already matched. Change it on the Purchase Receipt.").format(line.idx)
				)
			continue
		if not line.item_code:
			continue
		factor = flt(line.bill_factor) or 1.0
		line.update(_loose_item(line.item_code, line.uom))
		line.update(
			{
				"received_qty": flt(flt(line.bill_qty) * factor, 3),
				"damaged_qty": flt(flt(line.damaged_qty) * factor, 3),
				"bill_factor": factor,
				"kind": "Not on order",
				"matched_by": _("Accounts"),
				"left_out": 0,
			}
		)
		matched.append(line)

	receipt = frappe.get_doc("Purchase Receipt", grn.purchase_receipt) if grn.purchase_receipt else None
	if matched and not receipt:
		receipt = _make_receipt(grn, {}, profile)
		grn.purchase_receipt = receipt.name
	elif receipt:
		for line in matched:
			_append_loose(receipt, grn, line, profile)
		receipt.supplier_delivery_note = grn.bill_no
		_set_bill_fields(receipt, grn)
		if matched:
			receipt.run_method("set_missing_values")
		receipt.save()
	grn.not_matched = sum(line.kind == NOT_MATCHED and not cint(line.left_out) for line in grn.lines)
	grn.eway_required = _eway_required(grn, receipt)


def _grn_of(receipt):
	name = frappe.db.get_value("POW GRN", {"purchase_receipt": receipt.name})
	return frappe.get_doc("POW GRN", name) if name else None


def check_before_submit(receipt):
	grn = _grn_of(receipt)
	if not grn:
		return
	link = frappe.utils.get_link_to_form("POW GRN", grn.name)
	if grn.not_matched:
		frappe.throw(
			_(
				"{0} line(s) of the supplier's bill have no item yet. Choose the item or leave them out in {1}."
			).format(grn.not_matched, link),
			title=_("Items not matched"),
		)
	if _eway_required(grn, receipt):
		missing = pow_eway.missing_parts(grn.eway_no, grn.eway_date, grn.eway_file)
		if missing:
			frappe.throw(
				_("An e-way bill is compulsory for this value. Fill in {0} in {1}.").format(
					", ".join(missing), link
				),
				title=_("E-way bill"),
			)


def learn_names(receipt):
	"""Accounts has submitted, so the matches are right as they stand on the receipt."""
	grn = _grn_of(receipt)
	if not grn:
		return
	rows = {row.get("pow_grn_line"): row for row in receipt.items if row.get("pow_grn_line")}
	items = {row.item_code: row for row in receipt.items}
	for line in grn.lines:
		if not line.bill_name or cint(line.left_out):
			continue
		row = rows.get(line.name) or items.get(line.item_code)
		if row and row.uom == line.uom:
			learn(grn.supplier, line, row.item_code, row.uom, receipt.name)


def forget_names(receipt):
	unlearn(receipt.name)


def get_differences(receipt):
	"""Compare the bill and the orders with the receipt. ``None`` if it is not from the GRN screen."""
	grn = _grn_of(receipt)
	if not grn:
		return None
	counts, lines = {}, []
	for line in grn.lines:
		kind = "Left out" if line.kind == NOT_MATCHED and cint(line.left_out) else line.kind
		counts[kind] = counts.get(kind, 0) + 1
		if flt(line.damaged_qty):
			counts["Damaged"] = counts.get("Damaged", 0) + 1
		if kind == "As ordered" and not flt(line.damaged_qty):
			continue
		lines.append(
			{
				"kind": kind,
				"item_code": line.item_code or "",
				"item_name": line.item_name or "",
				"bill_name": line.bill_name or "",
				"matched_by": line.matched_by or "",
				"pending": flt(line.pending_qty),
				"received": flt(line.received_qty),
				"damaged": flt(line.damaged_qty),
				"uom": line.uom or line.bill_uom or "",
				"bill_rate": flt(line.bill_rate),
				"purchase_order": line.purchase_order or "",
			}
		)
	return {
		"grn": grn.name,
		"no_po": cint(grn.no_po),
		"not_matched": cint(grn.not_matched),
		"counts": counts,
		"lines": lines,
		"bill_no": grn.bill_no,
		"bill_date": str(grn.bill_date or ""),
		"bill_total": flt(grn.bill_total),
		"receipt_total": flt(receipt.grand_total),
		"currency": receipt.currency,
		"no_price": [
			row.idx for row in receipt.items if not flt(row.rate) and not cint(row.get("is_free_item"))
		],
		"eway_required": _eway_required(grn, receipt),
		"eway_no": grn.eway_no or "",
		"by_hand": cint(grn.by_hand),
		"received_by": frappe.db.get_value("User", grn.owner, "full_name") or grn.owner,
	}
