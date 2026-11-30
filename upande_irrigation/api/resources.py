"""Water & Energy API: usage per pump and per period for the dashboard charts.

Sources:
- Water Transfer: the main pump's (Reservoir intake) log, river → reservoir.
  Reservoir Pumping Record is read only on a day with no Water Transfer, never
  added to it.
- Water / Electricity Meter Reading: section pumps. A reading's units cover the
  days since the previous reading on the same meter (engine.usage.spread).

Every reading belongs to a pump. Legacy rows without one count for the active
pump of their section, else as "Unassigned" (in the farm totals, never under a
single pump).

Callable as: frappe.call({method: 'upande_irrigation.api.resources.fetch'})
"""

import datetime as dt

import frappe
from frappe.utils import add_days, getdate, nowdate

from upande_irrigation.engine import usage as U

INTAKE = "Reservoir intake"
UNASSIGNED = "Unassigned"
LOOKBACK_DAYS = 92  # how far before the range to look for the reading a span starts from


def _friendly_label(wh_name):
	"""'23HA_SECTION - KL' -> '23 Ha'; 'PLOT_SECTION' -> 'PLOT'."""
	base = (wh_name or "").replace("_SECTION", "")
	if " - " in base:
		base = base.rsplit(" - ", 1)[0]
	base = base.strip()
	if base.upper().endswith("HA"):
		return base[:-2].strip() + " ha"
	return base


def _s(v):
	return None if v is None else str(v)


def _pumps(farm):
	filters = {"farm": farm} if farm else {}
	rows = frappe.get_all(
		"Irrigation Pump Profile",
		fields=["name", "farm", "pump_name", "pump_role", "water_source", "irrigation_section", "is_active",
		        "pump_flow_rate_m3_per_hr", "pump_kwh_per_hr", "water_target_m3_per_week", "kwh_target_per_week",
		        "water_meter_multiplier", "electricity_meter_multiplier"],
		filters=filters, order_by="pump_role desc, irrigation_section asc", limit_page_length=0)
	for p in rows:
		if p.pump_role == INTAKE:
			p.label = p.pump_name or f"Main pump · {p.farm}"
			p.short = "Main pump"
		else:
			sec = _friendly_label(p.irrigation_section)
			p.label = p.pump_name or f"{sec} pump"
			p.short = sec
	return rows


def _readings(doctype, farm, start, end, section_pump):
	filters = {"docstatus": ["<", 2], "date": ["between", [add_days(start, -LOOKBACK_DAYS), f"{end} 23:59:59"]]}
	if farm:
		filters["farm"] = farm
	rows = frappe.get_all(
		doctype, filters=filters,
		fields=["name", "date", "pump", "irrigation_section", "farm", "previous_reading", "new_reading",
		        "units_used", "multiplier", "flag"],
		order_by="date asc, creation asc", limit_page_length=0)
	if farm:
		# Legacy rows have no farm: take them when their section is on this farm.
		legacy = frappe.get_all(
			doctype, filters={**{k: v for k, v in filters.items() if k != "farm"}, "farm": ["is", "not set"]},
			fields=["name", "date", "pump", "irrigation_section", "farm", "previous_reading", "new_reading",
			        "units_used", "multiplier", "flag"],
			order_by="date asc, creation asc", limit_page_length=0)
		farm_sections = set(frappe.get_all("Warehouse", filters={"custom_farm": farm}, pluck="name"))
		rows += [r for r in legacy if r.irrigation_section in farm_sections]
	for r in rows:
		r.key = r.pump or section_pump.get(r.irrigation_section) or UNASSIGNED
	return rows


def _transfers(farm, start, end, intake_names):
	filters = {"docstatus": ["<", 2], "date": ["between", [start, end]]}
	if farm:
		filters["farm"] = farm
	wt = frappe.get_all(
		"Water Transfer", filters=filters,
		fields=["name", "date", "farm", "pump", "start_time", "stop_time", "total_hours", "water_meter_reading_start",
		        "water_meter_reading_stop", "water_used", "electricity_meter_reading_start",
		        "electricity_meter_reading_stop", "electricity_used", "flag"],
		order_by="date asc, start_time asc", limit_page_length=0)
	for r in wt:
		r.hours = _hours(r.total_hours)
		r.source = "Water Transfer"
	wt_days = {str(r.date) for r in wt}
	rpr = frappe.get_all(
		"Reservoir Pumping Record", filters=filters,
		fields=["name", "date", "farm", "total_hours", "electricity_used_units", "volume_of_water_used_m3"],
		order_by="date asc", limit_page_length=0)
	for r in rpr:
		if str(r.date) in wt_days:
			continue
		wt.append(frappe._dict(name=r.name, date=r.date, farm=r.farm, pump=None, hours=r.total_hours or 0,
		                       water_used=r.volume_of_water_used_m3, electricity_used=r.electricity_used_units,
		                       flag=None, source="Reservoir Pumping Record"))
	wt.sort(key=lambda r: str(r.date))
	return wt


