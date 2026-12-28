import frappe

from warehousesuite.services import pow_quick_login


def get_context(context):
	"""Website page context for `/pow`: the React shell for a logged-in user.

	Guests are redirected to login with return URL `/pow`. Only on a tablet where people have
	set a PIN they get the same page with those names, and none of the boot data.
	"""
	context.no_cache = 1
	context.title = "POW"

	quick = pow_quick_login.for_page()
	if frappe.session.user == "Guest":
		if not quick or not quick["people"]:
			frappe.local.flags.redirect_location = frappe.utils.get_url("/login?redirect-to=/pow")
			raise frappe.Redirect
		context.boot = {"pow_quick": quick}
		return context

	# Desk-compatible boot (sitename, sysdefaults including company, etc.) for FrappeProvider / hooks.
	context.boot = frappe.boot.get_bootinfo()
	context.boot["pow_quick"] = quick
	return context


@frappe.whitelist()
def get_context_for_dev():
	"""Boot payload for the Vite dev shell (`frontend/`). Requires desk-style session + developer_mode."""
	if not frappe.conf.developer_mode:
		frappe.throw(frappe._("Not permitted"), frappe.PermissionError)
	return frappe.boot.get_bootinfo()
