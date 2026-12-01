"""Today — the home screen: what needs a decision, and what still needs recording.

Everything here is read from the existing engines: block depletion from the daily
balance (api.balance.state), today's cycles from the run sheet, soil readings from
Irrometer Reading, water in vs used from api.resources.fetch. Nothing is computed
twice; this module only picks what a manager needs at 7 am and says what to do next.

Callable as upande_irrigation.api.today.fetch.
"""

import frappe
from frappe.utils import date_diff, flt, getdate, today

from upande_irrigation.api import balance as BA
from upande_irrigation.api import resources as RES
from upande_irrigation.api import runsheet as RS
from upande_irrigation.api import soil as SOIL

# Every block is listed, worst first. At 100 % of its irrigation allowance (RAW) a
# block is due now; from this share, or when the projection says within 2 days,
# it is due soon.
SOON_FROM = 0.8
SOON_DAYS = 2
# A meter, transfer or linked sensor silent for longer than this needs recording.
STALE_DAYS = 1
INTAKE = "Reservoir intake"


def _farms(farm):
	return [farm] if farm else RS._balance_farms()


def _run_status(farms, date):
	"""{block: [status of each of today's cycles on its shift]} and per-farm sheet info."""
	members = BA.shift_members()
	by_block, sheets = {}, {}
	for f in farms:
		sheet, rows = RS._sheet_rows(f, date)
		sheets[f] = {"name": sheet.name, "status": sheet.status} if sheet else None
		for r in rows:
			for b in members.get(r.get("shift"), []):
				by_block.setdefault(b, []).append(r.get("status") or "Planned")
	return by_block, sheets


def _summarise(statuses):
	if not statuses:
		return None
	n = len(statuses)
	done = sum(1 for s in statuses if s in ("Done", "Partial"))
	if done == n:
		return f"Done ({n})"
	running = sum(1 for s in statuses if s == "Running")
	if running:
		return f"Running · {done}/{n} done"
	if all(s == "Skipped" for s in statuses):
		return "Skipped"
	return f"Planned · {done}/{n} done"


def _last(doctype, pump, farm=None):
	"""Latest record date for a pump. Water Transfers saved before transfers named
	their pump count for their farm's intake, as api.resources does."""
	v = frappe.get_all(doctype, filters={"pump": pump, "docstatus": ["<", 2]}, pluck="date",
	                   order_by="date desc", limit=1)
	if farm and doctype == "Water Transfer":
		v += frappe.get_all(doctype, filters={"pump": ["is", "not set"], "farm": farm, "docstatus": ["<", 2]},
		                    pluck="date", order_by="date desc", limit=1)
	return max(getdate(x) for x in v) if v else None


def _recording(farms, now):
	"""Rows of things that should have been recorded and were not."""
	out = []
	for f in farms:
		if not frappe.db.exists("Weather Reading", {"farm": f, "date": now}):
			last = frappe.get_all("Weather Reading", filters={"farm": f}, pluck="date", order_by="date desc", limit=1)
			out.append({
				"what": f"Weather — {f}", "doctype": "Weather Reading",
				"last": str(last[0]) if last else None,
				"days_since": date_diff(now, last[0]) if last else None,
				"new": {"farm": f, "date": str(now)},
			})

	pumps = [p for p in RES._pumps(None) if p.is_active and p.farm in farms]
	for p in pumps:
		label = f"{p.label} ({p.farm})" if len(farms) > 1 else p.label
		checks = (
			[("Water Transfer", "Intake transfer")] if p.pump_role == INTAKE
			else [("Water Meter Reading", "Water meter"), ("Electricity Meter Reading", "Electricity meter")]
		)
		for dt, kind in checks:
			last = _last(dt, p.name, p.farm)
			gap = date_diff(now, last) if last else None
			if gap is None or gap > STALE_DAYS:
				new = {"pump": p.name, "farm": p.farm}
				if dt != "Water Transfer" and p.irrigation_section:
					new["irrigation_section"] = p.irrigation_section
				out.append({"what": f"{kind} — {label}", "doctype": dt, "last": str(last) if last else None,
				            "days_since": gap, "new": new})
	return out


@frappe.whitelist()
def fetch(farm=None):
	now = getdate(today())
	farms = _farms(farm)
	st = BA.state(farm) if farms else {}

	soil = SOIL._latest(list(st))
	runs, sheets = _run_status(farms, now)
	sensors = dict(frappe.get_all("Irrigation Block Profile", filters={"irrometer_sensor": ["is", "set"]},
	                              fields=["block", "irrometer_sensor"], as_list=True))

	due = []
	for b, s in st.items():
		raw = flt(s.get("raw_mm"))
		if not raw:
			continue
		ratio = flt(s.get("depletion_mm")) / raw
		r = soil.get(b)
		trig = s.get("trigger_day")
		trig = trig if isinstance(trig, int) else None
		state = "Due" if ratio >= 1 else "Soon" if ratio >= SOON_FROM or (trig is not None and trig <= SOON_DAYS) else "OK"
		due.append({
			"block": b, "label": s["label"], "farm": s["farm"], "section": s["section"],
			"deficit_mm": round(flt(s["depletion_mm"]), 1), "raw_mm": round(raw, 1),
			"pct_of_raw": round(100 * ratio), "state": state,
			"days_to_due": trig,
			"last_irrigated": s.get("last_irrigated"),
			"soil_30": r.d30 if r else None, "soil_date": str(r.date) if r else None,
			"soil_source": (r.source or "Manual") if r else None,
			"soil_at": str(r.at) if r and r.get("at") else None,
			"run_today": _summarise(runs.get(b)),
			"weather_estimated": s.get("weather_estimated"),
		})
	due.sort(key=lambda x: (-x["pct_of_raw"], x["label"]))

	recording = _recording(farms, now)
	for b, dev in sensors.items():
		if farm and st.get(b, {}).get("farm") not in (None, farm):
			continue
		r = soil.get(b)
		gap = date_diff(now, r.date) if r else None
		if gap is None or gap > STALE_DAYS:
			recording.append({"what": f"Soil sensor {dev} — {(st.get(b) or {}).get('label', b)}", "doctype": None,
			                  "last": str(r.date) if r else None, "days_since": gap, "block": b})

	weather = []
	for f in farms:
		w = frappe.db.get_value("Weather Reading", {"farm": f, "date": now},
		                        ["name", "rainfall_mm", "et_pan", "et_crop", "maximum_temperature", "minimum_temperature"],
		                        as_dict=True)
		weather.append({"farm": f, **(w or {}), "recorded": bool(w)})

	try:
		res = RES.fetch(days=7, farm=farm)
		t = res["totals"]
		water = {"intake_m3": t["inflow_m3"], "used_m3": t["section_m3"],
		         "ratio": round(t["section_m3"] / t["inflow_m3"], 2) if t["inflow_m3"] else None,
		         "from": res["meta"]["start_date"], "to": res["meta"]["end_date"]}
	except Exception:
		frappe.log_error(title="Upande Irrigation today — water totals failed")
		water = None

	fresh_soil = sum(1 for b in st if soil.get(b) and date_diff(now, soil[b].date) <= SOIL.STALE_DAYS)
	return {
		"date": str(now),
		"farms": farms,
		"numbers": {
			"due_now": sum(1 for d in due if d["state"] == "Due"),
			"due_soon": sum(1 for d in due if d["state"] == "Soon"),
			"blocks": len(st),
			"soil_fresh": fresh_soil,
		},
		"weather": weather,
		"water": water,
		"due": due,
		"recording": recording,
		"run_sheets": sheets,
	}
