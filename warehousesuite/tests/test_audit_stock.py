"""Regression tests for the stock faults found in the December 2026 audit."""

import frappe
from frappe.utils import flt

from warehousesuite.tests.utils import WMSTestCase
from warehousesuite.warehousesuite.doctype.pow_stock_concern import pow_stock_concern as concerns
from warehousesuite.warehousesuite.page.pow_dashboard import pow_dashboard as pow


class TestTransfers(WMSTestCase):
	def test_partial_receive_in_boxes_keeps_the_rest_receivable(self):
		item = self.make_item(box=12)
		self.add_stock(item, self.store, 240)
		sent = self.send([{"item_code": item, "qty": 10, "uom": "Box"}])
		self.assertEqual(sent["status"], "success", sent)
		row = self.incoming(sent["stock_entry"])["items"][0]
		self.assertEqual(row["remaining_qty"], 10)

		got = self.receive(
			sent["stock_entry"], [{"item_code": item, "qty": 2, "ste_detail": row["ste_detail"]}]
		)
		self.assertEqual(got["status"], "success", got)
		self.assertEqual(self.qty(item, self.shop), 24)

		group = self.incoming(sent["stock_entry"])
		self.assertIsNotNone(group, "8 boxes are still in transit but vanished from the incoming list")
		self.assertEqual(group["items"][0]["remaining_qty"], 8)

		pending = self.as_user(self.floor, pow.get_pending_sent_transfers, pow_profile=self.send_profile)
		mine = next(p for p in pending if p["name"] == sent["stock_entry"])
		self.assertEqual(mine["items"][0]["remaining_qty"], 8)

		rest = self.receive(
			sent["stock_entry"], [{"item_code": item, "qty": 8, "ste_detail": row["ste_detail"]}]
		)
		self.assertEqual(rest["status"], "success", rest)
		self.assertEqual(self.qty(item, self.shop), 120)
		self.assertEqual(self.qty(item, self.transit), 0)
		self.assertIsNone(self.incoming(sent["stock_entry"]))

	def test_unit_without_conversion_is_refused(self):
		item = self.make_item()
		self.add_stock(item, self.store, 50)
		sent = self.send([{"item_code": item, "qty": 2, "uom": "Box"}])
		self.assertEqual(sent["status"], "error", "2 Box was moved as 2 Nos")
		self.assertEqual(self.qty(item, self.store), 50)

	def test_negative_quantity_is_refused(self):
		item = self.make_item()
		self.add_stock(item, self.store, 50)
		sent = self.send([{"item_code": item, "qty": -5, "uom": "Nos"}])
		self.assertEqual(sent["status"], "error")
		self.assertEqual(self.qty(item, self.store), 50)

	def test_batch_quantities_must_add_up(self):
		item = self.make_item(has_batch_no=1)
		a = f"A-{item}"
		self.add_stock(item, self.store, 6, batch_no=a)
		self.add_stock(item, self.store, 20, batch_no=f"B-{item}")
		sent = self.send(
			[{"item_code": item, "qty": 10, "uom": "Nos"}],
			batch_serial_data=frappe.as_json({item: [{"batch_no": a, "qty": 6}]}),
		)
		self.assertEqual(sent["status"], "error", "10 was asked, 6 was sent without a word")

	def test_same_send_twice_makes_one_transfer(self):
		item = self.make_item()
		self.add_stock(item, self.store, 50)
		line = [{"item_code": item, "qty": 5, "uom": "Nos"}]
		request_id = frappe.generate_hash(length=16)
		first = self.send(line, request_id=request_id)
		second = self.send(line, request_id=request_id)
		self.assertEqual(first["stock_entry"], second["stock_entry"])
		self.assertEqual(self.qty(item, self.store), 45)

	def test_receive_twice_with_same_request_receives_once(self):
		item = self.make_item()
		self.add_stock(item, self.store, 50)
		sent = self.send([{"item_code": item, "qty": 10, "uom": "Nos"}])
		row = self.incoming(sent["stock_entry"])["items"][0]
		line = [{"item_code": item, "qty": 3, "ste_detail": row["ste_detail"]}]
		request_id = frappe.generate_hash(length=16)
		self.receive(sent["stock_entry"], line, request_id=request_id)
		self.receive(sent["stock_entry"], line, request_id=request_id)
		self.assertEqual(self.qty(item, self.shop), 3)

	def test_company_comes_from_the_profile(self):
		item = self.make_item()
		self.add_stock(item, self.store, 5)
		wrong = frappe.db.get_value("Company", {"name": ["!=", self.company]})
		sent = self.send([{"item_code": item, "qty": 1, "uom": "Nos"}], company=wrong)
		self.assertEqual(sent["status"], "success", sent)


