"""GRN: quantities, damage, the e-way bill rule, and matching a supplier's names to ours."""

import json
from unittest.mock import patch

import frappe
from frappe.utils import add_days, flt, today

from warehousesuite.api import pow_grn as api
from warehousesuite.services import pow_eway
from warehousesuite.services import pow_grn_service as service
from warehousesuite.services.pow_item_matching import name_key
from warehousesuite.tests.utils import WMSTestCase

NAMES = "POW Supplier Item Name"


def made_up_gstin(number):
	"""A GSTIN with a right check digit for a PAN that does not exist."""
	digits = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
	base = f"27AAACX{number:04d}X1Z"
	total = 0
	for i, char in enumerate(base):
		value = digits.index(char) * (2 if i % 2 else 1)
		total += value // 36 + value % 36
	return base + digits[(36 - total % 36) % 36]


class GRNCase(WMSTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.damaged = cls.make_warehouse("Damaged")
		cls.clerk = cls.make_user("clerk", roles=())
		cls.accounts = cls.make_user(
			"grnaccounts", roles=("Accounts User", "Accounts Manager", "Purchase User", "Stock User")
		)
		cls.profile = cls.make_profile(
			"GRN",
			[cls.clerk, cls.floor],
			[cls.store],
			[cls.shop],
			purchase_receipt=1,
			rejected_warehouse=cls.damaged,
		)
		cls.supplier = cls.make_supplier("One")
		if frappe.db.exists("DocType", "GST Settings"):
			frappe.db.set_single_value("GST Settings", {"enable_e_waybill": 1, "e_waybill_threshold": 50000})
			frappe.db.delete("GST E-Waybill Threshold") if frappe.db.table_exists(
				"GST E-Waybill Threshold"
			) else None
			frappe.clear_document_cache("GST Settings", "GST Settings")

	@classmethod
	def make_supplier(cls, name):
		doc = frappe.get_doc(
			{
				"doctype": "Supplier",
				"supplier_name": f"WMS Supplier {name} {cls.tag}",
				"supplier_type": "Company",
				"supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}),
			}
		)
		if doc.meta.has_field("gst_category"):
			doc.update({"gst_category": "Registered Regular", "gstin": made_up_gstin(len(name))})
		return doc.insert(ignore_permissions=True).name

	def order(self, rows, supplier=None, warehouse=None):
		po = frappe.get_doc(
			{
				"doctype": "Purchase Order",
				"supplier": supplier or self.supplier,
				"company": self.company,
				"transaction_date": today(),
				"schedule_date": today(),
				"currency": "INR",
				"items": [
					{
						"item_code": r[0],
						"qty": r[1],
						"rate": r[2],
						"uom": "Nos",
						"conversion_factor": 1,
						"warehouse": warehouse or self.store,
						"schedule_date": today(),
						**(r[3] if len(r) > 3 else {}),
					}
					for r in rows
				],
			}
		)
		po.insert(ignore_permissions=True)
		po.submit()
		return po

	def photo(self, user=None, private=1):
		from frappe.utils.file_manager import save_file

		png = b"\x89PNG\r\n\x1a\n" + frappe.generate_hash().encode()
		return self.as_user(
			user or self.clerk, save_file, "bill.png", png, None, None, is_private=private
		).file_url

	def open(self, supplier=None):
		data = self.as_user(
			self.clerk, api.get_grn_supplier, pow_profile=self.profile, supplier=supplier or self.supplier
		)
		return {line["item_code"]: line for line in data["lines"]}

	def got(self, line, received, damaged=0, **more):
		return {
			"po_detail": line["po_detail"],
			"pending": line["pending"],
			"received": received,
			"damaged": damaged,
			**more,
		}

	def receive_goods(self, lines, total=1000, eway=None, bill=None, supplier=None, user=None, **kwargs):
		return self.as_user(
			user or self.clerk,
			api.create_grn,
			pow_profile=self.profile,
			supplier=supplier or self.supplier,
			lines=json.dumps(lines),
			warehouse=self.store,
			bill=json.dumps(
				{"no": frappe.generate_hash(length=8), "date": today(), "total": total, **(bill or {})}
			),
			eway=json.dumps(eway or {}),
			**kwargs,
		)

	def match(self, name, supplier=None, **bill):
		return self.as_user(
			self.clerk,
			api.match_bill_line,
			pow_profile=self.profile,
			supplier=supplier or self.supplier,
			bill_name=name,
			**bill,
		)

	def submit(self, name):
		doc = frappe.get_doc("Purchase Receipt", name)
		doc.submit()
		return doc

	def full_eway(self):
		return {"no": "1234 5678 9012", "date": today(), "file": self.photo()}


class TestReceiving(GRNCase):
	def test_short_damaged_more_and_second_delivery(self):
		a, b, c = (self.make_item() for _ in range(3))
		po = self.order([(a, 10, 10), (b, 10, 10), (c, 10, 10)])
		lines = self.open()
		self.assertNotIn("rate", lines[a])
		res = self.receive_goods(
			[self.got(lines[a], 6), self.got(lines[b], 10, damaged=2)], vehicle_no="rj 14 x 1"
		)
		self.assertEqual(res["status"], "success", res)
		doc = frappe.get_doc("Purchase Receipt", res["purchase_receipt"])
		self.assertEqual((doc.docstatus, doc.owner), (0, self.clerk))
		self.assertEqual(
			[(r.item_code, r.received_qty, r.qty, r.rejected_qty, r.rate) for r in doc.items],
			[(a, 6, 6, 0, 10), (b, 10, 8, 2, 10)],
		)
		self.assertEqual({k: v["pending"] for k, v in self.open().items()}, {a: 4, c: 10}, "the draft counts")
		doc.submit()
		self.assertEqual(
			(self.qty(a, self.store), self.qty(b, self.store), self.qty(b, self.damaged)), (6, 8, 2)
		)
		self.assertEqual({k: v["pending"] for k, v in self.open().items()}, {a: 4, c: 10})

		more = self.receive_goods([self.got(self.open()[a], 5)])
		grn = frappe.get_doc("POW GRN", more["grn"])
		self.assertEqual(grn.lines[0].kind, "More")
		with self.assertRaises(frappe.ValidationError, msg="ERPNext's own limit still guards the order"):
			self.submit(more["purchase_receipt"])
		self.assertEqual(
			frappe.db.get_value("Purchase Order Item", {"parent": po.name, "item_code": a}, "qty"), 10
		)

	def test_damage_needs_a_warehouse(self):
		a = self.make_item()
		self.order([(a, 10, 10)])
		frappe.db.set_value("POW Profile", self.profile, "rejected_warehouse", None)
		frappe.clear_document_cache("POW Profile", self.profile)
		with self.assertRaises(frappe.ValidationError):
			self.receive_goods([self.got(self.open()[a], 5, damaged=1)])
		frappe.db.set_value("POW Profile", self.profile, "rejected_warehouse", self.damaged)
		frappe.clear_document_cache("POW Profile", self.profile)
		with self.assertRaises(frappe.ValidationError):
			self.receive_goods([self.got(self.open()[a], 5, damaged=6)])

	def test_two_orders_in_one_delivery(self):
		a, b = self.make_item(), self.make_item()
		self.order([(a, 10, 10)])
		self.order([(a, 5, 11), (b, 5, 10)])
		data = self.as_user(
			self.clerk, api.get_grn_supplier, pow_profile=self.profile, supplier=self.supplier
		)["lines"]
		res = self.receive_goods([self.got(line, line["pending"]) for line in data])
		self.submit(res["purchase_receipt"])
		self.assertEqual((self.qty(a, self.store), self.qty(b, self.store)), (15, 5))
		self.assertEqual(self.open(), {})

	def test_without_a_purchase_order(self):
		a = self.make_item(box=12)
		res = self.receive_goods(
			[{"item_code": a, "uom": "Box", "received": 2}, {"item_code": a, "uom": "Box", "received": 1}]
		)
		self.assertEqual(frappe.db.get_value("POW GRN", res["grn"], "no_po"), 1)
		doc = frappe.get_doc("Purchase Receipt", res["purchase_receipt"])
		self.assertEqual([(r.qty, r.uom, r.stock_qty) for r in doc.items], [(3, "Box", 36)])
		diff = self.as_user(self.accounts, api.get_receipt_differences, purchase_receipt=doc.name)
		self.assertEqual((diff["no_po"], diff["no_price"]), (1, [1]))
		frappe.db.set_single_value("Buying Settings", "po_required", "Yes")
		with self.assertRaises(frappe.ValidationError):
			self.receive_goods([{"item_code": a, "uom": "Nos", "received": 2}])

	def test_two_people_and_the_same_screen_twice(self):
		a = self.make_item()
		self.order([(a, 10, 10)])
		line, key = self.open()[a], frappe.generate_hash()
		bill = {"no": "B-1"}
		one = self.receive_goods([self.got(line, 4)], bill=bill, request_id=key)
		two = self.receive_goods([self.got(line, 4)], bill=bill, request_id=key)
		self.assertEqual(one["purchase_receipt"], two["purchase_receipt"])
		self.assertEqual(self.receive_goods([self.got(line, 10)], user=self.floor)["status"], "changed")
		again = self.receive_goods([self.got(self.open()[a], 1)], bill={"no": "b 1"})
		self.assertEqual(again["status"], "duplicate")
		self.assertEqual(
			self.receive_goods([self.got(self.open()[a], 1)], bill={"no": "b 1"}, duplicate_ok=1)["status"],
			"success",
		)

	def test_access(self):
		a = self.make_item()
		self.order([(a, 10, 10)], warehouse=self.other)
		self.assertEqual(self.open(), {}, "another warehouse")
		off = self.make_profile("NoGRN", self.floor, [self.store], [self.shop])
		for user, profile in ((self.outsider, self.profile), (self.floor, off), (self.portal, self.profile)):
			for fn, args in (
				(api.get_grn_suppliers, {}),
				(api.get_grn_supplier, {"supplier": self.supplier}),
				(api.get_grn_items, {}),
				(api.match_bill_line, {"supplier": self.supplier, "bill_name": "x"}),
				(
					api.create_grn,
					{"supplier": self.supplier, "lines": "[]", "warehouse": self.store, "bill": "{}"},
				),
			):
				with self.assertRaises(frappe.PermissionError, msg=fn.__name__):
					self.as_user(user, fn, pow_profile=profile, **args)
		res = self.receive_goods([{"item_code": a, "uom": "Nos", "received": 1}])
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.clerk, api.get_receipt_differences, purchase_receipt=res["purchase_receipt"])

	def test_only_own_private_photos(self):
		a = self.make_item()
		line = {"item_code": a, "uom": "Nos", "received": 1}
		for url in (self.photo(user=self.floor), "/private/files/../../site_config.json"):
			with self.assertRaises(frappe.ValidationError):
				self.receive_goods([line], bill={"file": url})
		mine = self.photo()
		res = self.receive_goods([line], bill={"file": mine})
		self.assertEqual(
			frappe.db.get_value("File", {"file_url": mine}, "attached_to_name"), res["purchase_receipt"]
		)

	def test_an_unmigrated_site_is_left_alone(self):
		a = self.make_item()
		po = self.order([(a, 10, 10)])
		with patch.object(service, "is_ready", return_value=False):
			from erpnext.buying.doctype.purchase_order.purchase_order import make_purchase_receipt

			doc = make_purchase_receipt(po.name)
			doc.insert()
			doc.submit()
			doc.cancel()


