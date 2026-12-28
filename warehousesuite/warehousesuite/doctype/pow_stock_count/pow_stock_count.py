import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, format_datetime, get_datetime, getdate, now_datetime

# Align with POW UI (physical vs system qty), same order of magnitude as ERPNext float noise
QTY_DIFF_TOLERANCE = 0.001


def item_row_has_difference(counted_qty, current_stock):
	"""Return True when counted quantity differs from system/current stock beyond tolerance.

	Non-numeric or missing counted_qty is treated as no variance (row should not be stored).
	"""
	if counted_qty is None:
		return False
	return abs(flt(counted_qty) - flt(current_stock or 0)) > QTY_DIFF_TOLERANCE


def _get_opening_rate(item, warehouse, count_dt):
	"""Rate for a counted line, only where nothing was in stock.

	A count corrects the quantity and leaves the value per unit alone: Stock Reconciliation
	keeps the current rate when none is given. Without stock there is none, so the last
	purchase rate is offered.
	"""
	from erpnext.stock.utils import get_stock_balance

	_qty, rate = get_stock_balance(
		item.item_code,
		warehouse,
		getdate(count_dt),
		count_dt.strftime("%H:%M:%S.%f"),
		with_valuation_rate=True,
	)
	if flt(rate) > 0:
		return {}
	rate = flt(frappe.db.get_value("Item", item.item_code, "last_purchase_rate"))
	return {"valuation_rate": rate} if rate else {}


class POWStockCount(Document):
	def validate(self):
		self.calculate_differences()
		self.prune_items_without_difference()
		self.check_draft_limitation()

	def check_draft_limitation(self):
		"""Ensure only one draft stock count per warehouse per session"""
		if self.status == "Draft" and not self.flags.ignore_draft_validation:
			# Check for existing draft stock counts for the same warehouse and session
			existing_drafts = frappe.get_all(
				"POW Stock Count",
				filters={
					"warehouse": self.warehouse,
					"pow_session_id": self.pow_session_id,
					"status": "Draft",
					"docstatus": 0,  # Only look for unsaved/draft documents
					"name": ["!=", self.name],  # Exclude current document
				},
			)

			if existing_drafts:
				frappe.throw(
					_(
						"A draft stock count already exists for warehouse {0} in this session. Please complete or delete the existing draft first."
					).format(self.warehouse)
				)

	def on_submit(self):
		# Update status, count date, and counted by
		self.status = "Submitted"
		self.count_date = now_datetime()
		self.counted_by = frappe.session.user

		# Use db_set to ensure the changes are committed to database
		self.db_set("status", "Submitted")
		self.db_set("count_date", now_datetime())
		self.db_set("counted_by", frappe.session.user)

		# Commit the transaction to ensure changes are saved
		frappe.db.commit()

	def calculate_differences(self):
		"""Calculate difference between current stock and counted quantity.

		For batched items (batch_no set), use batch-level qty from
		get_available_batches instead of Bin aggregate.
		"""
		for item in self.items:
			if item.item_code and item.counted_qty is not None:
				if item.batch_no:
					# Batch-level qty — not Bin aggregate
					from erpnext.stock.doctype.batch.batch import get_batch_qty

					batch_qty = get_batch_qty(
						batch_no=item.batch_no,
						warehouse=self.warehouse,
						item_code=item.item_code,
					)
					current_stock = flt(batch_qty)
				else:
					current_stock = flt(
						frappe.db.get_value(
							"Bin",
							{"item_code": item.item_code, "warehouse": self.warehouse},
							"actual_qty",
						)
					)

				item.current_stock = current_stock
				item.difference = flt(item.counted_qty) - current_stock

				if not item.item_name:
					item.item_name = frappe.db.get_value("Item", item.item_code, "item_name")
				if not item.uom:
					item.uom = frappe.db.get_value("Item", item.item_code, "stock_uom")

	def prune_items_without_difference(self):
		"""Keep only child rows with a real variance (counted vs current stock)."""
		self.items[:] = [
			row
			for row in self.items
			if row.item_code and item_row_has_difference(row.counted_qty, row.current_stock)
		]

	@frappe.whitelist()
	def convert_to_stock_reconciliation(self):
		"""Convert submitted stock count to stock reconciliation"""
		if not frappe.has_permission("POW Stock Count", "write"):
			frappe.throw(_("You don't have permission to convert stock counts"))

		from warehousesuite.utils.pow_requests import lock_document

		lock_document(self.doctype, self.name)
		self.reload()
		if self.docstatus != 1 or self.status != "Submitted":
			frappe.throw(_("Only submitted stock counts can be converted"))

		try:
			count_dt = get_datetime(self.count_date) if self.count_date else now_datetime()

			# Create Stock Reconciliation — use stock count timestamp (+ allow custom posting time)
			stock_reconciliation = frappe.new_doc("Stock Reconciliation")
			stock_reconciliation.company = self.company
			stock_reconciliation.purpose = "Stock Reconciliation"
			stock_reconciliation.set_posting_time = 1
			stock_reconciliation.posting_date = getdate(count_dt)
			stock_reconciliation.posting_time = count_dt.strftime("%H:%M:%S.%f")

			# Add items with differences
			for item in self.items:
				if item_row_has_difference(item.counted_qty, item.current_stock):
					row_data = {
						"item_code": item.item_code,
						"warehouse": self.warehouse,
						"qty": item.counted_qty,
						**_get_opening_rate(item, self.warehouse, count_dt),
					}
					if item.batch_no:
						row_data["batch_no"] = item.batch_no
						row_data["use_serial_batch_fields"] = 1
					stock_reconciliation.append("items", row_data)

			stock_reconciliation.insert()
			stock_reconciliation.submit()

			# Update POW Stock Count fields directly (document is submitted, can't use .save())
			self.db_set(
				{
					"status": "Converted",
					"stock_reconciliation": stock_reconciliation.name,
					"converted_by": frappe.session.user,
					"converted_on": now_datetime(),
				}
			)

			frappe.msgprint(
				_(
					"Stock Reconciliation {0} created with posting date and time from this stock count ({1})."
				).format(stock_reconciliation.name, format_datetime(count_dt))
			)

		except Exception as e:
			frappe.logger().error(f"Error converting stock count to reconciliation: {e!s}")
			frappe.throw(_("Error converting to stock reconciliation: {0}").format(str(e)))

	@frappe.whitelist()
	def get_items_for_warehouse(self):
		"""Get all items with stock in the selected warehouse"""
		if not self.warehouse:
			return []

		# Get items with stock in the warehouse
		items = frappe.db.sql(
			"""
            SELECT
                b.item_code,
                i.item_name,
                i.stock_uom,
                b.actual_qty
            FROM `tabBin` b
            INNER JOIN `tabItem` i ON b.item_code = i.name
            WHERE b.warehouse = %s AND b.actual_qty > 0
            ORDER BY i.item_name
        """,
			self.warehouse,
			as_dict=True,
		)

		return items


@frappe.whitelist()
def convert_to_stock_reconciliation(stock_count):
	"""Standalone wrapper so the method can be called via frappe.call as well."""
	doc = frappe.get_doc("POW Stock Count", stock_count)
	doc.convert_to_stock_reconciliation()
	return {"status": "success", "stock_reconciliation": doc.stock_reconciliation}
