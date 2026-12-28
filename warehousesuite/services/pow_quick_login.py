"""PIN login on a shared tablet: the ERP login once, then a name and a 4-digit PIN.

- A PIN belongs to one user on one tablet. The tablet is known by a random cookie no script
  can read; only its hash is stored.
- It can be set only shortly after a real password login in the same session.
- It stops after 5 wrong tries, after some days, when the password changes and when the user
  is disabled, leaves the POW Profile or gets a role that is not a floor role. The next
  password login on that tablet makes it work again.
- A PIN login is a normal ERP session, so what the user's roles allow in Desk stays open to
  whoever knows the PIN. That is why the roles are limited here.
"""

import hashlib
import hmac
import re
import secrets
from urllib.parse import unquote

import frappe
from frappe import _
from frappe.utils import add_days, cint, get_datetime, now_datetime
from frappe.utils.password import get_encryption_key, passlibctx

DOCTYPE = "POW Quick Login"
SETTINGS = "WMSuite Settings"
COOKIE = "pow_tablet"
USER_HEADER = "X-POW-User"
COOKIE_SECONDS = 365 * 24 * 60 * 60
MAX_FAILURES = 5
SETUP_SECONDS = 15 * 60
FIELDS = ["name", "user", "pin_hash", "password_mark", "password_on", "failures"]

# Every user has these, or they open nothing by themselves.
_AUTOMATIC_ROLES = {"All", "Guest", "Desk User"}
# Who works on the floor. A user with any other role logs in with the password ...
FLOOR_ROLES = {
	"Stock User",
	"Manufacturing User",
	"Delivery User",
	"Employee",
	"Employee Self Service",
}
# ... unless a System Manager adds that role in WMSuite Settings. These can not be added.
OFFICE_ROLES = {
	"Administrator",
	"System Manager",
	"Script Manager",
	"Workspace Manager",
	"Website Manager",
	"Report Manager",
	"Dashboard Manager",
	"Accounts User",
	"Accounts Manager",
	"Auditor",
	"HR User",
	"HR Manager",
	"Leave Approver",
	"Expense Approver",
	"Sales Manager",
	"Sales Master Manager",
	"Purchase Manager",
	"Purchase Master Manager",
	"Item Manager",
	"Stock Manager",
	"Manufacturing Manager",
	"Projects Manager",
	"Quality Manager",
}


class OtherUser(frappe.AuthenticationError):
	"""Answers 401 like its parent, but Frappe ends no session for it: who is logged in stays so."""


def check_page_user():
	"""``before_request`` hook. A page opened for one user must not act as another one.

	On a shared tablet somebody else may have logged in since, in another tab. The app says
	whose page it is; requests without that header (Desk, other apps) are not touched.
	"""
	page_user = frappe.get_request_header(USER_HEADER)
	if page_user and frappe.session.user != "Guest" and unquote(page_user) != frappe.session.user:
		frappe.throw(_("Another user has logged in on this device. Reload the page."), OtherUser)


def is_ready():
	"""False until the site is migrated: the bench may run this code for older sites too."""
	return bool(frappe.db.table_exists(DOCTYPE) and frappe.get_meta(SETTINGS).has_field("quick_login"))


def is_on():
	return is_ready() and bool(cint(_settings().get("quick_login")))


def _settings():
	return frappe.get_cached_doc(SETTINGS)


def refused_roles(user):
	"""The roles that keep this user from having a PIN."""
	roles = set(frappe.get_roles(user))
	extra = {row.role for row in _settings().get("quick_login_roles") or []} - OFFICE_ROLES
	return roles - _AUTOMATIC_ROLES - FLOOR_ROLES - extra


def eligible(user):
	if user in ("Guest", "Administrator") or not is_on():
		return False
	if not cint(frappe.db.get_value("User", user, "enabled")) or not _on_a_profile(user):
		return False
	return not refused_roles(user)


def _on_a_profile(user):
	profiles = frappe.get_all(
		"POW Profile User", filters={"user": user, "parenttype": "POW Profile"}, pluck="parent"
	)
	return bool(profiles and frappe.db.exists("POW Profile", {"name": ["in", profiles], "disabled": 0}))


def _sha(text):
	return hashlib.sha256(text.encode()).hexdigest()


def _tablet():
	request = getattr(frappe.local, "request", None)
	secret = request.cookies.get(COOKIE) if request else None
	return _sha(secret) if secret and re.fullmatch(r"[\w-]{43}", secret) else None


def _password_mark(user):
	"""Changes when the user's password does."""
	auth = frappe.qb.Table("__Auth")
	row = (
		frappe.qb.from_(auth)
		.select(auth.password)
		.where((auth.doctype == "User") & (auth.name == user) & (auth.fieldname == "password"))
	).run()
	return _sha(row[0][0]) if row and row[0][0] else ""


def _works(row):
	days = cint(_settings().get("pin_days")) or 7
	return bool(
		eligible(row.user)
		and cint(row.failures) < MAX_FAILURES
		and row.password_on
		and get_datetime(row.password_on) > add_days(now_datetime(), -days)
		and row.password_mark == _password_mark(row.user)
	)


def _scrambled(pin, row_name, tablet):
	"""With the site's own key mixed in: four digits could be guessed from a copy of the database."""
	return hmac.new(
		get_encryption_key().encode(), f"pow:{tablet}:{row_name}:{pin}".encode(), "sha256"
	).hexdigest()


def _password_login_key():
	return f"pow_password_login:{_sha(frappe.session.sid)}"