class TestEway(GRNCase):
	def setUp(self):
		super().setUp()
		if not frappe.db.exists("DocType", "GST Settings"):
			self.skipTest("india_compliance is not installed")

	def _try(self, total, eway=None, item=None, **kwargs):
		item = item or self.make_item()
		return self.receive_goods(
			[{"item_code": item, "uom": "Nos", "received": 1}], total=total, eway=eway, **kwargs
		)

	def test_both_sides_of_the_limit(self):
		self.assertEqual(self._try(49999.99)["status"], "success")
		for total in (50000, 50000.01):
			res = self._try(total)
			self.assertEqual(res["status"], "eway_required", total)
		self.assertFalse(
			frappe.db.exists("POW GRN", {"supplier": self.supplier, "bill_total": [">=", 50000]}),
			"nothing is saved",
		)
		self.assertEqual(self._try(50000, eway=self.full_eway())["status"], "success")

	def test_every_part_is_needed(self):
		for part in ("no", "date", "file"):
			self.assertEqual(self._try(60000, eway={**self.full_eway(), part: ""})["status"], "eway_required")
		self.assertEqual(
			self._try(60000, eway={**self.full_eway(), "no": "12345"})["status"], "eway_required"
		)

	def test_the_limit_is_the_one_in_gst_settings(self):
		frappe.db.set_single_value("GST Settings", "e_waybill_threshold", 100000)
		self.assertEqual(self._try(99999)["status"], "success")
		self.assertEqual(self._try(100000)["status"], "eway_required")
		frappe.db.set_single_value("GST Settings", "enable_e_waybill", 0)
		self.assertEqual(self._try(900000)["status"], "success")

	def test_value_of_the_order_counts_when_the_bill_says_less(self):
		a = self.make_item()
		self.order([(a, 100, 600)])
		self.assertEqual(
			self.receive_goods([self.got(self.open()[a], 100)], total=10)["status"], "eway_required"
		)

	def test_the_value_includes_gst(self):
		a = self.make_item()
		self.order([(a, 90, 500)])
		res = self.receive_goods([self.got(self.open()[a], 90)], total=10, eway=self.full_eway())
		doc = frappe.get_doc("Purchase Receipt", res["purchase_receipt"])
		if doc.base_grand_total == doc.base_net_total:
			self.skipTest("this company has no GST template for the order")
		self.assertEqual(doc.base_net_total, 45000)
		self.assertEqual(
			frappe.db.get_value("POW GRN", res["grn"], "eway_required"), 1, "53,100 with 18% GST"
		)

	def test_services_only(self):
		service_item = self.make_item(is_stock_item=0, gst_hsn_code="998311")
		self.assertEqual(self._try(90000, item=service_item)["status"], "success")

	def test_unknown_goods_count(self):
		res = self.receive_goods([{"bill_name": "Something new", "bill_qty": 1}], total=90000)
		self.assertEqual(res["status"], "eway_required")

	def test_unregistered_supplier_and_by_hand(self):
		if pow_eway.by_hand_is_known():
			self.assertEqual(self._try(90000, eway={"by_hand": 1})["status"], "success")
		frappe.db.set_value("Supplier", self.supplier, {"gst_category": "Unregistered", "gstin": None})
		self.assertEqual(self._try(90000)["status"], "success")

	def test_without_india_compliance(self):
		with patch.object(pow_eway, "default_threshold", return_value=0.0):
			self.assertEqual(self._try(900000)["status"], "success")

	def test_accounts_can_not_submit_past_the_limit_without_it(self):
		a = self.make_item()
		res = self.receive_goods([{"item_code": a, "uom": "Nos", "received": 1}], total=100)
		doc = frappe.get_doc("Purchase Receipt", res["purchase_receipt"])
		doc.items[0].rate = 80000
		doc.save()
		with self.assertRaises(frappe.ValidationError):
			doc.submit()
		grn = frappe.get_doc("POW GRN", res["grn"])
		grn.update({"eway_no": "123456789012", "eway_date": today(), "eway_file": "/private/files/x.pdf"})
		grn.save()
		self.submit(doc.name)


