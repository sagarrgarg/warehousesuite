"""Regression tests: production, material requests, the transit switch and who may call what."""

import frappe
from frappe.utils import flt, today

from warehousesuite.api import pow_batch_serial, pow_material_request, pow_work_order, so_dispatch_tracker
from warehousesuite.tests.utils import WMSTestCase
from warehousesuite.warehousesuite.page.pow_dashboard import pow_dashboard as pow


class TestProduction(WMSTestCase):
	def _bom(self, fg, raw, qty=1):
		bom = frappe.get_doc(
			{
				"doctype": "BOM",
				"item": fg,
				"company": self.company,
				"quantity": 1,
				"is_active": 1,
				"is_default": 1,
				"items": [{"item_code": raw, "qty": qty, "rate": 10, "uom": "Nos"}],
			}
		)
		bom.insert(ignore_permissions=True)
		bom.submit()
		return bom.name

	def _make(self, fg, bom, qty, **kwargs):
		user = self.make_user("maker", roles=("Stock User", "Manufacturing User"))
		profile = self.make_profile("Maker", user, [self.store, self.shop], [self.shop])
		return self.as_user(
			user,
			pow_work_order.direct_manufacture_entry,
			item_code=fg,
			bom_no=bom,
			qty=qty,
			company=self.company,
			fg_warehouse=self.shop,
			source_warehouse=self.store,
			pow_profile=profile,
			**kwargs,
		)

	def test_direct_manufacture_makes_the_quantity_once(self):
		self.set_wms(disallow_value_difference=1)
		raw, fg = self.make_item("Raw"), self.make_item("FG")
		self.set_wms(disallow_value_difference=0)
		self.add_stock(raw, self.store, 100, rate=10)
		res = self._make(fg, self._bom(fg, raw, 2), 5)
		self.assertEqual(res["status"], "success", res)
		self.assertEqual(self.qty(fg, self.shop), 5)
		self.assertEqual(self.qty(raw, self.store), 90)

	def test_direct_manufacture_uses_every_chosen_batch(self):
		raw, fg = self.make_item("Raw", has_batch_no=1), self.make_item("FG")
		a, b = f"A-{raw}", f"B-{raw}"
		self.add_stock(raw, self.store, 20, batch_no=a)
		self.add_stock(raw, self.store, 20, batch_no=b)
		res = self._make(
			fg,
			self._bom(fg, raw),
			10,
			batch_serial_data=frappe.as_json({raw: [{"batch_no": a, "qty": 6}, {"batch_no": b, "qty": 4}]}),
		)
		self.assertEqual(res["status"], "success", res)
		from erpnext.stock.doctype.batch.batch import get_batch_qty

		self.assertEqual(flt(get_batch_qty(a, self.store, raw)), 14, "all 10 were taken from the first batch")
		self.assertEqual(flt(get_batch_qty(b, self.store, raw)), 16)


