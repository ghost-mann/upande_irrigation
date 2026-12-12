"""Shift lookup, reading the Irrigation Scheduler's shift_blocks table.

Replaces the Block Type queries. A shift is one row per block, so the shift-level
columns repeat across a shift's rows; every reader here takes the first row of a
shift and ignores the rest, which is safe because the loader refuses to import a
shift whose rows disagree and Irrigation Scheduler.validate refuses to save one.

Every reader takes an optional `rows`: the shift_blocks table read once by the
caller (rows_once) so a whole generate pass reads the Single once, not once per
shift.
"""

import frappe

SCHEDULER = "Irrigation Scheduler"
SEPARATOR = " - SHIFT "


def rows_once():
	"""The Scheduler's shift_blocks, read now. Pass the result as `rows` to the
	readers below to avoid re-reading the Single per shift."""
	return frappe.get_single(SCHEDULER).shift_blocks or []


def _rows(rows=None):
	return rows_once() if rows is None else rows


def _shift_number(shift):
	"""Trailing integer of '70HA - SHIFT 20'. Block Type sorted on this, so we do too."""
	tail = (shift or "").rsplit(SEPARATOR, 1)[-1]
	try:
		return int(tail)
	except (TypeError, ValueError):
		return 0


def active_shifts(farm, prefix):
	"""Active shift names for one section prefix, in irrigation order."""
	wanted = f"{prefix}{SEPARATOR}"
	names = {
		r.shift
		for r in _rows()
		if r.is_active and r.farm == farm and (r.shift or "").startswith(wanted)
	}
	return sorted(names, key=lambda s: (_shift_number(s), s))


def count_active_shifts(farm, prefix):
	return len(active_shifts(farm, prefix))


def shift_overrides(shift, rows=None):
	"""This shift's rate and coverage. Zero means inherit the farm default."""
	for r in _rows(rows):
		if r.shift == shift:
			return {
				"application_rate_mm_hr": float(r.application_rate_mm_hr or 0),
				"irrigation_coverage": float(r.irrigation_coverage or 0),
			}
	return {"application_rate_mm_hr": 0.0, "irrigation_coverage": 0.0}


def blocks_of(shift):
	"""Block warehouse names this shift waters."""
	return [r.block for r in _rows() if r.shift == shift and r.block]


def _prefix_of(shift):
	return (shift or "").rsplit(SEPARATOR, 1)[0]


def section_for_prefix(prefix):
	"""The section Warehouse for a shift prefix: '70HA' -> '70HA_SECTION - KL'.

	Tries the KL warehouse first, then the same name under any company abbreviation.
	"""
	if not prefix:
		return None
	exact = f"{prefix}_SECTION - KL"
	if frappe.db.exists("Warehouse", exact):
		return exact
	return frappe.db.get_value(
		"Warehouse",
		{"name": ["like", f"{frappe.db.escape(prefix, percent=False)[1:-1].replace('_', chr(92) + '_')}\\_SECTION - %"]},
		"name",
		order_by="name",
	)


def section_of(shift, rows=None, _memo=None):
	"""The shift's section: its rows' `section`, else derived from the name prefix.

	One answer per shift: the first row (table order) that carries a section wins.
	`_memo` caches the prefix lookups of one pass."""
	for r in _rows(rows):
		if r.shift == shift and r.get("section"):
			return r.section
	prefix = _prefix_of(shift)
	if _memo is None:
		return section_for_prefix(prefix)
	if prefix not in _memo:
		_memo[prefix] = section_for_prefix(prefix)
	return _memo[prefix]


def shifts_of_section(section, active_only=True, rows=None):
	"""Shift names of a section, in shift-number order.

	Each shift belongs to exactly one section, section_of's: a shift whose rows
	name two sections is never listed under both."""
	rows = _rows(rows)
	names = {r.shift for r in rows if r.shift and (not active_only or r.is_active)}
	memo = {}
	mine = [s for s in names if section_of(s, rows, memo) == section]
	return sorted(mine, key=lambda s: (_shift_number(s), s))
