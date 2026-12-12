"""Backfill Irrigation Shift Block.section and clean Irrigation Run.section.

Shift rows gain a `section` Warehouse link; fill it from the shift-name prefix
("70HA - SHIFT 3" -> "70HA_SECTION - KL"). Irrigation Run.section used to be free
text; it is now a Warehouse link, so values that are not Warehouses are cleared.
"""

import frappe

from upande_irrigation import shifts


def execute():
	rows = frappe.get_all(
		"Irrigation Shift Block",
		filters={"parenttype": "Irrigation Scheduler"},
		fields=["name", "shift", "section"],
	)
	cache, filled = {}, 0
	for r in rows:
		if r.section:
			continue
		prefix = shifts._prefix_of(r.shift)
		if prefix not in cache:
			cache[prefix] = shifts.section_for_prefix(prefix)
		if cache[prefix]:
			frappe.db.set_value("Irrigation Shift Block", r.name, "section", cache[prefix], update_modified=False)
			filled += 1

	cleaned = 0
	if frappe.db.has_column("Irrigation Run", "section"):
		bad = frappe.db.sql(
			"""select r.name from `tabIrrigation Run` r
			where ifnull(r.section, '') != ''
			and not exists (select 1 from `tabWarehouse` w where w.name = r.section)"""
		)
		for (name,) in bad:
			frappe.db.set_value("Irrigation Run", name, "section", None, update_modified=False)
			cleaned += 1
	frappe.logger("upande_irrigation").info(
		f"weekly_planner_schema: {filled} shift rows given a section, {cleaned} run sections cleared"
	)
	return {"filled": filled, "cleaned": cleaned}
