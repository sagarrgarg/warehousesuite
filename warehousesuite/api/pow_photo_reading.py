"""Reads a photo for the Dispatch and GRN screens. The answer only fills boxes there."""

import base64
import binascii

import frappe
from frappe import _

from warehousesuite.services import pow_photo_reading as service
from warehousesuite.utils.pow_warehouse_scope import validate_pow_profile_access


@frappe.whitelist(methods=["POST"])
def read_photo(pow_profile, kind, image=None, file_url=None, supplier=None):
	"""``image`` (base64) is read and forgotten; ``file_url`` is a photo this user has just added."""
	if kind not in service.KINDS:
		frappe.throw(_("This kind of photo can not be read."))
	profile, allowed = validate_pow_profile_access(
		pow_profile, scope="source", operation=service.KINDS[kind][0]
	)
	if not service.is_on():
		frappe.throw(_("Photo reading is switched off."), frappe.PermissionError)
	found = service.read(kind, _own_file(file_url) if file_url else _decode(image))
	if found.get("lines") and supplier:
		from warehousesuite.services.pow_grn_service import match_lines

		for line, match in zip(
			found["lines"], match_lines(profile, allowed, supplier, found["lines"]), strict=True
		):
			line["match"] = match
	return found


def _decode(image):
	try:
		return base64.b64decode(str(image or ""), validate=True)
	except (binascii.Error, ValueError):
		frappe.throw(_("Only a photo (JPG or PNG) can be read."))


def _own_file(url):
	name = frappe.db.get_value("File", {"file_url": url, "owner": frappe.session.user, "is_private": 1})
	if not name:
		frappe.throw(_("The photo was not found. Please add it again."))
	content = frappe.get_doc("File", name).get_content()
	return content if isinstance(content, bytes) else content.encode()
