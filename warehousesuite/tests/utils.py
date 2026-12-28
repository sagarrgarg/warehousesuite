"""Shared fixtures for WarehouseSuite server tests.

Everything is made up and rolled back. The POW endpoints commit and roll back by
themselves, so those calls are redirected to savepoints while a test runs.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt, today

COMPANY_CANDIDATES = ("_Test Indian Registered Company", "_Test Company")


def pick_company():
	for name in COMPANY_CANDIDATES:
		if frappe.db.exists("Company", name):
			return name
	return None


class WMSTestCase(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.company = pick_company()
		if not cls.company:
			raise cls.skipTest(cls, "ERPNext test companies are not available")

		cls._real_rollback = frappe.db.rollback
		cls._patches = [
			patch.object(frappe.db, "commit", lambda *a, **k: None),
			patch.object(frappe.db, "begin", lambda *a, **k: None),
			patch.object(frappe.db, "rollback", cls._savepoint_rollback),
		]
		for p in cls._patches:
			p.start()
		cls.addClassCleanup(cls._stop_patches)

		frappe.db.savepoint("wms_step")
		cls.tag = frappe.generate_hash(length=6).upper()
		cls.abbr = frappe.db.get_value("Company", cls.company, "abbr")
		cls.root = frappe.db.get_value(
			"Warehouse", {"company": cls.company, "is_group": 1, "parent_warehouse": ["in", ["", None]]}
		)
		cls.set_wms(disallow_value_difference=0, auto_set_transit=1, sop_enforcement_mode="Off")

		cls.store = cls.make_warehouse("Store")
		cls.shop = cls.make_warehouse("Shop")
		cls.other = cls.make_warehouse("Other")
		cls.transit = cls.make_warehouse("Transit", warehouse_type="Transit")

		cls.floor = cls.make_user("floor")
		cls.receiver = cls.make_user("receiver")
		cls.outsider = cls.make_user("outsider")
		cls.portal = cls.make_user("portal", roles=())

		cls.send_profile = cls.make_profile("Send", cls.floor, [cls.store], [cls.shop])
		cls.shop_profile = cls.make_profile("Shop", cls.receiver, [cls.shop], [cls.store])

	@classmethod
	def _stop_patches(cls):
		frappe.set_user("Administrator")
		for p in cls._patches:
			p.stop()
		cls._real_rollback()
		frappe.clear_document_cache("WMSuite Settings", "WMSuite Settings")

	@classmethod
	def _savepoint_rollback(cls, *args, save_point=None, **kwargs):
		cls._real_rollback(save_point=save_point or "wms_step")

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.savepoint("wms_test")
		frappe.db.savepoint("wms_step")

	def tearDown(self):
		frappe.set_user("Administrator")
		self._real_rollback(save_point="wms_test")
		# A savepoint rollback leaves the settings of this test in the caches.
		frappe.db.value_cache.clear()
		for settings in ("GST Settings", "BNS Settings", "Buying Settings", "Selling Settings"):
			frappe.clear_document_cache(settings, settings)
		frappe.clear_document_cache("WMSuite Settings", "WMSuite Settings")
		frappe.local.message_log = []

	# ── fixtures ──────────────────────────────────────────────────────────

	@staticmethod
	def set_wms(**values):
		for field, value in values.items():
			frappe.db.set_single_value("WMSuite Settings", field, value)
		frappe.clear_document_cache("WMSuite Settings", "WMSuite Settings")

	@classmethod
	def make_warehouse(cls, name, parent=None, is_group=0, warehouse_type=None):
		doc = frappe.get_doc(
			{
				"doctype": "Warehouse",
				"warehouse_name": f"WMS {name} {cls.tag}",
				"company": cls.company,
				"parent_warehouse": parent or cls.root,
				"is_group": is_group,
			}
		)
		if warehouse_type:
			if not frappe.db.exists("Warehouse Type", warehouse_type):
				frappe.get_doc({"doctype": "Warehouse Type", "name": warehouse_type}).insert()
			doc.warehouse_type = warehouse_type
		return doc.insert(ignore_permissions=True).name

	@classmethod
	def make_user(cls, name, roles=("Stock User",)):
		email = f"wms-{name}-{cls.tag.lower()}@example.com"
		doc = frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": f"WMS {name}",
				"send_welcome_email": 0,
				"roles": [{"role": r} for r in roles],
			}
		)
		doc.flags.no_welcome_mail = True
		return doc.insert(ignore_permissions=True).name

	@classmethod
	def make_profile(cls, name, user, source, target, **flags):
		values = {
			"doctype": "POW Profile",
			"name1": f"WMS {name} {cls.tag}",
			"company": cls.company,
			"in_transit_warehouse": cls.transit,
			"source_warehouse": [{"warehouse": w} for w in source],
			"target_warehouse": [{"warehouse": w} for w in target],
			"applicable_users": [{"user": u} for u in ([user] if isinstance(user, str) else user)],
			"material_transfer": 1,
			"manufacturing": 1,
			"stock_count": 1,
			"stock_concern": 1,
			**flags,
		}
		return frappe.get_doc(values).insert(ignore_permissions=True).name

	def make_item(self, name="Item", box=0, **kwargs):
		code = f"WMS-{name}-{frappe.generate_hash(length=6)}".upper()
		doc = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": kwargs.pop("item_name", code),
				"item_group": "All Item Groups",
				"stock_uom": "Nos",
				"is_stock_item": kwargs.pop("is_stock_item", 1),
				"gst_hsn_code": kwargs.pop("gst_hsn_code", "61149090"),
				**kwargs,
			}
		)
		if box:
			doc.append("uoms", {"uom": "Box", "conversion_factor": box})
		return doc.insert(ignore_permissions=True).name

	def add_stock(self, item, warehouse, qty, rate=100, batch_no=None):
		row = {
			"item_code": item,
			"qty": qty,
			"t_warehouse": warehouse,
			"basic_rate": rate,
			"conversion_factor": 1,
			"uom": "Nos",
		}
		if batch_no:
			if not frappe.db.exists("Batch", batch_no):
				frappe.get_doc({"doctype": "Batch", "batch_id": batch_no, "item": item}).insert()
			row.update(batch_no=batch_no, use_serial_batch_fields=1)
		se = frappe.get_doc(
			{
				"doctype": "Stock Entry",
				"stock_entry_type": "Material Receipt",
				"company": self.company,
				"posting_date": today(),
				"items": [row],
			}
		)
		se.insert(ignore_permissions=True)
		se.submit()
		return se

	# ── helpers ───────────────────────────────────────────────────────────

	def qty(self, item, warehouse):
		return flt(frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty"))

	def as_user(self, user, fn, *args, **kwargs):
		"""Call an endpoint the way the app does: as that user, with its own rollback point."""
		frappe.db.savepoint("wms_step")
		frappe.set_user(user)
		try:
			return fn(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def send(self, items, **kwargs):
		from warehousesuite.warehousesuite.page.pow_dashboard import pow_dashboard as pow

		args = {
			"source_warehouse": self.store,
			"target_warehouse": self.shop,
			"in_transit_warehouse": self.transit,
			"items": frappe.as_json(items),
			"company": self.company,
			"pow_profile": self.send_profile,
			**kwargs,
		}
		return self.as_user(self.floor, pow.create_transfer_stock_entry, **args)

	def incoming(self, stock_entry=None):
		from warehousesuite.warehousesuite.page.pow_dashboard import pow_dashboard as pow

		groups = self.as_user(self.receiver, pow.get_transfer_receive_data, pow_profile=self.shop_profile)
		if stock_entry:
			return next((g for g in groups if g["stock_entry"] == stock_entry), None)
		return groups

	def receive(self, stock_entry, items, **kwargs):
		from warehousesuite.warehousesuite.page.pow_dashboard import pow_dashboard as pow

		return self.as_user(
			self.receiver,
			pow.receive_transfer_stock_entry,
			stock_entry_name=stock_entry,
			items_data=frappe.as_json(items),
			company=self.company,
			pow_profile=self.shop_profile,
			**kwargs,
		)
