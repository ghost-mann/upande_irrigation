"""Water Flow view — the farm as one isometric map, and the writes it offers.

Who may act: anyone who may override a valve (write on Tank And Valve). The same
check gates switching a pump and logging a tensiometer reading, and both save with
ignore_permissions so an operator can switch a pump without being able to edit
its flow, run windows or rest dates.
"""

import datetime
import re

import frappe

PUMP_STATES = ("Auto", "Forced On", "Forced Off")
DRY_ABOVE_CB = 40  # 30 cm reading above this is logged as Dry; same irrigation point the view draws


def can_control():
	return bool(frappe.has_permission("Tank And Valve", "write"))


def _require_control():
	if not can_control():
		raise frappe.PermissionError("Not permitted to switch pumps or valves.")


@frappe.whitelist(methods=["POST"])
def set_pump_override(pump_profile, state):
	"""Operator override of a pump: Auto / Forced On / Forced Off. State only — no
	event log and no effect on the water balance."""
	if state not in PUMP_STATES:
		frappe.throw(f"`state` must be one of {', '.join(PUMP_STATES)}. Got: {state!r}")
	_require_control()
	if not frappe.db.exists("Irrigation Pump Profile", pump_profile):
		frappe.throw(f"No Irrigation Pump Profile {pump_profile!r}.")
	now, user = frappe.utils.now_datetime(), frappe.session.user
	frappe.db.set_value("Irrigation Pump Profile", pump_profile,
	                    {"manual_state": state, "manual_state_set_at": now, "manual_state_set_by": user})
	frappe.db.commit()
	return {"ok": True, "pump_profile": pump_profile, "manual_state": state, "set_by": user, "set_at": str(now)}


@frappe.whitelist(methods=["POST"])
def log_irrometer(block, d30, d60=None, date=None):
	"""Record a tensiometer reading: 30 cm → irrometer_1ft_reading, 60 cm → 2ft.

	Irrometer Reading is a child of the farm's daily Weather Reading, so the row is
	added to that day's reading. With no Weather Reading for the day the call is
	refused: an empty one would read as zero rain and zero pan (Float is NOT NULL)
	and skew the water balance."""
	_require_control()
	d30 = frappe.utils.flt(d30)
	if d30 <= 0:
		frappe.throw("Enter the 30 cm reading in centibars (greater than 0).")
	date = frappe.utils.getdate(date or frappe.utils.today())
	farm = frappe.db.get_value("Warehouse", block, "custom_farm")
	parent = frappe.db.get_value("Weather Reading", {"farm": farm, "date": date}, "name")
	if not parent:
		frappe.throw(f"There is no Weather Reading for {farm} on {frappe.utils.formatdate(date)}. Log the day's weather first, then the tensiometer.")
	wr = frappe.get_doc("Weather Reading", parent)
	row = wr.append("irrometer_reading", {
		"date": date,
		"irrigation_block": block,
		"irrometer_1ft_reading": d30,
		"irrometer_2ft_reading": frappe.utils.flt(d60) if d60 not in (None, "") else 0,
		"status": "Dry" if d30 > DRY_ABOVE_CB else "Wet",
	})
	wr.flags.ignore_permissions = True
	wr.save()
	frappe.db.commit()
	return {"ok": True, "name": row.name, "status": row.status, "weather_reading": wr.name}


# ── read: topology + live state ─────────────────────────────────────────────

INTAKE = "Reservoir intake"
TREND_LEN = 7
RUNNING_GRACE_HOURS = 6  # a cycle left Running counts until 6 h past its end, as in valves.list_states


def _strip_abbr(name):
	return re.sub(r" - [A-Z0-9]{1,6}$", "", str(name or "")).strip()


def _section_label(name):
	"""'23HA_SECTION - KL' → '23 ha'; 'Endebess - KL' → 'Endebess'."""
	base = _strip_abbr(name).replace("_SECTION", "").strip()
	m = re.search(r"(\d+(?:\.\d+)?)\s*HA$", base, re.I)
	return f"{m.group(1)} ha" if m else base


