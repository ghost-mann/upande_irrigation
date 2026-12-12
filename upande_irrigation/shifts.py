"""Shift lookup, reading the Irrigation Scheduler's shift_blocks table.

Replaces the Block Type queries. A shift is one row per block, so the shift-level
columns repeat across a shift's rows; every reader here takes the first row of a
shift and ignores the rest, which is safe because the loader refuses to import a
shift whose rows disagree.
"""

import frappe

SCHEDULER = "Irrigation Scheduler"
SEPARATOR = " - SHIFT "


def _rows():
	return frappe.get_single(SCHEDULER).shift_blocks or []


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


def shift_overrides(shift):
	"""This shift's rate and coverage. Zero means inherit the farm default."""
	for r in _rows():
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


def section_of(shift):
	"""The shift's section: its rows' `section`, else derived from the name prefix."""
	for r in _rows():
		if r.shift == shift and r.get("section"):
			return r.section
	return section_for_prefix(_prefix_of(shift))


def shifts_of_section(section, active_only=True):
	"""Shift names of a section, in shift-number order.

	A shift belongs to a section by its rows' `section` or, when blank, by name prefix.
	"""
	names, by_prefix = set(), {}
	for r in _rows():
		if not r.shift or (active_only and not r.is_active):
			continue
		row_section = r.get("section")
		if not row_section:
			prefix = _prefix_of(r.shift)
			if prefix not in by_prefix:
				by_prefix[prefix] = section_for_prefix(prefix)
			row_section = by_prefix[prefix]
		if row_section == section:
			names.add(r.shift)
	return sorted(names, key=lambda s: (_shift_number(s), s))
