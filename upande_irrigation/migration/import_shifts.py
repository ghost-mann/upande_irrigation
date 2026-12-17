"""One-off import of the 57 v15 shifts, with the sheet's rates and the go-live settings.

Run on live only with the owner's go-ahead:
  bench --site <site> execute upande_irrigation.migration.import_shifts.run --kwargs "{'dry_run': False}"

The default is a dry run: all the work is done, the report is built, then everything
is rolled back. A live run refuses outright if any row would be excluded for a missing
warehouse, or if a shift's block sits under another section (a dry run lists those in
the report's "mixed_sections"), so the site never ends up half imported.
"""

import collections

import frappe

from upande_irrigation.migration import shift_loader
from upande_irrigation.shifts import SEPARATOR, section_for_prefix

SCHEDULER = shift_loader.SCHEDULER
STAGE = "Irrigation Season Stage"

# prefix -> (application_rate_mm_hr, irrigation_coverage), from the irrigation sheet.
# v15 stored zeros on every row; these replace them.
# The 23 HA tab leaves coverage out of its hours, so its shifts carry 100 %.
RATES = {"23HA": (2.98, 100), "56HA": (2.34, 59), "65HA": (2.34, 59), "70HA": (2.34, 59)}

STAGE_NAME = "Flowering → fruit expansion"
STAGE_PCT = 100
STAGE_FROM = "2026-01-01"
RUN_DAY = "Saturday"


def _prefix(shift):
	return (shift or "").rsplit(SEPARATOR, 1)[0]


def _resolve(rows):
	"""Return (usable rows with `section` set, excluded)."""
	usable, excluded = [], []
	sections = {}
	for r in rows:
		r = dict(r)
		prefix = _prefix(r["shift"])
		if prefix not in sections:
			sections[prefix] = section_for_prefix(prefix)
		section = sections[prefix]
		if not section:
			excluded.append({"shift": r["shift"], "block": r.get("block"),
				"reason": f"no section warehouse for prefix {prefix}"})
		elif not r.get("block") or not frappe.db.exists("Warehouse", r["block"]):
			excluded.append({"shift": r["shift"], "block": r.get("block"),
				"reason": f"block warehouse {r.get('block')} does not exist on this site"})
		else:
			r["section"] = section
			usable.append(r)
	return usable, excluded


def _refuse_mixed_sections(rows, dry_run=False):
	"""A shift's blocks must sit under the section its name says, not another one.

	A live run refuses. A dry run returns the problems for the report, so one dry
	run shows every defect the owner has to settle, not only the first kind."""
	problems = []
	for r in rows:
		parent = frappe.db.get_value("Warehouse", r["block"], "parent_warehouse")
		if parent and "_SECTION" in parent and parent != r["section"]:
			problems.append(f"{r['shift']}: block {r['block']} is under {parent}, not {r['section']}")
	if problems and not dry_run:
		frappe.throw("Mixed sections in shift mapping:\n" + "\n".join(problems), frappe.ValidationError)
	return problems


def _ensure_stages(sections):
	created = []
	for section in sorted(sections):
		if frappe.db.exists(STAGE, {"section": section}):
			continue
		frappe.get_doc({
			"doctype": STAGE, "section": section, "stage": STAGE_NAME,
			"stage_pct": STAGE_PCT, "from_date": STAGE_FROM,
		}).insert(ignore_permissions=True)
		created.append(section)
	return created


def run(dry_run=True, rows=None):
	if rows is None:
		import json
		import os
		path = os.path.join(os.path.dirname(__file__), "data", "shift_mapping.json")
		with open(path) as fh:
			rows = json.load(fh)

	usable, excluded = _resolve(rows)
	# Group-warehouse rows (v15's 23HA_SECTION rows) are reported, not loaded. Pull them
	# out before validation so their duplicate rows do not fail the strict check.
	usable, groups = shift_loader._exclude_group_warehouses(usable)
	if excluded and not dry_run:
		frappe.throw(
			"Refusing a live import: rows excluded for missing warehouses:\n"
			+ "\n".join(f"{e['shift']} / {e['block']}: {e['reason']}" for e in excluded)
		)
	mixed = _refuse_mixed_sections(usable, dry_run=dry_run)

	for r in usable:
		rate, coverage = RATES.get(_prefix(r["shift"]), (r.get("application_rate_mm_hr") or 0, r.get("irrigation_coverage") or 0))
		r["application_rate_mm_hr"], r["irrigation_coverage"] = rate, coverage

	frappe.db.savepoint("import_shifts")
	try:
		result = shift_loader.load_mapping(usable, strict=True, commit=False)
		stages = _ensure_stages({r["section"] for r in usable})
		sched = frappe.get_single(SCHEDULER)
		sched.enabled = 1
		sched.auto_run_enabled = 1
		sched.run_day_of_week = RUN_DAY
		sched.save(ignore_permissions=True)
	except Exception:
		frappe.db.rollback(save_point="import_shifts")
		frappe.clear_document_cache(SCHEDULER, SCHEDULER)
		raise

	report = {
		"shifts": len({r["shift"] for r in usable}),
		"rows": result["loaded"],
		"excluded": excluded + groups + result["excluded"],
		"notes": result["notes"],
		"mixed_sections": mixed,
		"stages_created": stages,
		"settings": {"enabled": 1, "auto_run_enabled": 1, "run_day_of_week": RUN_DAY},
		"dry_run": bool(dry_run),
	}
	if dry_run:
		frappe.db.rollback(save_point="import_shifts")
		frappe.clear_document_cache(SCHEDULER, SCHEDULER)
	else:
		frappe.db.commit()
	return report