def _block_label(name):
	"""(group, label): 'MIMA BLK 9 - KL' → ('MIMA', 'BLK 9'); 'BLOCK BLK 1 - KL' → ('', 'BLK 1')."""
	base = _strip_abbr(name)
	m = re.match(r"^(.*?)\s*\bBLK\s+(.+)$", base, re.I)
	if not m:
		return "", base
	prefix = m.group(1).strip()
	label = f"BLK {m.group(2).strip()}"
	if not prefix or prefix.upper() == "BLOCK":
		return "", label
	return prefix, label


def _natural(s):
	return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s or "")]


def _hhmm(dt):
	return dt.strftime("%H:%M")


def _farms():
	return sorted(set(frappe.get_all("Irrigation Block Profile", filters={"is_active": 1, "farm": ["is", "set"]}, pluck="farm")))


def _run_live(r, now):
	start, end = frappe.utils.get_datetime(r.planned_start), frappe.utils.get_datetime(r.planned_end)
	if r.status == "Running" and end and end >= now - datetime.timedelta(hours=RUNNING_GRACE_HOURS):
		return True
	return r.status in ("Planned", "Running") and start and end and start <= now <= end


def _pump(p, scheduled, windows):
	manual = (p.get("manual_state") if p else None) or "Auto"
	running = {"Forced On": True, "Forced Off": False}.get(manual, bool(scheduled))
	return {
		"profile": p.name if p else None,
		"label": (p.pump_name or p.name) if p else "no Pump Profile",
		"flow": float(p.pump_flow_rate_m3_per_hr or 0) if p else 0.0,
		"source": (p.water_source or "Reservoir") if p else "Reservoir",
		"scheduled": bool(scheduled),
		"manual_state": manual,
		"running": running,
		"windows_today": [[_hhmm(a), _hhmm(b)] for a, b in windows],
	}


