"""Shared arithmetic for Water and Electricity Meter Reading (and Water Transfer).

Ported from the v15 "… Meter Reading Updater" Client Scripts, which did this in
the browser only. Here it runs in validate(), so a reading saved from the API or
the dashboard gets the same treatment as one typed into the form.

A reading belongs to an Irrigation Pump Profile (a section pump). The pump
gives its section and farm, and the factor its meter counts in (the Lokitela
reservoir water meter counts in 10 m³). Readings saved before pumps existed
have no pump; they keep chaining by section.

validate() is suppressed by migration.pull.insert_preserving, so migrated rows
keep the units_used they were stored with — see tests/test_meter_readings.py
for why that matters for the v15 water rows.
"""

import frappe
from frappe import _
from frappe.utils import flt, get_datetime

INTAKE = "Reservoir intake"
CAPACITY_FLAG = "Above pump capacity"

# doctype -> (pump meter-factor field, pump rate field per hour)
KIND = {
	"Water Meter Reading": ("water_meter_multiplier", "pump_flow_rate_m3_per_hr"),
	"Electricity Meter Reading": ("electricity_meter_multiplier", "pump_kwh_per_hr"),
}


def pump_of(name):
	if not name:
		return None
	return frappe.db.get_value(
		"Irrigation Pump Profile", name,
		["name", "farm", "pump_role", "irrigation_section", "water_meter_multiplier",
		 "electricity_meter_multiplier", "pump_flow_rate_m3_per_hr", "pump_kwh_per_hr"],
		as_dict=True,
	)


def capacity_flag(units, rate_per_hr, hours):
	"""CAPACITY_FLAG when `units` is more than the pump could deliver in `hours`."""
	if not flt(rate_per_hr) or not hours or hours <= 0:
		return None
	return CAPACITY_FLAG if flt(units) > flt(rate_per_hr) * hours + 1e-9 else None


def apply_meter_rules(doc):
	factor_field, rate_field = KIND[doc.doctype]
	pump = pump_of(doc.get("pump"))
	if doc.get("pump") and not pump:
		frappe.throw(_("Pump {0} not found.").format(doc.pump))
	if pump:
		if pump.pump_role == INTAKE:
			frappe.throw(_("{0} is the main pump. Log it in Water Transfer, not as a meter reading.").format(doc.pump),
			             title=_("Main pump"))
		doc.irrigation_section = pump.irrigation_section
		doc.farm = pump.farm

	prev = None
	if doc.previous_reading in (None, "") or (doc.is_new() and not flt(doc.previous_reading)):
		prev = previous_row(doc)
		doc.previous_reading = flt(prev.new_reading) if prev else 0
	if doc.new_reading in (None, ""):
		return
	if flt(doc.new_reading) < flt(doc.previous_reading):
		frappe.throw(
			_("New Reading ({0}) cannot be less than the Previous Reading ({1}).").format(
				flt(doc.new_reading), flt(doc.previous_reading)
			),
			title=_("Meter went backwards"),
		)
	factor = flt(pump.get(factor_field)) or 1 if pump else 1
	doc.multiplier = factor
	doc.units_used = (flt(doc.new_reading) - flt(doc.previous_reading)) * factor

	doc.flag = None
	if pump:
		prev = prev or previous_row(doc)
		if prev and prev.date and doc.date:
			hours = (get_datetime(doc.date) - get_datetime(prev.date)).total_seconds() / 3600
			doc.flag = capacity_flag(doc.units_used, pump.get(rate_field), hours)
		if doc.flag:
			frappe.msgprint(
				_("{0} units since the last reading is more than this pump can deliver at its rated {1} per hour. "
				  "Check the reading or the pump's rating.").format(flt(doc.units_used, 1), flt(pump.get(rate_field))),
				indicator="orange", alert=True)


def previous_row(doc):
	"""The latest non-cancelled reading on the same meter dated on or before this one.

	"On or before" is what lets an operator back-fill a missed day: its baseline
	is the reading before it, not the newest one (which would reject it as the
	meter going backwards). A meter is its pump; readings without a pump (from
	before pumps existed) are identified by their irrigation_section, and those
	without either (all 310 v15 electricity rows) share a single meter."""
	filters = {"docstatus": ["<", 2], "name": ["!=", doc.name or ""]}
	if doc.date:
		filters["date"] = ["<=", doc.date]
	if doc.get("pump"):
		filters["pump"] = doc.pump
	else:
		filters["pump"] = ["is", "not set"]
		filters["irrigation_section"] = doc.irrigation_section or ["is", "not set"]
	rows = frappe.get_all(
		doc.doctype, filters=filters, fields=["new_reading", "date"], order_by="date desc, creation desc", limit=1
	)
	return rows[0] if rows else None


def latest_reading(doc):
	row = previous_row(doc)
	return flt(row.new_reading) if row else 0