class TestScope(WMSTestCase):
	def test_warehouses_under_a_nested_group_are_in_scope(self):
		from warehousesuite.utils.pow_warehouse_scope import get_pow_profile_source_warehouse_scope

		top = self.make_warehouse("Top", is_group=1)
		mid = self.make_warehouse("Mid", parent=top, is_group=1)
		leaf = self.make_warehouse("Leaf", parent=mid)
		profile = self.make_profile("Nested", self.floor, [top], [self.shop])
		self.assertIn(leaf, get_pow_profile_source_warehouse_scope(profile))
		self.assertNotIn(mid, get_pow_profile_source_warehouse_scope(profile))


class TestConcernRevert(WMSTestCase):
	def _sent_with_concern(self, item, lines, **kwargs):
		sent = self.send(lines, **kwargs)
		self.assertEqual(sent["status"], "success", sent)
		return sent["stock_entry"]

	def _concern(self, stock_entry):
		res = self.as_user(
			self.receiver,
			pow.create_concerns_from_discrepancies,
			concern_data=frappe.as_json(
				{"concern_type": "Quantity Mismatch", "concern_description": "short", "priority": "Medium"}
			),
			source_document_type="Stock Entry",
			source_document=stock_entry,
			pow_profile=self.shop_profile,
		)
		self.assertEqual(res["status"], "success", res)
		return res["concern_ids"][0]

	def _revert(self, concern, items):
		try:
			return self.as_user(
				self.receiver,
				concerns.create_revert_transfer,
				concern_name=concern,
				items=frappe.as_json(items),
			)
		except frappe.ValidationError as e:
			return {"status": "error", "message": str(e)}

	def test_revert_cannot_exceed_what_is_still_in_transit(self):
		item = self.make_item()
		self.add_stock(item, self.store, 100)
		first = self._sent_with_concern(item, [{"item_code": item, "qty": 10, "uom": "Nos"}])
		self._sent_with_concern(item, [{"item_code": item, "qty": 10, "uom": "Nos"}])
		row = self.incoming(first)["items"][0]
		self.receive(first, [{"item_code": item, "qty": 6, "ste_detail": row["ste_detail"]}])
		concern = self._concern(first)

		shown = self.as_user(self.receiver, concerns.get_source_entry_items, concern_name=concern)
		self.assertEqual(shown["items"][0]["qty"], 4)

		self.assertEqual(
			self._revert(concern, [{"item_code": item, "qty": 10, "uom": "Nos"}])["status"], "error"
		)
		self.assertEqual(self.qty(item, self.transit), 14, "stock of the other shipment was taken")
		ok = self._revert(concern, [{"item_code": item, "qty": 4, "uom": "Nos"}])
		self.assertEqual(ok["status"], "success", ok)
		self.assertEqual(self.qty(item, self.store), 84)

	def test_revert_of_two_batches_returns_both(self):
		item = self.make_item(has_batch_no=1)
		a, b = f"A-{item}", f"B-{item}"
		self.add_stock(item, self.store, 6, batch_no=a)
		self.add_stock(item, self.store, 4, batch_no=b)
		se = self._sent_with_concern(
			item,
			[{"item_code": item, "qty": 10, "uom": "Nos"}],
			batch_serial_data=frappe.as_json({item: [{"batch_no": a, "qty": 6}, {"batch_no": b, "qty": 4}]}),
		)
		concern = self._concern(se)
		shown = self.as_user(self.receiver, concerns.get_source_entry_items, concern_name=concern)
		res = self._revert(
			concern,
			[{k: r.get(k) for k in ("item_code", "qty", "uom", "ste_detail")} for r in shown["items"]],
		)
		self.assertEqual(res["status"], "success", res)
		from erpnext.stock.doctype.batch.batch import get_batch_qty

		self.assertEqual(flt(get_batch_qty(a, self.store, item)), 6)
		self.assertEqual(flt(get_batch_qty(b, self.store, item)), 4)
		self.assertEqual(self.qty(item, self.transit), 0)

	def test_concern_belongs_to_the_company_of_the_transfer(self):
		item = self.make_item()
		self.add_stock(item, self.store, 10)
		se = self._sent_with_concern(item, [{"item_code": item, "qty": 1, "uom": "Nos"}])
		concern = self._concern(se)
		self.assertEqual(frappe.db.get_value("POW Stock Concern", concern, "company"), self.company)