def _hours(t):
	if t in (None, ""):
		return 0
	if isinstance(t, dt.timedelta):
		return round(t.total_seconds() / 3600, 2)
	parts = [float(x) for x in str(t).split(":")]
	return round(parts[0] + (parts[1] if len(parts) > 1 else 0) / 60 + (parts[2] if len(parts) > 2 else 0) / 3600, 2)


@frappe.whitelist()
def fetch(days=30, farm=None, pump=None, section=None, from_date=None, to_date=None):
	try:
		days = max(1, min(int(days), 3650))
	except (TypeError, ValueError):
		days = 30
	end = getdate(to_date) if to_date else getdate(nowdate())
	start = getdate(from_date) if from_date else add_days(end, -(days - 1))
	if start > end:
		start, end = end, start
	days = (end - start).days + 1
	gran = U.granularity(days)
	slot_list = U.slots(start, end, gran)

	pumps = _pumps(farm)
	by_name = {p.name: p for p in pumps}
	intakes = [p for p in pumps if p.pump_role == INTAKE]
	section_pumps = [p for p in pumps if p.pump_role != INTAKE]
	section_pump = {p.irrigation_section: p.name for p in section_pumps if p.is_active}
	if section and not pump:  # older callers pass a section
		pump = section_pump.get(section)

	# ── Reservoir (main pump) ─────────────────────────────────────
	tr = _transfers(farm, start, end, [p.name for p in intakes])
	in_w, sp_w = U.bucket(U.direct(tr, "water_used", start, end), slot_list, gran)
	in_e, _ = U.bucket(U.direct(tr, "electricity_used", start, end), slot_list, gran)
	in_h, _ = U.bucket(U.direct(tr, "hours", start, end), slot_list, gran)
	in_eff = U.ratio(in_w, in_e)
	eff_vals = sorted(v for v in in_eff if v is not None)
	intake = {
		"water": in_w, "elec": in_e, "hours": in_h, "eff": in_eff,
		"eff_median": eff_vals[len(eff_vals) // 2] if eff_vals else None,
		"pumps": [p.label for p in intakes],
	}

	# ── Sections (section pumps) ──────────────────────────────────
	water = _readings("Water Meter Reading", farm, start, end, section_pump)
	elec = _readings("Electricity Meter Reading", farm, start, end, section_pump)
	keys = [p.name for p in section_pumps if p.is_active or p.name in {r.key for r in water + elec}]
	if any(r.key == UNASSIGNED for r in water + elec):
		keys.append(UNASSIGNED)
	if pump:
		keys = [k for k in keys if k == pump]
	sections = []
	for k in keys:
		p = by_name.get(k)
		sw = U.spread([{"date": r.date, "units": r.units_used} for r in water if r.key == k], start, end)
		se = U.spread([{"date": r.date, "units": r.units_used} for r in elec if r.key == k], start, end)
		w, wf = U.bucket(sw, slot_list, gran)
		e, ef = U.bucket(se, slot_list, gran)
		sections.append({
			"key": k,
			"label": p.short if p else "Unassigned",
			"pump": p.label if p else None,
			"section": p.irrigation_section if p else None,
			"source": (p.water_source or "Reservoir") if p else None,
			"water": w, "water_spread": wf, "elec": e, "elec_spread": ef, "eff": U.ratio(w, e),
			"water_target": U.targets(p.water_target_m3_per_week, slot_list) if p else None,
			"elec_target": U.targets(p.kwh_target_per_week, slot_list) if p else None,
			"water_total": round(sum(v for v in w if v), 2), "elec_total": round(sum(v for v in e if v), 2),
		})

	# ── Reservoir in vs out ──────────────────────────────────────
	draw_from = [s for s in sections if s["source"] == "Reservoir"]
	balance = {
		"inflow": in_w,
		"draw": U.add(*[s["water"] for s in draw_from]) if draw_from else [None] * len(slot_list),
		"excluded": [s["label"] for s in sections if s["source"] == "River direct"],
	}

	# ── Coverage and flags ────────────────────────────────────────
	in_range = lambda r: getdate(r.date) >= getdate(start)  # noqa: E731
	coverage = []
	for p in intakes:
		mine = [r for r in tr if r.pump == p.name or (not r.pump and r.farm == p.farm)]
		last = mine[-1].date if mine else next(iter(frappe.get_all(
			"Water Transfer", filters={"pump": p.name, "docstatus": ["<", 2]}, pluck="date",
			order_by="date desc", limit=1)), None)
		coverage.append(_cov(p.label, "Water Transfer", last, len(mine), end, p.name))
	for p in section_pumps:
		if not p.is_active:
			continue
		for label, rows, dtname in (("Water meter", water, "Water Meter Reading"), ("Electricity meter", elec, "Electricity Meter Reading")):
			mine = [r for r in rows if r.key == p.name]
			last = mine[-1].date if mine else None
			coverage.append(_cov(f"{p.label} · {label}", dtname, last, len([r for r in mine if in_range(r)]), end, p.name))

	flagged = [
		{"doctype": "Water Transfer", "name": r.name, "date": _s(r.date), "pump": _plabel(by_name, r.pump),
		 "units": r.water_used, "unit": "m³", "flag": r.flag}
		for r in tr if r.flag
	] + [
		{"doctype": dtname, "name": r.name, "date": _s(r.date), "pump": _plabel(by_name, r.key),
		 "units": r.units_used, "unit": unit, "flag": r.flag}
		for rows, dtname, unit in ((water, "Water Meter Reading", "m³"), (elec, "Electricity Meter Reading", "kWh"))
		for r in rows if r.flag and in_range(r)
	]

	def table(rows):
		return [{"name": r.name, "date": _s(r.date), "pump": _plabel(by_name, r.key), "previous": r.previous_reading,
		         "new": r.new_reading, "factor": r.multiplier, "units": r.units_used, "flag": r.flag}
		        for r in reversed(rows) if in_range(r) and (not pump or r.key == pump)]

	tot_in = sum(v for v in in_w if v)
	tot_ie = sum(v for v in in_e if v)
	return {
		"meta": {
			"days": days, "start_date": str(start), "end_date": str(end), "granularity": gran,
			"labels": [s[1] for s in slot_list], "keys": [s[0] for s in slot_list],
			"farm": farm, "pump": pump,
		},
		"pumps": [{"name": p.name, "farm": p.farm, "label": p.label, "short": p.short, "role": p.pump_role, "section": p.irrigation_section,
		           "source": p.water_source, "active": p.is_active, "water_factor": p.water_meter_multiplier,
		           "elec_factor": p.electricity_meter_multiplier, "flow": p.pump_flow_rate_m3_per_hr,
		           "kwh_hr": p.pump_kwh_per_hr, "water_target": p.water_target_m3_per_week,
		           "elec_target": p.kwh_target_per_week} for p in pumps],
		"intake": intake,
		"sections": sections,
		"balance": balance,
		"totals": {
			"inflow_m3": round(tot_in, 1), "intake_kwh": round(tot_ie, 1),
			"intake_eff": round(tot_in / tot_ie, 2) if tot_ie else None,
			"intake_hours": round(sum(v for v in in_h if v), 1),
			"section_m3": round(sum(s["water_total"] for s in sections), 1),
			"section_kwh": round(sum(s["elec_total"] for s in sections), 1),
			"flagged": len(flagged),
		},
		"coverage": coverage,
		"flagged": flagged,
		"tables": {
			"transfers": [{"name": r.name, "date": _s(r.date), "source": r.source, "pump": _plabel(by_name, r.pump), "pump_name": r.pump, "farm": r.farm,
			               "start": r.get("start_time"), "stop": r.get("stop_time"), "hours": r.hours,
			               "water": r.water_used, "elec": r.electricity_used, "flag": r.flag} for r in reversed(tr)],
			"water": table(water),
			"elec": table(elec),
		},
	}


def _plabel(by_name, key):
	p = by_name.get(key)
	return p.label if p else (UNASSIGNED if key == UNASSIGNED else None)


def _cov(label, doctype, last, count, end, pump=None):
	return {"label": label, "doctype": doctype, "pump": pump, "last": _s(getdate(last)) if last else None,
	        "days_since": (getdate(end) - getdate(last)).days if last else None, "count": count}