class TestMatching(GRNCase):
	def test_keys(self):
		self.assertEqual(name_key("  GULAL-Red (100g) "), name_key("gulal red 100G"))
		self.assertNotEqual(name_key("गुलाल लाल"), name_key("गलल लल"))

	def _learn(self, item, name, supplier=None, uom="Nos", bill_uom="", factor=1):
		res = self.receive_goods(
			[
				{
					"item_code": item,
					"uom": uom,
					"bill_name": name,
					"bill_qty": 1,
					"bill_uom": bill_uom,
					"bill_factor": factor,
				}
			],
			supplier=supplier,
		)
		return res["purchase_receipt"]

	def test_learned_only_on_submit_and_forgotten_on_cancel(self):
		a = self.make_item("Rose")
		receipt = self._learn(a, "RG 100 GM")
		self.assertEqual(self.match("rg-100 gm")["status"], "none", "a draft teaches nothing")
		doc = self.submit(receipt)
		found = self.match("rg-100 gm")
		self.assertEqual((found["status"], found["by"]), ("matched", "Learned name"))
		self.assertEqual(found["candidates"][0]["item_code"], a)
		self.assertEqual(self.match("rg 100 gm", supplier=self.make_supplier("Two"))["status"], "none")
		doc.cancel()
		self.assertEqual(self.match("rg-100 gm")["status"], "none")

	def test_conversion_is_learned_for_that_unit_only(self):
		a = self.make_item("Carton")
		self.submit(self._learn(a, "Mix colour", bill_uom="CTN", factor=48))
		self.assertEqual(self.qty(a, self.store), 48)
		self.assertEqual(self.match("mix colour", uom="ctn")["candidates"][0]["factor"], 48)
		self.assertIsNone(self.match("mix colour", uom="Bag")["candidates"][0]["factor"], "must be asked")

	def test_one_name_for_two_items_always_asks(self):
		a, b = self.make_item("Red"), self.make_item("Blue")
		self.submit(self._learn(a, "Assorted colour"))
		self.submit(self._learn(b, "Assorted colour"))
		found = self.match("Assorted Colour")
		self.assertEqual(found["status"], "choose")
		self.assertEqual({c["item_code"] for c in found["candidates"]}, {a, b})

	def test_same_item_on_two_orders_asks_which(self):
		a = self.make_item("Twice")
		self.submit(self._learn(a, "Double"))
		self.order([(a, 10, 10)])
		self.assertEqual(self.match("double")["status"], "matched")
		self.order([(a, 20, 10)])
		self.assertEqual(self.match("double")["status"], "choose")

	def test_part_number_and_barcode(self):
		a, b = self.make_item("Part"), self.make_item("Code")
		doc = frappe.get_doc("Item", a)
		doc.append("supplier_items", {"supplier": self.supplier, "supplier_part_no": "PX-77"})
		doc.save()
		doc = frappe.get_doc("Item", b)
		doc.append("barcodes", {"barcode": "8900000000017"})
		doc.save()
		self.assertEqual(self.match("zzz", part_no="PX-77")["candidates"][0]["item_code"], a)
		self.assertEqual(self.match("zzz", part_no="8900000000017")["candidates"][0]["item_code"], b)
		self.assertEqual(self.match("zzz", part_no="PX-7")["status"], "none")
		self.assertEqual(
			self.match("zzz", part_no="PX-77", supplier=self.make_supplier("Three"))["status"], "none"
		)

	def test_order_lines_are_only_suggested(self):
		names = ["Gulal Red 100g", "Gulal Pink 100g", "Gulal Blue 100g", "Gulal Green 100g", "Steel Rack"]
		codes = [self.make_item(f"S{i}", item_name=n) for i, n in enumerate(names)]
		self.order([(c, 10 + i, 20 + i) for i, c in enumerate(codes)])
		found = self.match("GULAL RED 100 G", rate=20, qty=10)
		self.assertEqual(found["status"], "choose", "never taken by itself")
		self.assertLessEqual(len(found["candidates"]), 3)
		self.assertEqual(found["candidates"][0]["item_code"], codes[0])
		self.assertIn("same rate", found["candidates"][0]["why"])
		self.assertNotIn("rate", found["candidates"][0])
		self.assertEqual(self.match("Completely different thing")["status"], "none")
		self.assertEqual(self.match("100 GMS GULAL GREEN")["candidates"][0]["item_code"], codes[3])

	def test_not_matched_waits_for_accounts(self):
		a, new = self.make_item(), self.make_item("New", box=12)
		self.order([(a, 10, 10)])
		res = self.receive_goods(
			[self.got(self.open()[a], 10), {"bill_name": "Kesar Tika", "bill_qty": 3, "bill_uom": "Pkt"}]
		)
		self.assertEqual(res["not_matched"], 1)
		items = frappe.db.count("Item")
		with self.assertRaises(frappe.ValidationError):
			self.submit(res["purchase_receipt"])
		grn = frappe.get_doc("POW GRN", res["grn"])
		grn.lines[1].update({"item_code": new, "uom": "Nos", "bill_factor": 12})
		frappe.set_user(self.accounts)
		grn.save()
		frappe.set_user("Administrator")
		self.submit(res["purchase_receipt"])
		self.assertEqual(self.qty(new, self.store), 36)
		self.assertEqual(frappe.db.count("Item"), items)
		found = self.match("kesar tika", uom="pkt")
		self.assertEqual((found["status"], found["candidates"][0]["factor"]), ("matched", 12))

	def test_only_unknown_items(self):
		new = self.make_item("Later")
		res = self.receive_goods(
			[{"bill_name": "Unknown one", "bill_qty": 3}, {"bill_name": "Not ours", "bill_qty": 1}]
		)
		self.assertIsNone(res["purchase_receipt"])
		grn = frappe.get_doc("POW GRN", res["grn"])
		grn.lines[0].item_code = new
		grn.lines[1].left_out = 1
		grn.save()
		self.submit(grn.purchase_receipt)
		self.assertEqual(self.qty(new, self.store), 3)
		self.assertEqual(self.match("Not ours")["status"], "none")

	def test_accounts_corrects_a_learned_name(self):
		a, b = self.make_item("Wrong"), self.make_item("Right")
		self.submit(self._learn(a, "Old name"))
		frappe.set_user(self.accounts)
		doc = frappe.get_doc(NAMES, {"supplier": self.supplier, "item_code": a})
		doc.item_code = b
		doc.save()
		frappe.set_user("Administrator")
		self.assertEqual(self.match("old name")["candidates"][0]["item_code"], b)
		doc.db_set("disabled", 1)
		self.assertEqual(self.match("old name")["status"], "none")

	def test_accounts_changed_the_item_on_the_receipt(self):
		a, b = self.make_item("First"), self.make_item("Second")
		receipt = frappe.get_doc("Purchase Receipt", self._learn(a, "Swapped"))
		receipt.items[0].update({"item_code": b, "item_name": b})
		receipt.save()
		receipt.submit()
		self.assertEqual(self.match("swapped")["candidates"][0]["item_code"], b)
