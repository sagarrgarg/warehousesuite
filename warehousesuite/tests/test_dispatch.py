"""Dispatch: 150 lines with changes, both choices for the rest, submit, invoice, cancel."""

import json

import frappe
from frappe.utils import flt, today

from warehousesuite.api import pow_dispatch as api
from warehousesuite.services import pow_dispatch_service as service
from warehousesuite.tests.utils import WMSTestCase


class DispatchCase(WMSTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.accounts = cls.make_user(
			"accounts", roles=("Accounts User", "Accounts Manager", "Sales User", "Stock User")
		)
		cls.loader = cls.make_user("loader", roles=())
		cls.profile = cls.make_profile(
			"Dispatch", [cls.loader, cls.floor], [cls.store], [cls.shop], delivery_note=1
		)
		cls.price_list = (
			frappe.get_doc(
				{
					"doctype": "Price List",
					"price_list_name": f"WMS PL {cls.tag}",
					"currency": "INR",
					"selling": 1,
					"enabled": 1,
				}
			)
			.insert(ignore_permissions=True)
			.name
		)
		cls.customer = (
			frappe.get_doc(
				{
					"doctype": "Customer",
					"customer_name": f"WMS Party {cls.tag}",
					"customer_type": "Company",
					"customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}),
					"territory": frappe.db.get_value("Territory", {"is_group": 0}),
				}
			)
			.insert(ignore_permissions=True)
			.name
		)

	def priced_item(self, rate=0, **kwargs):
		code = self.make_item(**kwargs)
		if rate:
			frappe.get_doc(
				{
					"doctype": "Item Price",
					"item_code": code,
					"price_list": self.price_list,
					"price_list_rate": rate,
					"uom": "Nos",
				}
			).insert(ignore_permissions=True)
		return code

	def order(self, rows, warehouse=None):
		"""rows: [(item, qty, rate, {more})]"""
		so = frappe.get_doc(
			{
				"doctype": "Sales Order",
				"customer": self.customer,
				"company": self.company,
				"transaction_date": today(),
				"delivery_date": today(),
				"currency": "INR",
				"selling_price_list": self.price_list,
				"ignore_pricing_rule": 1,
				"items": [
					{
						"item_code": r[0],
						"qty": r[1],
						"rate": r[2],
						"price_list_rate": r[2],
						"uom": "Nos",
						"conversion_factor": 1,
						"warehouse": warehouse or self.store,
						"delivery_date": today(),
						**(r[3] if len(r) > 3 else {}),
					}
					for r in rows
				],
			}
		)
		so.insert(ignore_permissions=True)
		so.submit()
		return so

	def open(self, so, user=None):
		return self.as_user(
			user or self.loader, api.get_dispatch_order, pow_profile=self.profile, sales_order=so.name
		)

	def load(self, so, changes=None, extras=None, screen=None, user=None, **kwargs):
		"""changes: {line number: {loaded/other_item/...}}; every other line as pending."""
		screen = screen or self.open(so)
		lines = []
		for line in screen["lines"]:
			if line["pending"] <= 0:
				continue
			entry = {"so_detail": line["so_detail"], "pending": line["pending"], "loaded": line["pending"]}
			entry.update((changes or {}).get(line["idx"], {}))
			lines.append(entry)
		return self.as_user(
			user or self.loader,
			api.create_dispatch,
			pow_profile=self.profile,
			sales_order=so.name,
			lines=json.dumps(lines),
			extras=json.dumps(extras or []),
			**kwargs,
		)

	def submit(self, note):
		doc = frappe.get_doc("Delivery Note", note)
		doc.submit()
		return doc

	def invoice(self, note):
		from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice

		si = make_sales_invoice(note)
		si.insert(ignore_permissions=True)
		si.submit()
		return si

	def line(self, so, idx):
		return frappe.db.get_value(
			"Sales Order Item",
			{"parent": so.name, "idx": idx},
			["qty", "delivered_qty", "billed_amt", "amount", "pow_closed_qty"],
			as_dict=True,
		)

	def pending(self, so):
		return {line["idx"]: line["pending"] for line in self.open(so)["lines"] if line["pending"]}

	def status(self, so):
		return frappe.db.get_value("Sales Order", so.name, "status")

	def differences(self, note):
		return self.as_user(self.accounts, api.get_delivery_note_differences, delivery_note=note)


class TestBigOrder(DispatchCase):
	"""150 lines, 12 of them different: 3 less, 1 not loaded, 3 more, 5 changed; and 2 extra items."""

	def setUp(self):
		super().setUp()
		if not hasattr(type(self), "items"):
			type(self).items = None
		self.goods = [self.priced_item(10) for _ in range(150)]
		self.new = [self.priced_item(20) for _ in range(5)]
		self.extra_priced, self.extra_free = self.priced_item(7), self.priced_item(0)
		for code in [*self.goods, *self.new, self.extra_priced, self.extra_free]:
			self.add_stock(code, self.store, 100, rate=1)
		self.so = self.order([(code, 10, 10) for code in self.goods])
		self.changes = {
			1: {"loaded": 4},
			2: {"loaded": 7},
			3: {"loaded": 9},
			4: {"loaded": 0},
			5: {"loaded": 15},
			6: {"loaded": 11},
			7: {"loaded": 40},
		}
		for n, code in enumerate(self.new):
			self.changes[8 + n] = {"loaded": 0, "other_item": code, "other_uom": "Nos", "other_qty": 10 + n}
		self.changes[12]["loaded"] = 6  # partly the ordered item, partly another one
		self.extras = [
			{"item_code": self.extra_priced, "uom": "Nos", "qty": 3},
			{"item_code": self.extra_free, "uom": "Nos", "qty": 2},
		]

	def _full_round(self, rest, pending_after, closed_after):
		res = self.load(
			self.so,
			self.changes,
			self.extras,
			rest=rest,
			vehicle_no="rj 14 ab 1234",
			driver_name="Test Driver",
		)
		self.assertEqual(res["status"], "success", res)
		self.assertEqual(
			res["counts"],
			{"As ordered": 138, "Less": 3, "Not loaded": 1, "More": 3, "Changed": 5, "Extra": 2},
		)
		note = frappe.get_doc("Delivery Note", res["delivery_note"])
		self.assertEqual(
			(note.docstatus, note.vehicle_no, note.driver_name), (0, "RJ14AB1234", "Test Driver")
		)

		# a draft changes nothing on the order, but the next truck does not get the same goods
		self.assertEqual(self.line(self.so, 1).delivered_qty, 0)
		self.assertEqual(self.line(self.so, 8).pow_closed_qty, 0)
		self.assertEqual(self.pending(self.so), pending_after)

		diff = self.differences(note.name)
		self.assertEqual(diff["before"], 150 * 10 * 10)
		self.assertEqual(diff["no_price"], 1)
		self.assertEqual(len(diff["lines"]), 14)
		self.assertAlmostEqual(diff["after"], note.total, 2)

		self.submit(note.name)
		self.assertEqual(self.pending(self.so), pending_after)
		self.assertEqual(
			{
				i: self.line(self.so, i).pow_closed_qty
				for i in range(1, 13)
				if self.line(self.so, i).pow_closed_qty
			},
			closed_after,
		)
		delivered = {i: self.line(self.so, i).delivered_qty for i in range(1, 14)}
		self.assertEqual(
			delivered, {1: 4, 2: 7, 3: 9, 4: 0, 5: 10, 6: 10, 7: 10, 8: 0, 9: 0, 10: 0, 11: 0, 12: 6, 13: 10}
		)
		self.assertEqual(
			{self.line(self.so, i).qty for i in (1, 7, 8)}, {10}, "the order itself is not rewritten"
		)

		si = self.invoice(note.name)
		note.reload()
		sold = {}
		for row in si.items:
			sold[row.item_code] = sold.get(row.item_code, 0) + row.qty
		sent = {}
		for row in note.items:
			sent[row.item_code] = sent.get(row.item_code, 0) + row.qty
		self.assertEqual(sold, sent)
		self.assertEqual(len({r.dn_detail for r in si.items}), len(note.items), "each row billed once")
		self.assertAlmostEqual(si.net_total, note.net_total, 2)
		self.assertAlmostEqual(note.per_billed, 100, 1)
		self.assertEqual(self.line(self.so, 1).billed_amt, 40)
		self.assertEqual(
			self.line(self.so, 7).billed_amt, 100, "the extra 30 are not billed on the order line"
		)
		self.assertEqual(self.line(self.so, 8).billed_amt, 0)
		return note, si

	def test_keep_pending(self):
		less = {1: 6, 2: 3, 3: 1, 4: 10}
		changed = {8: 10, 9: 10, 10: 10, 11: 10, 12: 4}
		note, si = self._full_round("Keep pending", less, changed)
		self.assertEqual(self.status(self.so), "To Deliver and Bill")

		# second truck brings the rest
		second = self.load(self.so)
		self.submit(second["delivery_note"])
		self.assertEqual(self.pending(self.so), {})
		self.assertNotEqual(self.status(self.so), "Closed", "it still has to be invoiced")
		si2 = self.invoice(second["delivery_note"])
		self.assertEqual(self.status(self.so), "Closed")

		# undo everything in the reverse order
		si2.cancel()
		self.assertEqual(self.status(self.so), "To Deliver and Bill")
		frappe.get_doc("Delivery Note", second["delivery_note"]).cancel()
		self.assertEqual(self.pending(self.so), less)
		si.reload()
		si.cancel()
		note.reload()
		note.cancel()
		self.assertEqual(len(self.pending(self.so)), 150)
		self.assertEqual(set(self.pending(self.so).values()), {10})
		self.assertFalse(
			frappe.db.count("Sales Order Item", {"parent": self.so.name, "pow_closed_qty": [">", 0]})
		)
		self.assertEqual(flt(frappe.db.get_value("Sales Order", self.so.name, "per_delivered")), 0)
		self.assertEqual(flt(frappe.db.get_value("Sales Order", self.so.name, "per_billed")), 0)

	def test_close_the_rest(self):
		closed = {1: 6, 2: 3, 3: 1, 4: 10, 8: 10, 9: 10, 10: 10, 11: 10, 12: 4}
		note, si = self._full_round("Close the rest", {}, closed)
		self.assertEqual(self.status(self.so), "Closed")
		names = [
			o["sales_order"]
			for o in self.as_user(self.loader, api.get_dispatch_orders, pow_profile=self.profile)["orders"]
		]
		self.assertNotIn(self.so.name, names)

		si.cancel()
		self.assertNotEqual(self.status(self.so), "Closed")
		note.reload()
		note.cancel()
		self.assertEqual(len(self.pending(self.so)), 150)


class TestRates(DispatchCase):
	def test_rates_of_extra_and_changed_lines(self):
		a, b, c = self.priced_item(100), self.priced_item(200), self.priced_item(0)
		so = self.order(
			[(a, 10, 90, {"price_list_rate": 100, "discount_percentage": 10}), (a, 5, 50)]
			if False
			else [(a, 10, 90, {"price_list_rate": 100, "discount_percentage": 10})]
		)
		res = self.load(
			so,
			{1: {"loaded": 12, "other_item": b, "other_uom": "Nos", "other_qty": 2}},
			[{"item_code": c, "uom": "Nos", "qty": 1}],
		)
		rows = frappe.get_doc("Delivery Note", res["delivery_note"]).items
		self.assertEqual(
			[(r.item_code, r.qty, r.rate, bool(r.so_detail)) for r in rows],
			[(a, 10, 90, True), (a, 2, 90, False), (b, 2, 180, False), (c, 1, 0, False)],
		)
		self.assertEqual(rows[2].discount_percentage, 10)
		self.assertIn("Instead of", rows[2].pow_dispatch_mark)

	def test_triple_compounded_discount(self):
		meta = frappe.get_meta("Sales Order Item")
		if not (
			service._is_triple_discount.__name__
			and frappe.db.exists("DocType", "BNS Settings")
			and meta.has_field("custom_d1_")
		):
			self.skipTest("Business Needed Solutions is not installed")
		frappe.db.set_single_value("BNS Settings", "discount_type", "Triple Compounded")
		a, b = self.priced_item(100), self.priced_item(200)
		rate = 100 * 0.9 * 0.95 * 0.98
		so = self.order(
			[
				(
					a,
					10,
					rate,
					{
						"price_list_rate": 100,
						"custom_d1_": 10,
						"custom_d2_": 5,
						"custom_d3_": 2,
						"discount_percentage": 100 - rate,
					},
				)
			]
		)
		res = self.load(so, {1: {"loaded": 0, "other_item": b, "other_uom": "Nos", "other_qty": 10}})
		row = frappe.get_doc("Delivery Note", res["delivery_note"]).items[0]
		self.assertEqual((row.custom_d1_, row.custom_d2_, row.custom_d3_), (10, 5, 2))
		self.assertAlmostEqual(row.rate, rate * 2, 2)

	def test_the_app_never_sees_a_rate(self):
		a = self.priced_item(123.45)
		so = self.order([(a, 10, 123.45)])
		seen = json.dumps(self.open(so)) + json.dumps(
			self.as_user(self.loader, api.get_dispatch_orders, pow_profile=self.profile), default=str
		)
		self.assertNotIn("123.45", seen)
		self.assertNotIn("1234.5", seen)
		self.assertNotIn("rate", seen)
		res = self.load(so)
		self.assertEqual(set(res), {"status", "delivery_note", "dispatch", "counts"})


class TestRules(DispatchCase):
	def test_access(self):
		a = self.priced_item(10)
		so = self.order([(a, 10, 10)])
		off = self.make_profile("NoDispatch", self.floor, [self.store], [self.shop], delivery_note=0)
		for user, profile in ((self.outsider, self.profile), (self.floor, off)):
			for fn, args in (
				(api.get_dispatch_orders, {}),
				(api.get_dispatch_order, {"sales_order": so.name}),
				(api.create_dispatch, {"sales_order": so.name, "lines": "[]"}),
			):
				with self.assertRaises(frappe.PermissionError):
					self.as_user(user, fn, pow_profile=profile, **args)
		with self.assertRaises(frappe.PermissionError):
			self.as_user(
				self.loader,
				api.create_dispatch,
				pow_profile=self.profile,
				sales_order=so.name,
				lines="[]",
				warehouse=self.other,
			)
		res = self.load(so)
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.loader, api.get_delivery_note_differences, delivery_note=res["delivery_note"])

	def test_only_lines_of_the_profile_warehouses(self):
		a, b = self.priced_item(10), self.priced_item(10)
		so = self.order([(a, 10, 10), (b, 5, 10, {"warehouse": self.other})])
		self.assertEqual(self.pending(so), {1: 10})
		self.add_stock(a, self.store, 50)
		res = self.load(so, {1: {"loaded": 3}}, rest="Close the rest")
		self.submit(res["delivery_note"])
		self.invoice(res["delivery_note"])
		self.assertEqual(self.line(so, 2).pow_closed_qty, 0)
		self.assertNotEqual(self.status(so), "Closed", "the other warehouse still has to deliver")

	def test_two_people_open_the_same_order(self):
		a = self.priced_item(10)
		so = self.order([(a, 10, 10)])
		first, second = self.open(so), self.open(so, user=self.floor)
		self.assertEqual(self.load(so, {1: {"loaded": 4}}, screen=first)["status"], "success")
		late = self.load(so, screen=second, user=self.floor)
		self.assertEqual(late["status"], "changed", late)
		self.assertEqual(frappe.db.count("Delivery Note Item", {"against_sales_order": so.name}), 1)
		self.assertEqual(self.pending(so), {1: 6})

	def test_same_screen_saved_twice(self):
		a = self.priced_item(10)
		so = self.order([(a, 10, 10)])
		screen, key = self.open(so), frappe.generate_hash()
		one = self.load(so, {1: {"loaded": 4}}, screen=screen, request_id=key)
		two = self.load(so, {1: {"loaded": 4}}, screen=screen, request_id=key)
		self.assertEqual(one["delivery_note"], two["delivery_note"])

	def test_deleted_draft_gives_everything_back(self):
		a, b = self.priced_item(10), self.priced_item(10)
		so = self.order([(a, 10, 10)])
		res = self.load(
			so,
			{1: {"loaded": 0, "other_item": b, "other_uom": "Nos", "other_qty": 10}},
			rest="Close the rest",
		)
		self.assertEqual(self.pending(so), {})
		frappe.delete_doc("Delivery Note", res["delivery_note"])
		self.assertEqual(self.pending(so), {1: 10})
		self.assertFalse(frappe.db.exists("POW Dispatch", res["dispatch"]))

	def test_accounts_takes_the_other_item_off(self):
		a, b, c = self.priced_item(10), self.priced_item(10), self.priced_item(10)
		self.add_stock(c, self.store, 10)
		so = self.order([(a, 10, 10), (c, 5, 10)])
		res = self.load(
			so, {1: {"loaded": 0, "other_item": b, "other_uom": "Nos", "other_qty": 10}}, rest="Keep pending"
		)
		doc = frappe.get_doc("Delivery Note", res["delivery_note"])
		doc.items = [r for r in doc.items if r.item_code != b]
		doc.save()
		doc.submit()
		self.assertEqual(self.pending(so), {1: 10})

	def test_accounts_can_change_the_choice_on_the_draft(self):
		a = self.priced_item(10)
		self.add_stock(a, self.store, 50)
		so = self.order([(a, 10, 10)])
		res = self.load(so, {1: {"loaded": 4}}, rest="Keep pending")
		dispatch = frappe.get_doc("POW Dispatch", res["dispatch"])
		dispatch.rest = "Close the rest"
		dispatch.save()
		self.submit(res["delivery_note"])
		self.assertEqual(self.pending(so), {})

	def test_cancel_and_amend_keeps_the_dispatch(self):
		a = self.priced_item(10)
		self.add_stock(a, self.store, 50)
		so = self.order([(a, 10, 10)])
		res = self.load(so, {1: {"loaded": 4}}, rest="Close the rest")
		doc = self.submit(res["delivery_note"])
		doc.cancel()
		self.assertEqual(self.pending(so), {1: 10})
		new = frappe.copy_doc(doc)
		new.amended_from = doc.name
		new.docstatus = 0
		new.insert()
		new.submit()
		self.assertEqual(self.pending(so), {})
		self.assertEqual(self.line(so, 1).pow_closed_qty, 6)

	def test_order_closed_by_hand_stays_closed(self):
		a = self.priced_item(10)
		self.add_stock(a, self.store, 50)
		so = self.order([(a, 10, 10)])
		res = self.load(so, {1: {"loaded": 4}}, rest="Keep pending")
		self.submit(res["delivery_note"])
		frappe.get_doc("Sales Order", so.name).update_status("Closed")
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc("Delivery Note", res["delivery_note"]).cancel()

	def test_same_other_item_on_two_lines(self):
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", 0)
		a, b, x = self.priced_item(10), self.priced_item(10), self.priced_item(10)
		self.add_stock(x, self.store, 50)
		so = self.order([(a, 10, 10), (b, 5, 10)])
		swap = {"loaded": 0, "other_item": x, "other_uom": "Nos"}
		res = self.load(so, {1: {**swap, "other_qty": 10}, 2: {**swap, "other_qty": 5}})
		self.submit(res["delivery_note"])
		self.assertEqual(self.invoice(res["delivery_note"]).net_total, 150)
		self.assertEqual(self.status(so), "Closed")

	def test_nothing_loaded_is_refused(self):
		so = self.order([(self.priced_item(10), 10, 10)])
		with self.assertRaises(frappe.ValidationError):
			self.load(so, {1: {"loaded": 0}})

	def test_boxes(self):
		a = self.make_item(box=12)
		self.add_stock(a, self.store, 500)
		so = self.order([(a, 10, 120, {"uom": "Box", "conversion_factor": 12})])
		res = self.load(so, {1: {"loaded": 4}})
		self.submit(res["delivery_note"])
		self.assertEqual(self.qty(a, self.store), 500 - 48)
		self.assertEqual(self.pending(so), {1: 6})

	def test_pending_report_counts_boxes_and_closed_lines(self):
		from warehousesuite.services.pow_so_pending_report_service import get_so_pending_delivery_lines

		a = self.make_item(box=12)
		self.add_stock(a, self.store, 500)
		so = self.order([(a, 10, 120, {"uom": "Box", "conversion_factor": 12})])
		res = self.load(so, {1: {"loaded": 4}}, rest="Keep pending")
		self.submit(res["delivery_note"])

		def shown():
			data = get_so_pending_delivery_lines(self.company, {"sales_order": so.name}, [self.store])
			return [r["pending_qty"] for r in data["rows"]]

		self.assertEqual(shown(), [72], "6 boxes of 12")
		res = self.load(so, {1: {"loaded": 1}}, rest="Close the rest")
		self.submit(res["delivery_note"])
		self.assertEqual(shown(), [])

	def test_an_unmigrated_site_is_left_alone(self):
		from unittest.mock import patch

		with patch.object(service, "is_ready", return_value=False):
			a = self.priced_item(10)
			self.add_stock(a, self.store, 50)
			so = self.order([(a, 10, 10)])
			from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note

			note = make_delivery_note(so.name)
			note.insert()
			note.submit()
			si = self.invoice(note.name)
			si.cancel()
			frappe.get_doc("Delivery Note", note.name).cancel()
