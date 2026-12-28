"""Protection against the same screen being saved twice, and row locks for stock moves."""

import time

import frappe
from frappe import _

_RUNNING = "running"
_KEEP_RESULT_SECONDS = 24 * 60 * 60
_LOCK_SECONDS = 180
_WAIT_SECONDS = 20


def run_once(request_id, fn):
	"""Run ``fn`` once per ``request_id`` and user; a repeat gets the first answer.

	The app makes one id when a screen is opened and sends it with every attempt, so a
	double tap, or a retry after a lost reply, cannot create a second document. Only a
	successful answer is kept: after an error the same screen may be sent again.

	Older clients send no id and behave as before.
	"""
	if not request_id:
		return fn()

	cache = frappe.cache
	key = cache.make_key(f"pow_request:{frappe.session.user}:{str(request_id)[:64]}")
	deadline = time.monotonic() + _WAIT_SECONDS
	while not cache.set(key, _RUNNING, nx=True, ex=_LOCK_SECONDS):
		held = cache.get(key)
		held = held.decode() if isinstance(held, bytes) else held
		if held and held != _RUNNING:
			return frappe.parse_json(held)
		if time.monotonic() > deadline:
			frappe.throw(_("This is still being saved. Please wait a moment and refresh."))
		time.sleep(0.3)

	try:
		result = fn()
		if isinstance(result, dict) and result.get("status") == "success":
			# The answer may be handed out again, so what it names must be in the database first.
			frappe.db.commit()
			cache.set(key, frappe.as_json(result), ex=_KEEP_RESULT_SECONDS)
		else:
			cache.delete(key)
		return result
	except Exception:
		cache.delete(key)
		raise


def lock_document(doctype, name):
	"""Lock one document row and make the reads that follow see the latest data.

	``begin`` first: under REPEATABLE READ an already open read view would keep showing
	quantities from before the lock was granted.
	"""
	frappe.db.begin()
	if not frappe.db.get_value(doctype, name, "name", for_update=True):
		frappe.throw(_("{0} {1} not found").format(_(doctype), name), frappe.DoesNotExistError)
