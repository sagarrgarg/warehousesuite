# Copyright (c) 2026, WarehouseSuite and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class SOPViolationLog(Document):
	"""Read-only audit row written by the Stock Entry SOP guard in Warn only mode."""

	pass
