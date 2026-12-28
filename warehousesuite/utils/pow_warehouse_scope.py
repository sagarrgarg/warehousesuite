"""POW Profile warehouse expansion (source ∪ target roots + leaf descendants)."""

import frappe
from frappe import _
from frappe.utils import cint


def assert_user_on_pow_profile(pow_profile_name):
	"""Ensure current session user is assigned to the POW Profile.

	Args:
	    pow_profile_name: POW Profile document name.

	Returns:
	    POW Profile document (cached).

	Raises:
	    frappe.PermissionError: if not allowed.
	"""
	if frappe.session.user == "Guest":
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	if not pow_profile_name or not frappe.db.exists("POW Profile", pow_profile_name):
		frappe.throw(_("Invalid POW Profile"))

	in_profile = frappe.db.exists(
		"POW Profile User",
		{"parent": pow_profile_name, "user": frappe.session.user},
	)
	if not in_profile:
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	profile = frappe.get_cached_doc("POW Profile", pow_profile_name)
	if cint(profile.disabled):
		frappe.throw(_("This POW Profile is disabled"))

	return profile


def assert_pow_or_desk_user(doctype):
	"""Let in people on an enabled POW Profile and those who may read ``doctype`` anyway.

	For lookups that carry no profile. Without this any login, a customer's portal login
	included, can call them.
	"""
	user = frappe.session.user
	if user != "Guest":
		if frappe.has_permission(doctype, "read"):
			return
		profiles = frappe.get_all("POW Profile User", filters={"user": user}, pluck="parent")
		if profiles and frappe.db.exists("POW Profile", {"name": ["in", profiles], "disabled": 0}):
			return
	frappe.throw(_("Not permitted"), frappe.PermissionError)


def _expand_profile_warehouses(pow_profile_name, include_target=False):
	"""Return non-group warehouses for a POW Profile's source (and optionally target) roots."""
	from warehousesuite.warehousesuite.page.pow_dashboard.pow_dashboard import (
		get_all_child_warehouses,
	)

	profile = frappe.get_cached_doc("POW Profile", pow_profile_name)
	in_transit = profile.in_transit_warehouse or None
	rows = list(profile.source_warehouse or [])
	if include_target:
		rows.extend(list(profile.target_warehouse or []))

	seen = set()
	out = []

	def add(name):
		if name and name not in seen:
			seen.add(name)
			out.append(name)

	for row in rows:
		w = (row.warehouse or "").strip()
		if not w:
			continue
		is_group = cint(frappe.db.get_value("Warehouse", w, "is_group"))
		if not is_group:
			add(w)
		for ch in get_all_child_warehouses(w, in_transit):
			add(ch.get("name"))

	return out


def get_pow_profile_delivery_warehouse_scope(pow_profile_name):
	"""Union of profile source/target warehouses plus non-group descendants."""
	return _expand_profile_warehouses(pow_profile_name, include_target=True)


def get_pow_profile_source_warehouse_scope(pow_profile_name):
	"""Source (allowed) warehouses + non-group descendants.

	These are the warehouses the user physically operates at: they **send
	from** and **receive to** these warehouses.
	"""
	return _expand_profile_warehouses(pow_profile_name, include_target=False)


def get_all_transit_warehouses():
	"""Return set of all Transit warehouses (by warehouse_type or POW Profile config)."""
	by_type = frappe.get_all("Warehouse", filters={"warehouse_type": "Transit"}, pluck="name")
	by_profile = frappe.get_all(
		"POW Profile",
		filters={"in_transit_warehouse": ["is", "set"]},
		pluck="in_transit_warehouse",
	)
	return {w.strip() for w in (by_type + by_profile) if w and w.strip()}