class TestStockCount(WMSTestCase):
	def _count(self, item, system, counted, user=None, fn=None, **kwargs):
		return self.as_user(
			user or self.floor,
			fn or pow.create_and_submit_pow_stock_count,
			warehouse=self.store,
			company=kwargs.pop("company", self.company),
			session_name="",
			items_data=frappe.as_json(
				[
					{
						"item_code": item,
						"item_name": item,
						"current_qty": system,
						"physical_qty": counted,
						"stock_uom": "Nos",
					}
				]
			),
			pow_profile=kwargs.pop("pow_profile", self.send_profile),
		)

	def test_reconciliation_keeps_the_value_per_unit(self):
		item = self.make_item()
		self.add_stock(item, self.store, 10, rate=100)
		frappe.db.set_value("Item", item, "last_purchase_rate", 0)
		res = self._count(item, 10, 9)
		self.assertEqual(res["status"], "success", res)
		doc = frappe.get_doc("POW Stock Count", res["stock_count"])
		doc.convert_to_stock_reconciliation()
		bin_ = frappe.db.get_value(
			"Bin", {"item_code": item, "warehouse": self.store}, ["actual_qty", "stock_value"], as_dict=True
		)
		self.assertEqual(bin_.actual_qty, 9)
		self.assertEqual(flt(bin_.stock_value, 2), 900)

	def test_submit_does_not_delete_a_colleagues_draft(self):
		item = self.make_item()
		self.add_stock(item, self.store, 10)
		mate = self.make_user("mate")
		profile = self.make_profile("Mate", mate, [self.store], [self.shop])
		draft = self._count(item, 10, 8, user=mate, fn=pow.save_pow_stock_count_draft, pow_profile=profile)
		self.assertEqual(draft["status"], "success", draft)
		res = self._count(item, 10, 9)
		self.assertEqual(res["status"], "success", res)
		self.assertTrue(
			frappe.db.exists("POW Stock Count", draft["stock_count"]), "a colleague's draft was deleted"
		)

	def test_reconciliation_ignores_an_old_purchase_rate(self):
		item = self.make_item()
		self.add_stock(item, self.store, 10, rate=100)
		frappe.db.set_value("Item", item, "last_purchase_rate", 40)
		res = self._count(item, 10, 12)
		frappe.get_doc("POW Stock Count", res["stock_count"]).convert_to_stock_reconciliation()
		value = frappe.db.get_value("Bin", {"item_code": item, "warehouse": self.store}, "stock_value")
		self.assertEqual(flt(value, 2), 1200)

	def test_saved_draft_is_found_again_and_replaced(self):
		item = self.make_item()
		self.add_stock(item, self.store, 10)
		first = self._count(item, 10, 8, fn=pow.save_pow_stock_count_draft)
		found = self.as_user(
			self.floor,
			pow.check_existing_draft_stock_count,
			warehouse=self.store,
			session_name="",
			pow_profile=self.send_profile,
		)
		self.assertTrue(found["has_draft"], "the saved draft is never offered again")
		self.assertEqual(found["draft_info"]["name"], first["stock_count"])
		again = self._count(item, 10, 7, fn=pow.save_pow_stock_count_draft)
		self.assertEqual(again["stock_count"], first["stock_count"])
		done = self._count(item, 10, 7)
		self.assertEqual(done["status"], "success", done)
		self.assertFalse(frappe.db.exists("POW Stock Count", first["stock_count"]))

	def test_count_company_comes_from_the_profile(self):
		item = self.make_item()
		self.add_stock(item, self.store, 10)
		wrong = frappe.db.get_value("Company", {"name": ["!=", self.company]})
		res = self._count(item, 10, 9, company=wrong)
		self.assertEqual(
			frappe.db.get_value("POW Stock Count", res.get("stock_count"), "company"), self.company
		)