class TestTransitSwitch(WMSTestCase):
	def _request(self, item, qty):
		mr = frappe.get_doc(
			{
				"doctype": "Material Request",
				"material_request_type": "Material Transfer",
				"company": self.company,
				"transaction_date": today(),
				"schedule_date": today(),
				"items": [
					{
						"item_code": item,
						"qty": qty,
						"uom": "Nos",
						"warehouse": self.shop,
						"schedule_date": today(),
					}
				],
			}
		)
		mr.insert(ignore_permissions=True)
		mr.submit()
		return mr

	def _fulfil(self, mr, qty, **kwargs):
		return self.as_user(
			self.floor,
			pow_material_request.create_transfer_from_material_request,
			mr_name=mr.name,
			source_warehouse=self.store,
			in_transit_warehouse=self.transit,
			target_warehouse=self.shop,
			items=frappe.as_json(
				[
					{
						"mr_item_name": mr.items[0].name,
						"item_code": mr.items[0].item_code,
						"qty": qty,
						"uom": "Nos",
					}
				]
			),
			company=self.company,
			pow_profile=self.send_profile,
			**kwargs,
		)

	def test_on_sends_through_transit(self):
		item = self.make_item()
		self.add_stock(item, self.store, 20)
		sent = self.send([{"item_code": item, "qty": 5, "uom": "Nos"}], via_transit=0)
		self.assertEqual(sent["status"], "success", sent)
		self.assertEqual((self.qty(item, self.transit), self.qty(item, self.shop)), (5, 0))

	def test_never_saved_setting_means_on(self):
		frappe.db.delete("Singles", {"doctype": "WMSuite Settings", "field": "auto_set_transit"})
		frappe.clear_document_cache("WMSuite Settings", "WMSuite Settings")
		item = self.make_item()
		self.add_stock(item, self.store, 20)
		self.send([{"item_code": item, "qty": 5, "uom": "Nos"}])
		self.assertEqual((self.qty(item, self.transit), self.qty(item, self.shop)), (5, 0))

	def test_off_moves_directly_or_by_choice_through_transit(self):
		self.set_wms(auto_set_transit=0)
		item = self.make_item()
		self.add_stock(item, self.store, 20)
		direct = self.send([{"item_code": item, "qty": 5, "uom": "Nos"}])
		self.assertEqual(self.qty(item, self.shop), 5)
		self.assertIsNone(self.incoming(direct["stock_entry"]))
		chosen = self.send([{"item_code": item, "qty": 3, "uom": "Nos"}], via_transit=1)
		self.assertEqual((self.qty(item, self.transit), self.qty(item, self.shop)), (3, 5))
		self.assertIsNotNone(self.incoming(chosen["stock_entry"]))

	def test_stock_already_in_transit_is_received_after_switching_off(self):
		item = self.make_item()
		self.add_stock(item, self.store, 20)
		sent = self.send([{"item_code": item, "qty": 5, "uom": "Nos"}])
		self.set_wms(auto_set_transit=0)
		row = self.incoming(sent["stock_entry"])["items"][0]
		got = self.receive(
			sent["stock_entry"], [{"item_code": item, "qty": 5, "ste_detail": row["ste_detail"]}]
		)
		self.assertEqual(got["status"], "success", got)
		self.assertEqual((self.qty(item, self.transit), self.qty(item, self.shop)), (0, 5))

	def test_material_request_follows_the_switch(self):
		item = self.make_item()
		self.add_stock(item, self.store, 20)
		mr = self._request(item, 10)
		self.assertEqual(self._fulfil(mr, 4)["status"], "success")
		self.assertEqual((self.qty(item, self.transit), self.qty(item, self.shop)), (4, 0))
		self.set_wms(auto_set_transit=0)
		self.assertEqual(self._fulfil(mr, 6)["status"], "success")
		self.assertEqual((self.qty(item, self.transit), self.qty(item, self.shop)), (4, 6))

	def test_sop_block_allows_direct_only_when_off(self):
		item = self.make_item()
		self.add_stock(item, self.store, 20)
		self.set_wms(auto_set_transit=0, sop_enforcement_mode="Block")
		res = self.send([{"item_code": item, "qty": 5, "uom": "Nos"}])
		self.assertEqual(res["status"], "success", res)

	def test_only_a_system_manager_changes_the_switch(self):
		user = self.make_user("stockie")
		frappe.set_user(user)
		doc = frappe.get_single("WMSuite Settings")
		doc.auto_set_transit = 0
		with self.assertRaises(frappe.PermissionError):
			doc.save()


class TestAccess(WMSTestCase):
	def test_portal_login_cannot_read_stock_or_orders(self):
		item = self.make_item()
		for fn, kwargs in (
			(so_dispatch_tracker.get_so_dispatch_dashboard_data, {}),
			(pow_batch_serial.get_batches, {"item_code": item, "warehouse": self.store}),
			(pow_batch_serial.get_serial_nos, {"item_code": item, "warehouse": self.store}),
			(pow.get_items_for_dropdown, {}),
			(pow.get_item_uoms, {"item_code": item}),
			(pow_work_order.get_item_alternatives, {"item_code": item}),
		):
			with self.assertRaises(frappe.PermissionError, msg=fn.__name__):
				self.as_user(self.portal, fn, **kwargs)

	def test_floor_user_still_reads_them(self):
		item = self.make_item()
		self.as_user(self.floor, so_dispatch_tracker.get_so_dispatch_dashboard_data)
		self.assertEqual(self.as_user(self.floor, pow.get_item_uoms, item_code=item)["stock_uom"], "Nos")

	def test_debug_endpoints_are_gone(self):
		for name in (
			"test_pow_stock_concern_creation",
			"debug_stock_entry_warehouses",
			"fix_stock_entry_warehouses",
		):
			self.assertFalse(hasattr(pow, name), name)
