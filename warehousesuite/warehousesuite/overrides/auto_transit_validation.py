"""
Auto Transit Validation for Stock Entries

This module automatically sets 'Add to Transit' for Material Transfer
Stock Entries based on WMSuite Settings configuration.
"""


def auto_set_transit_for_material_transfer(doc, method):
	"""
	Automatically set 'Add to Transit' to 1 for Material Transfer type Stock Entries
	based on WMSuite Settings configuration.

	Args:
	    doc: The Stock Entry document
	    method: The document method being called
	"""
	from warehousesuite.utils.pow_transit import is_transit_compulsory

	if not is_transit_compulsory():
		return

	# Skip revert transfers from stock concerns
	if getattr(doc, "pow_stock_concern", None):
		return

	# Skip receive entries — they have outgoing_stock_entry set
	if getattr(doc, "outgoing_stock_entry", None):
		return

	# Only apply to Material Transfer entries
	if doc.stock_entry_type == "Material Transfer":
		# Set add_to_transit to 1 for the main document
		if hasattr(doc, "add_to_transit"):
			doc.add_to_transit = 1

		# Also set it for each item in the stock entry
		for item in doc.get("items", []):
			if hasattr(item, "add_to_transit"):
				item.add_to_transit = 1
			# Also handle the case where the field might be named differently
			elif hasattr(item, "add_to_transit_warehouse"):
				item.add_to_transit_warehouse = 1
