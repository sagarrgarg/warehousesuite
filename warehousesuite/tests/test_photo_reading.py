"""Photo reading with a stubbed model. No test here calls a real one."""

import base64
import json
import unittest
from unittest.mock import patch

import frappe
from frappe.utils import add_days, today

from warehousesuite.api import pow_grn, pow_photo_reading
from warehousesuite.services import pow_photo_reading as service
from warehousesuite.tests.test_grn import GRNCase

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 50


class TestPhotoReading(GRNCase):
	@classmethod
	def setUpClass(cls):
		if not service.has_flow():
			raise unittest.SkipTest("this Frappe version has no Flow")
		super().setUpClass()
		frappe.db.set_value("POW Profile", cls.profile, "delivery_note", 1)
		cls.model = (
			frappe.get_doc(
				{
					"doctype": "Flow Model",
					"title": f"WMS stub {cls.tag}",
					"enabled": 1,
					"model_id": "openai/stub",
					"api_key": "not-a-key",
				}
			)
			.insert(ignore_permissions=True)
			.name
		)

	def setUp(self):
		super().setUp()
		self.set_wms(photo_reading=1, photo_model=self.model)
		frappe.clear_document_cache("POW Profile", self.profile)
		frappe.cache.delete_value(f"pow_photo_reading:{self.clerk}:{today()}")
		self.calls = []

	def ask(self, kind, *answers, user=None, **kwargs):
		"""Read a photo while the model gives these answers, one per call."""
		answers = list(answers)

		async def stub(system, text, image=None):
			self.calls.append((system, text, image))
			answer = answers.pop(0)
			if isinstance(answer, Exception):
				raise answer
			return answer if isinstance(answer, str) else json.dumps(answer)

		if not kwargs.keys() & {"image", "file_url"}:
			kwargs["image"] = base64.b64encode(PNG).decode()
		with patch.object(service, "_ask", stub):
			return self.as_user(
				user or self.clerk,
				pow_photo_reading.read_photo,
				pow_profile=self.profile,
				kind=kind,
				**kwargs,
			)

	def test_clear_values(self):
		self.assertEqual(
			self.ask("number_plate", {"vehicle_no": "mh 12-ab 1234"}), {"vehicle_no": "MH12AB1234"}
		)
		self.assertEqual(
			self.ask("number_plate", '```json\n{"vehicle_no": "22BH1234AA"}\n```')["vehicle_no"], "22BH1234AA"
		)
		self.assertEqual(
			self.ask("driving_licence", {"driver_name": "Demo  Driver"}), {"driver_name": "Demo Driver"}
		)
		self.assertEqual(
			self.ask("eway_bill", {"no": "1234 5678 9012", "date": today(), "vehicle_no": None}),
			{"no": "123456789012", "date": today()},
		)

	def test_unclear_means_empty(self):
		for kind, answer in (
			("number_plate", {"vehicle_no": "MH12AB12?4"}),
			("number_plate", {"vehicle_no": None}),
			("number_plate", "I can not read this."),
			("number_plate", "[1, 2]"),
			("driving_licence", {"driver_name": ["x"], "licence_no": "MH1420110012345"}),
			("eway_bill", {"no": "12345", "date": add_days(today(), 1)}),
			("eway_bill", {"no": None, "date": "12/01/2026"}),
			(
				"supplier_bill",
				{"no": "", "date": "2019-01-01", "total": "about 500", "lines": [{"qty": 3}, "x"]},
			),
		):
			self.assertEqual(self.ask(kind, answer), {}, answer)

	def test_an_aadhaar_number_never_comes_back(self):
		number = "1234 5678 9012"
		for kind, answer in (
			("driving_licence", {"driver_name": number, "aadhaar": number}),
			("lorry_receipt", {"lr_no": number, "vehicle_no": number}),
			("supplier_bill", {"no": number}),
		):
			self.assertEqual(self.ask(kind, answer), {})

	def test_dispatch_photos_are_not_kept(self):
		before = frappe.db.count("File")
		self.ask("driving_licence", {"driver_name": "Demo Driver"})
		self.assertEqual(frappe.db.count("File"), before)

	def test_bill_lines_are_matched_and_ai_only_suggests(self):
		names = ["Gulal Red 100g", "Plastic Water Gun", "Steel Rack"]
		red, gun, rack = (self.make_item(f"P{i}", item_name=n) for i, n in enumerate(names))
		self.order([(red, 10, 20), (gun, 5, 90), (rack, 2, 700)])
		bill = {
			"no": "PB-7",
			"date": today(),
			"total": "₹ 1,180.00",
			"lines": [
				{"name": "GULAL RED 100 GM", "qty": 10, "uom": "Nos", "rate": 20},
				{"name": "Pichkari badi", "qty": "5", "rate": None},
				{"name": "Zzz", "qty": 1},
			],
		}
		suggestion = {"matches": {"0": [gun, "NOT-OURS", rack, red, gun], "1": "x", "9": [red]}}
		found = self.ask("supplier_bill", bill, suggestion, supplier=self.supplier, file_url=self.photo())
		self.assertEqual((found["no"], found["total"]), ("PB-7", 1180))
		one, two, three = (line["match"] for line in found["lines"])
		self.assertEqual(
			(one["status"], one["by"], one["candidates"][0]["item_code"]), ("choose", "Order line", red)
		)
		self.assertEqual((two["status"], two["by"]), ("choose", "AI suggestion"))
		self.assertEqual([c["item_code"] for c in two["candidates"]], [gun, rack, red])
		self.assertEqual(three["status"], "none")
		self.assertNotIn(
			"90", self.calls[1][1].replace(gun, "").replace(rack, "").replace(red, ""), "no rates are sent"
		)
		self.assertFalse(frappe.db.exists("POW GRN", {"supplier": self.supplier}), "nothing is saved")

	def test_no_answer(self):
		with self.assertRaises(frappe.ValidationError) as failed:
			self.ask("number_plate", RuntimeError("key sk-123 refused"))
		self.assertNotIn("sk-123", str(failed.exception))
		item = self.make_item("Q", item_name="Blue Balloon")
		self.order([(item, 5, 10)])
		bill = {"lines": [{"name": "Zzz", "qty": 1}]}
		found = self.ask("supplier_bill", bill, RuntimeError(), supplier=self.supplier)
		self.assertEqual(found["lines"][0]["match"]["status"], "none", "typing goes on without the model")

	def test_only_photos_and_only_own_files(self):
		for kwargs in (
			{"image": "not base64!"},
			{"image": base64.b64encode(b"%PDF-1.4").decode()},
			{"image": base64.b64encode(PNG + b"0" * service.MAX_BYTES).decode()},
			{"file_url": self.photo(user=self.floor)},
			{"file_url": "/private/files/../../site_config.json"},
		):
			with self.assertRaises(frappe.ValidationError):
				self.ask("supplier_bill", {}, **kwargs)
		self.assertEqual(self.calls, [])

	def test_access_and_switch(self):
		for user in (self.outsider, self.portal):
			with self.assertRaises(frappe.PermissionError):
				self.ask("number_plate", {}, user=user)
		frappe.db.set_value("POW Profile", self.profile, "delivery_note", 0)
		frappe.clear_document_cache("POW Profile", self.profile)
		with self.assertRaises(frappe.PermissionError):
			self.ask("number_plate", {})
		self.set_wms(photo_reading=0)
		with self.assertRaises(frappe.PermissionError):
			self.ask("supplier_bill", {})
		data = self.as_user(
			self.clerk, pow_grn.get_grn_supplier, pow_profile=self.profile, supplier=self.supplier
		)
		self.assertFalse(data["photo_reading"])
		self.assertEqual(self.calls, [])

	def test_daily_limit(self):
		with patch.object(service, "DAILY_LIMIT", 1):
			self.ask("number_plate", {"vehicle_no": None})
			with self.assertRaises(frappe.ValidationError):
				self.ask("number_plate", {"vehicle_no": None})
		self.assertEqual(len(self.calls), 1)

	def test_settings(self):
		doc = frappe.get_doc("WMSuite Settings")
		doc.photo_model = "no such model"
		with self.assertRaises(frappe.ValidationError):
			doc.save()
		doc = frappe.get_doc("WMSuite Settings")
		with patch.object(service, "has_flow", return_value=False), self.assertRaises(frappe.ValidationError):
			doc.save()
		self.set_wms(photo_reading=0)
		frappe.set_user(self.floor)
		doc = frappe.get_doc("WMSuite Settings")
		doc.photo_reading = 1
		with self.assertRaises(frappe.PermissionError):
			doc.save()

	def test_the_way_through_flow(self):
		"""Flow's own classes, with only the connection to the provider replaced."""
		from flow_harness import model as harness
		from flow_harness.events import AssistantMessage, TextContent

		seen = {}

		class Engine:
			async def run(self, request):
				seen["request"] = request
				yield AssistantMessage(content=[TextContent(text='{"vehicle_no": "MH12AB1234"}')])

		def get_model(name, **kwargs):
			seen.update(name=name, **kwargs)
			return Engine()

		with patch.object(harness, "get_model", get_model):
			found = self.as_user(
				self.clerk,
				pow_photo_reading.read_photo,
				pow_profile=self.profile,
				kind="number_plate",
				image=base64.b64encode(PNG).decode(),
			)
		self.assertEqual(found, {"vehicle_no": "MH12AB1234"})
		self.assertEqual((seen["name"], seen["api_key"]), ("openai/stub", "not-a-key"))
		request = seen["request"]
		self.assertEqual(request.resolve_attachment(request.messages[0].attachments[0].id), PNG)
