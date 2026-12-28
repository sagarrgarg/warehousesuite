"""Build a draft document for a floor user who has no office rights."""

from contextlib import contextmanager

import frappe


@contextmanager
def system_context():
	"""Run a block with full rights, then go back to the logged-in user.

	Only for code that has already checked the POW Profile and every input. ERPNext's own
	helpers (party details, taxes, prices) ask for sales or purchase rights that warehouse
	people do not have. ``frappe.set_user`` is not used: it replaces the session itself.
	"""
	local = frappe.local
	user = local.session.user

	def switch(to):
		local.session.user = to
		local.role_permissions = {}
		local.user_perms = None

	switch("Administrator")
	try:
		yield user
	finally:
		switch(user)


def set_author(doc, user):
	"""The person at the screen made this document, not the system."""
	doc.db_set({"owner": user, "modified_by": user}, update_modified=False)