def get_pow_ownership_context():
	"""Compute global POW Profile warehouse ownership and transit sets in minimal queries.

	Returns:
	    dict with:
	      - transit_warehouses: set[str]
	      - warehouse_owners: dict[str, list[str]]  (leaf warehouse -> sorted owning profile names)
	      - user_own_warehouses: dict[str, set[str]] (user -> union of source scope warehouses)
	      - users_with_profile: set[str]
	"""
	transit = get_all_transit_warehouses()
	profiles = frappe.get_all(
		"POW Profile",
		filters={"disabled": 0},
		fields=["name", "in_transit_warehouse"],
	)
	if not profiles:
		return {
			"transit_warehouses": transit,
			"warehouse_owners": {},
			"user_own_warehouses": {},
			"users_with_profile": set(),
		}

	profile_names = [p.name for p in profiles]
	profile_transit = {p.name: (p.in_transit_warehouse or "").strip() for p in profiles}

	src_rows = frappe.get_all(
		"Select Warehouse",
		filters={
			"parenttype": "POW Profile",
			"parentfield": "source_warehouse",
			"parent": ["in", profile_names],
		},
		fields=["parent", "warehouse"],
	)
	user_rows = frappe.get_all(
		"POW Profile User",
		filters={"parenttype": "POW Profile", "parent": ["in", profile_names]},
		fields=["parent", "user"],
	)
	all_wh = frappe.get_all(
		"Warehouse",
		fields=["name", "lft", "rgt", "is_group"],
	)
	wh_by_name = {w.name: w for w in all_wh}

	def expand_root(wh_name, excl_transit):
		node = wh_by_name.get(wh_name)
		if not node:
			return set()
		if not cint(node.is_group):
			return {wh_name} if wh_name not in transit and wh_name != excl_transit else set()
		return {
			w.name
			for w in all_wh
			if w.lft > node.lft
			and w.rgt < node.rgt
			and not cint(w.is_group)
			and w.name not in transit
			and w.name != excl_transit
		}

	profile_scope = {p: set() for p in profile_names}
	for row in src_rows:
		wh = (row.warehouse or "").strip()
		if wh and row.parent in profile_scope:
			profile_scope[row.parent] |= expand_root(wh, profile_transit.get(row.parent))

	warehouse_owners = {}
	for prof, wh_set in profile_scope.items():
		for wh in wh_set:
			warehouse_owners.setdefault(wh, []).append(prof)
	for wh in warehouse_owners:
		warehouse_owners[wh].sort()

	user_own_warehouses = {}
	users_with_profile = set()
	for row in user_rows:
		u = (row.user or "").strip()
		if u and row.parent in profile_scope:
			users_with_profile.add(u)
			user_own_warehouses.setdefault(u, set()).update(profile_scope[row.parent])

	return {
		"transit_warehouses": transit,
		"warehouse_owners": warehouse_owners,
		"user_own_warehouses": user_own_warehouses,
		"users_with_profile": users_with_profile,
	}


def get_pow_profile_target_receive_scope(pow_profile_name):
	"""Deprecated alias — use ``get_pow_profile_source_warehouse_scope`` instead."""
	return get_pow_profile_source_warehouse_scope(pow_profile_name)


# ── Reusable guards for whitelisted endpoints ───────────────────────────


def _assert_profile_operation(profile, operation):
	"""Raise PermissionError if the requested operation flag is disabled on the profile."""
	if not operation:
		return
	if operation == "manufacturing":
		allowed = bool(
			cint(getattr(profile, "manufacturing", 0))
			or cint(getattr(profile, "continuous_manufacturing", 0))
		)
	else:
		allowed = bool(cint(getattr(profile, operation, 0)))

	if not allowed:
		frappe.throw(
			_("Operation '{0}' is not enabled on POW Profile '{1}'.").format(operation, profile.name),
			frappe.PermissionError,
		)


def validate_pow_profile_access(pow_profile_name, scope="delivery", operation=None):
	"""Assert user membership on profile, optional operation flag, and return warehouse scope.

	Args:
	    pow_profile_name: POW Profile name (required).
	    scope: ``"source"`` (own physical warehouses) or ``"delivery"`` (source ∪ target).
	    operation: optional POW Profile operation checkbox fieldname to enforce.

	Returns:
	    tuple(profile_doc, allowed_warehouses: list[str])
	"""
	if not pow_profile_name:
		frappe.throw(_("POW Profile is required for this operation."), frappe.PermissionError)
	profile = assert_user_on_pow_profile(pow_profile_name)
	_assert_profile_operation(profile, operation)
	if scope == "source":
		allowed = get_pow_profile_source_warehouse_scope(pow_profile_name)
	else:
		allowed = get_pow_profile_delivery_warehouse_scope(pow_profile_name)
	return profile, allowed


def assert_warehouses_in_scope(warehouses, allowed, label="warehouse"):
	"""Throw PermissionError if any warehouse is not in the allowed list.

	Args:
	    warehouses: iterable of warehouse names to check.
	    allowed: list/set of permitted warehouse names.
	    label: human label for the error message.
	"""
	allowed_set = set(allowed)
	for wh in warehouses:
		if wh and wh not in allowed_set:
			frappe.throw(
				_("{0} '{1}' is not permitted under your POW Profile.").format(label.title(), wh),
				frappe.PermissionError,
			)
