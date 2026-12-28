"""PIN login endpoints of the /pow app. The rules are in the service."""

import frappe
from frappe.rate_limiter import rate_limit

from warehousesuite.services import pow_quick_login as service


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=60, seconds=60)
def login(person, pin):
	return service.login(person, pin)


@frappe.whitelist(methods=["POST"])
def set_pin(pin):
	service.set_pin(pin)


@frappe.whitelist(methods=["POST"])
def forget():
	service.forget()