def _just_logged_in():
	return bool(frappe.cache.get_value(_password_login_key(), expires=True))


# ── what the page needs ─────────────────────────────────────────────────


def for_page():
	"""The names, the lock and the menu. ``None`` when switched off.

	A guest gets the names of this tablet and nothing else.
	"""
	if not is_on():
		return None
	user, tablet = frappe.session.user, _tablet()
	rows = frappe.get_all(DOCTYPE, filters={"tablet": tablet}, fields=FIELDS) if tablet else []
	people = [
		{"id": row.name, "name": _full_name(row.user), "ready": _works(row)}
		for row in rows
		if eligible(row.user)
	]
	page = {"people": sorted(people, key=lambda p: p["name"].lower())}
	if user == "Guest":
		return page
	can = eligible(user)
	page.update(
		{
			"name": _full_name(user),
			"allowed": can,
			"mine": can and any(row.user == user for row in rows),
			"can_set": can and _just_logged_in(),
			"idle_minutes": cint(_settings().get("pin_idle_minutes")),
		}
	)
	return page


def _full_name(user):
	return frappe.db.get_value("User", user, "full_name") or user


# ── logging in ──────────────────────────────────────────────────────────


def after_login(login_manager=None):
	"""``on_session_creation`` hook: a password login renews this user's PIN on this tablet.

	Runs for every login of the site, so nothing in here may ever stop one.
	"""
	try:
		if _is_password_login() and eligible(frappe.session.user):
			_renew(frappe.session.user)
	except Exception:
		frappe.log_error(title="WarehouseSuite PIN login: renewing the PIN failed")


def _is_password_login():
	"""Only Frappe's own login. A PIN login of this or another app must not count as one."""
	request = getattr(frappe.local, "request", None)
	return bool(request) and (
		request.path == "/api/method/login" or frappe.local.form_dict.get("cmd") == "login"
	)


def _renew(user):
	frappe.cache.set_value(_password_login_key(), 1, expires_in_sec=SETUP_SECONDS)
	if tablet := _tablet():
		frappe.db.set_value(
			DOCTYPE,
			{"user": user, "tablet": tablet},
			{"failures": 0, "password_on": now_datetime(), "password_mark": _password_mark(user)},
		)


def set_pin(pin):
	user = frappe.session.user
	if not eligible(user):
		frappe.throw(_("PIN login is not available for this user."), frappe.PermissionError)
	if frappe.session.data.get("impersonated_by") or not _just_logged_in():
		frappe.throw(_("Log in with your password again to set a PIN."))
	pin = str(pin)
	if not re.fullmatch(r"[0-9]{4}", pin):
		frappe.throw(_("The PIN must be 4 digits."))
	if len(set(pin)) == 1 or pin in "0123456789" or pin in "9876543210":
		frappe.throw(_("This PIN is too easy to guess. Choose another one."))

	tablet = _tablet()
	if not tablet:
		secret = secrets.token_urlsafe(32)
		tablet = _sha(secret)
		frappe.local.cookie_manager.set_cookie(COOKIE, secret, httponly=True, max_age=COOKIE_SECONDS)
	name = frappe.db.get_value(DOCTYPE, {"user": user, "tablet": tablet})
	doc = frappe.get_doc(DOCTYPE, name) if name else frappe.new_doc(DOCTYPE)
	if not name:
		doc.update({"user": user, "tablet": tablet, "device": _device()})
		doc.insert(ignore_permissions=True)  # its name goes into the hash
	doc.update(
		{
			"pin_hash": passlibctx.hash(_scrambled(pin, doc.name, tablet)),
			"password_mark": _password_mark(user),
			"password_on": now_datetime(),
			"failures": 0,
		}
	)
	doc.save(ignore_permissions=True)


def _device():
	agent = frappe.get_request_header("User-Agent") or ""
	for word, name in (
		("iPad", "iPad"),
		("iPhone", "iPhone"),
		("Android", "Android"),
		("Macintosh", "Mac or iPad"),
		("Windows", "Windows"),
		("Linux", "Linux"),
	):
		if word in agent:
			return name
	return ""


def login(person, pin):
	"""``{"ok": 1}``, or ``{"ok": 0, "left": tries left}``. At 0 left the password is needed."""
	if frappe.session.user != "Guest":
		frappe.throw(_("Someone is logged in already. Reload the page."))
	if not is_on():
		return {"ok": 0, "left": 0}
	tablet = _tablet()
	# Nothing is written yet. Tries made at once must each see the count of the one before.
	frappe.db.rollback()
	row = tablet and frappe.db.get_value(
		DOCTYPE, {"name": str(person), "tablet": tablet}, FIELDS, as_dict=True, for_update=True
	)
	if not row or not _works(row):
		return {"ok": 0, "left": 0}
	if not passlibctx.verify(_scrambled(str(pin)[:10], row.name, tablet), row.pin_hash or ""):
		# Returned, not thrown: an error would undo the count.
		failures = cint(row.failures) + 1
		frappe.db.set_value(DOCTYPE, row.name, "failures", failures)
		return {"ok": 0, "left": MAX_FAILURES - failures}
	frappe.db.set_value(DOCTYPE, row.name, {"failures": 0, "last_used": now_datetime()})
	frappe.local.login_manager.login_as(row.user)
	return {"ok": 1}


def forget():
	"""Take the user's own PIN off this tablet."""
	tablet = _tablet()
	if tablet and is_ready():
		frappe.db.delete(DOCTYPE, {"user": frappe.session.user, "tablet": tablet})
