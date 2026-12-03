# Copyright (c) 2026, WarehouseSuite and contributors
# For license information, please see license.txt

from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from warehousesuite.utils.pow_warehouse_scope import validate_pow_profile_access
from warehousesuite.warehousesuite.overrides.stock_entry_sop_guard import (
	_collect_sop_violations,
	validate_stock_entry_sop,
)


class TestStockEntrySOPGuard(FrappeTestCase):
	def _ctx(self):
		return {
			"transit_warehouses": {"In Transit - TEST"},
			"warehouse_owners": {
				"Raw - TEST": ["Raw Profile"],
				"Prod - TEST": ["Raw Profile"],
				"Pack - TEST": ["Pack Profile"],
			},
			"user_own_warehouses": {
				"raw@example.com": {"Raw - TEST", "Prod - TEST"},
				"pack@example.com": {"Pack - TEST"},
			},
			"users_with_profile": {"raw@example.com", "pack@example.com"},
		}

	def _se(self, owner, purpose, items, outgoing_stock_entry=None, add_to_transit=0, dest=None):
		return SimpleNamespace(
			doctype="Stock Entry",
			name="STE-TEST-001",
			docstatus=0,
			owner=owner,
			purpose=purpose,
			stock_entry_type=purpose,
			outgoing_stock_entry=outgoing_stock_entry,
			add_to_transit=add_to_transit,
			custom_for_which_warehouse_to_transfer=dest,
			items=[
				SimpleNamespace(**{"idx": i + 1, "transfer_qty": 0, "conversion_factor": 1, **row})
				for i, row in enumerate(items)
			],
		)

	def test_r1_blocks_unlinked_transit_pull_and_non_transfer_consumption(self):
		ctx = self._ctx()
		se_pull = self._se(
			"raw@example.com",
			"Material Transfer",
			[{"item_code": "A", "qty": 1, "s_warehouse": "In Transit - TEST", "t_warehouse": "Raw - TEST"}],
		)
		v = _collect_sop_violations(se_pull, "raw@example.com", ctx)
		self.assertTrue(any("linked Transfer Receive" in m for m in v))

		se_issue = self._se(
			"raw@example.com",
			"Material Issue",
			[{"item_code": "A", "qty": 1, "s_warehouse": "In Transit - TEST", "t_warehouse": ""}],
		)
		v2 = _collect_sop_violations(se_issue, "raw@example.com", ctx)
		self.assertTrue(any("Material Issue" in m for m in v2))

	def test_r2_blocks_transit_in_without_destination_or_non_transfer(self):
		ctx = self._ctx()
		se_receipt = self._se(
			"raw@example.com",
			"Material Receipt",
			[{"item_code": "A", "qty": 1, "s_warehouse": "", "t_warehouse": "In Transit - TEST"}],
		)
		v = _collect_sop_violations(se_receipt, "raw@example.com", ctx)
		self.assertTrue(any("outgoing Material Transfer" in m for m in v))

		se_no_dest = self._se(
			"raw@example.com",
			"Material Transfer",
			[{"item_code": "A", "qty": 1, "s_warehouse": "Raw - TEST", "t_warehouse": "In Transit - TEST"}],
			add_to_transit=1,
			dest=None,
		)
		v2 = _collect_sop_violations(se_no_dest, "raw@example.com", ctx)
		self.assertTrue(any("mandatory" in m for m in v2))

	def test_r3_blocks_other_profile_and_no_profile_users(self):
		ctx = self._ctx()
		se_other = self._se(
			"pack@example.com",
			"Manufacture",
			[{"item_code": "A", "qty": 1, "s_warehouse": "Raw - TEST", "t_warehouse": ""}],
		)
		v = _collect_sop_violations(se_other, "pack@example.com", ctx)
		self.assertTrue(any("Raw Profile" in m for m in v))

		se_stranger = self._se(
			"stranger@example.com",
			"Material Issue",
			[{"item_code": "A", "qty": 1, "s_warehouse": "Pack - TEST", "t_warehouse": ""}],
		)
		v2 = _collect_sop_violations(se_stranger, "stranger@example.com", ctx)
		self.assertTrue(any("Pack Profile" in m for m in v2))

		# Unowned warehouse is unaffected
		se_unowned = self._se(
			"stranger@example.com",
			"Material Issue",
			[{"item_code": "A", "qty": 1, "s_warehouse": "Unowned - TEST", "t_warehouse": ""}],
		)
		self.assertEqual(_collect_sop_violations(se_unowned, "stranger@example.com", ctx), [])

	def test_r4_forces_in_transit_even_between_same_user_warehouses(self):
		ctx = self._ctx()
		se_direct = self._se(
			"raw@example.com",
			"Material Transfer",
			[{"item_code": "A", "qty": 1, "s_warehouse": "Raw - TEST", "t_warehouse": "Prod - TEST"}],
		)
		v = _collect_sop_violations(se_direct, "raw@example.com", ctx)
		self.assertTrue(any("skips In-Transit" in m for m in v))

	def test_spoofed_outgoing_se_on_non_transit_is_blocked(self):
		ctx = self._ctx()
		se_spoof = self._se(
			"raw@example.com",
			"Material Transfer",
			[{"item_code": "A", "qty": 1, "s_warehouse": "Raw - TEST", "t_warehouse": "Prod - TEST"}],
			outgoing_stock_entry="STE-FAKE-001",
		)
		v = _collect_sop_violations(se_spoof, "raw@example.com", ctx)
		self.assertTrue(any("In-Transit warehouse" in m for m in v))

	def test_maker_roles_checked_not_session_approver(self):
		ctx = self._ctx()
		se = self._se(
			"raw@example.com",
			"Repack",
			[{"item_code": "A", "qty": 1, "s_warehouse": "Pack - TEST", "t_warehouse": ""}],
		)
		with (
			patch(
				"warehousesuite.warehousesuite.overrides.stock_entry_sop_guard._get_sop_settings",
				return_value=("Block", {"Accounts Manager"}),
			),
			patch(
				"warehousesuite.warehousesuite.overrides.stock_entry_sop_guard.get_pow_ownership_context",
				return_value=ctx,
			),
			patch(
				"frappe.get_roles",
				side_effect=lambda u=None: ["Stock User"] if u == "raw@example.com" else ["Accounts Manager"],
			),
		):
			frappe.set_user("approver@example.com")
			with self.assertRaises(frappe.ValidationError):
				validate_stock_entry_sop(se, "before_submit")

	def test_override_role_exempts_maker_without_profile(self):
		ctx = self._ctx()
		se = self._se(
			"mgr@example.com",
			"Material Issue",
			[{"item_code": "A", "qty": 1, "s_warehouse": "Pack - TEST", "t_warehouse": ""}],
		)
		with (
			patch(
				"warehousesuite.warehousesuite.overrides.stock_entry_sop_guard._get_sop_settings",
				return_value=("Block", {"Stock Manager"}),
			),
			patch(
				"warehousesuite.warehousesuite.overrides.stock_entry_sop_guard.get_pow_ownership_context",
				return_value=ctx,
			),
			patch("frappe.get_roles", return_value=["Stock Manager", "Stock User"]),
		):
			validate_stock_entry_sop(se, "validate")

	def test_validate_pow_profile_access_requires_profile(self):
		with self.assertRaises(frappe.PermissionError):
			validate_pow_profile_access(None, scope="source")

	def test_r1_allows_receive_for_unowned_destination_when_matching_dest(self):
		ctx = self._ctx()
		out_se = frappe._dict(
			name="STE-OUT-1",
			docstatus=1,
			add_to_transit=1,
			custom_for_which_warehouse_to_transfer="Unowned - TEST",
		)
		out_row = frappe._dict(
			name="DET-1",
			item_code="A",
			t_warehouse="In Transit - TEST",
			transfer_qty=5.0,
			transferred_qty=0.0,
		)
		se_rcv = self._se(
			"pack@example.com",
			"Material Transfer",
			[
				{
					"item_code": "A",
					"qty": 5,
					"transfer_qty": 5,
					"s_warehouse": "In Transit - TEST",
					"t_warehouse": "Unowned - TEST",
					"ste_detail": "DET-1",
					"against_stock_entry": "STE-OUT-1",
				}
			],
			outgoing_stock_entry="STE-OUT-1",
		)
		with (
			patch("frappe.db.get_value", return_value=out_se),
			patch("frappe.get_all", return_value=[out_row]),
		):
			self.assertEqual(_collect_sop_violations(se_rcv, "pack@example.com", ctx), [])