@frappe.whitelist()
def fetch(farm=None):
	"""The farm as the Water flow map draws it — see the design doc for the shape."""
	from upande_irrigation.api import valves as V
	from upande_irrigation.engine import runsheet as R

	if not frappe.has_permission("Tank And Valve", "read"):
		raise frappe.PermissionError("Not permitted to view irrigation valves.")
	farms = _farms()
	farm = farm or (farms[0] if farms else None)
	now = frappe.utils.now_datetime()
	today = now.date()
	out = {"farm": farm, "farms": farms, "now": str(now), "can_control": can_control(),
	       "intake": None, "sections": [], "valves": {}}
	if not farm:
		return out

	profiles = frappe.get_all("Irrigation Block Profile", filters={"farm": farm, "is_active": 1},
	                          fields=["block", "section", "area_ha"], limit_page_length=0)
	blocks = [p.block for p in profiles]

	# pumps
	pumps = frappe.get_all("Irrigation Pump Profile", filters={"farm": farm},
	                       fields=["name", "pump_name", "pump_role", "water_source", "irrigation_section",
	                               "pump_flow_rate_m3_per_hr", "rest_dates", "manual_state"], limit_page_length=0)
	win_rows = {}
	for w in frappe.get_all("Irrigation Run Window", filters={"parenttype": "Irrigation Pump Profile",
	                        "parent": ["in", [p.name for p in pumps] or [""]]},
	                        fields=["parent", "day", "start_time", "end_time"], order_by="idx asc", limit_page_length=0):
		win_rows.setdefault(w.parent, []).append(w)
	windows = {p.name: R.windows_for_date(today, win_rows.get(p.name, []), p.rest_dates) for p in pumps}
	section_pump = {p.irrigation_section: p for p in pumps if p.pump_role != INTAKE and p.irrigation_section}
	intake = next((p for p in pumps if p.pump_role == INTAKE), None)
	if intake:
		out["intake"] = _pump(intake, any(a <= now <= b for a, b in windows[intake.name]), windows[intake.name])

	# today's runs, mapped to blocks through the shift mapping
	runs = frappe.db.sql(
		"""SELECT r.shift, r.section, r.status, r.planned_start, r.planned_end
		   FROM `tabIrrigation Run` r JOIN `tabIrrigation Run Sheet` rs ON rs.name = r.parent
		   WHERE r.parenttype = 'Irrigation Run Sheet' AND rs.farm = %s AND rs.date = %s
		   ORDER BY r.planned_start""", (farm, today), as_dict=True)
	members = {}
	for r in frappe.get_all("Irrigation Shift Block", filters={"parenttype": "Irrigation Scheduler", "is_active": 1,
	                        "block": ["in", blocks or [""]]}, fields=["shift", "block"], limit_page_length=0):
		members.setdefault(r.shift, []).append(r.block)
	runs_of, live_sections = {}, set()
	for r in runs:
		live = bool(_run_live(r, now))
		if live:
			live_sections.add(r.section)
		row = {"shift": r.shift, "start": str(r.planned_start or ""), "end": str(r.planned_end or ""), "status": r.status, "live": live}
		for b in members.get(r.shift, []):
			runs_of.setdefault(b, []).append(row)

	# tensiometers: newest first per block, last TREND_LEN rows
	tension = {}
	for r in frappe.get_all("Irrometer Reading", filters={"irrigation_block": ["in", blocks or [""]]},
	                        fields=["irrigation_block", "date", "irrometer_1ft_reading", "irrometer_2ft_reading", "status"],
	                        order_by="date desc, creation desc", limit_page_length=0):
		if float(r.irrometer_1ft_reading or 0) <= 0:  # NOT NULL Float: 0 means not read
			continue
		lst = tension.setdefault(r.irrigation_block, [])
		if len(lst) < TREND_LEN:
			lst.append(r)

	# balance: latest row per block
	balance = {}
	for r in frappe.get_all("Irrigation Block Balance", filters={"block": ["in", blocks or [""]]},
	                        fields=["block", "date", "depletion_mm", "raw_mm"], order_by="date desc", limit_page_length=0):
		balance.setdefault(r.block, r)

	# valves
	vstate = V.list_states(farm)
	valves_of = {}
	for v in vstate["valves"]:
		out["valves"][v["name"]] = {k: v.get(k) for k in ("asset_label", "block", "effective_state", "manual_state", "override_active",
		                                                  "schedule_state", "schedule_ends_at", "next_scheduled_at")}
		out["valves"][v["name"]]["label"] = v.get("asset_label") or v["name"]
		if v.get("block"):
			valves_of.setdefault(v["block"], []).append(v["name"])

	# sections
	by_section = {}
	for p in profiles:
		by_section.setdefault(p.section or "", []).append(p)
	sections = []
	for name, plist in by_section.items():
		sp = section_pump.get(name)
		pump = _pump(sp, name in live_sections, windows.get(sp.name, []) if sp else [])
		source = "River" if pump["source"] == "River direct" else "Reservoir"
		blist = []
		for p in sorted(plist, key=lambda p: _natural(p.block)):
			group, label = _block_label(p.block)
			t = tension.get(p.block)
			bal = balance.get(p.block)
			mine = valves_of.get(p.block, [])
			blist.append({
				"name": p.block, "label": label, "group": group, "area_ha": float(p.area_ha or 0), "valves": mine,
				"tension": {"d30": t[0].irrometer_1ft_reading, "d60": t[0].irrometer_2ft_reading or None, "date": str(t[0].date),
				            "status": t[0].status, "trend": [x.irrometer_1ft_reading for x in reversed(t)]} if t else None,
				"balance": {"depletion_mm": bal.depletion_mm, "raw_mm": bal.raw_mm, "date": str(bal.date)} if bal else None,
				"runs": runs_of.get(p.block, []),
				"irrigating": pump["running"] and any(out["valves"][v]["effective_state"] == "ON" for v in mine),
			})
		sections.append({"name": name, "label": _section_label(name), "source": source,
		                 "area_ha": round(sum(b["area_ha"] for b in blist), 2), "pump": pump, "blocks": blist})
	sections.sort(key=lambda s: (s["source"] != "River", _natural(s["label"])))
	out["sections"] = sections
	return out
