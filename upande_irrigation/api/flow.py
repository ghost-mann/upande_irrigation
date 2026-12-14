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
		"source": "Manual",
	})
	wr.flags.ignore_permissions = True
	wr.save()
	frappe.db.commit()
	return {"ok": True, "name": row.name, "status": row.status, "weather_reading": wr.name}


def _hour(v):
	"""'13:30' or 13.5 -> 13.5 (decimal hour of day, as Water Transfer stores it)."""
	if v in (None, ""):
		return None
	if isinstance(v, str) and ":" in v:
		h, m = v.split(":")[:2]
		return round(int(h) + int(m) / 60, 4)
	return frappe.utils.flt(v)


@frappe.whitelist(methods=["POST"])
def log_meter(pump, water=None, electricity=None, date=None):
	"""A section pump's water and/or electricity meter, read now (or at `date`).
	The previous reading, meter factor, section and farm all come from the pump."""
	_require_control()
	when = frappe.utils.get_datetime(date) if date else frappe.utils.now_datetime()
	out = {}
	for doctype, value in (("Water Meter Reading", water), ("Electricity Meter Reading", electricity)):
		if value in (None, ""):
			continue
		doc = frappe.get_doc({"doctype": doctype, "pump": pump, "date": when, "new_reading": frappe.utils.flt(value)})
		doc.flags.ignore_permissions = True
		doc.insert()
		doc.submit()
		out[doctype] = {"name": doc.name, "units": doc.units_used, "flag": doc.flag}
	if not out:
		frappe.throw("Enter the water meter or the electricity meter reading.")
	frappe.db.commit()
	return out


@frappe.whitelist(methods=["POST"])
def log_transfer(pump, start_time, stop_time, water_stop=None, elec_stop=None, water_start=None, elec_start=None, date=None):
	"""A main-pump run, river → reservoir. Start readings default to the last
	transfer's stop readings; hours, m³ and kWh are worked out by Water Transfer."""
	_require_control()
	farm = frappe.db.get_value("Irrigation Pump Profile", pump, "farm")
	doc = frappe.get_doc({
		"doctype": "Water Transfer", "pump": pump, "farm": farm, "date": date or frappe.utils.today(),
		"start_time": _hour(start_time), "stop_time": _hour(stop_time),
		"water_meter_reading_start": frappe.utils.flt(water_start) if water_start not in (None, "") else None,
		"water_meter_reading_stop": frappe.utils.flt(water_stop) if water_stop not in (None, "") else None,
		"electricity_meter_reading_start": frappe.utils.flt(elec_start) if elec_start not in (None, "") else None,
		"electricity_meter_reading_stop": frappe.utils.flt(elec_stop) if elec_stop not in (None, "") else None,
	})
	doc.flags.ignore_permissions = True
	doc.insert()
	doc.submit()
	frappe.db.commit()
	return {"name": doc.name, "water_used": doc.water_used, "electricity_used": doc.electricity_used,
	        "total_hours": str(doc.total_hours), "flag": doc.flag}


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


def _recent_tension(blocks):
	"""{block: [rows newest first]} — at most TREND_LEN read rows per block, cut in SQL
	(the table only grows). A 0 at 1 ft is an unread NOT NULL Float, not a reading."""
	if not blocks:
		return {}
	rows = frappe.db.sql(
		"""SELECT irrigation_block, date, irrometer_1ft_reading, irrometer_2ft_reading, status, parent, name FROM (
		     SELECT ir.*, ROW_NUMBER() OVER (PARTITION BY irrigation_block ORDER BY date DESC, creation DESC) AS rn
		     FROM `tabIrrometer Reading` ir
		     WHERE irrigation_block IN %(blocks)s AND IFNULL(irrometer_1ft_reading, 0) > 0) x
		   WHERE rn <= %(n)s ORDER BY irrigation_block, rn""",
		{"blocks": tuple(blocks), "n": TREND_LEN}, as_dict=True)
	out = {}
	for r in rows:
		out.setdefault(r.irrigation_block, []).append(r)
	return out


def _latest_balance(blocks):
	"""{block: newest Irrigation Block Balance row}, picked in SQL."""
	if not blocks:
		return {}
	rows = frappe.db.sql(
		"""SELECT b.name, b.block, b.date, b.depletion_mm, b.raw_mm FROM `tabIrrigation Block Balance` b
		   JOIN (SELECT block, MAX(date) AS d FROM `tabIrrigation Block Balance` WHERE block IN %(blocks)s GROUP BY block) m
		     ON m.block = b.block AND m.d = b.date""", {"blocks": tuple(blocks)}, as_dict=True)
	return {r.block: r for r in rows}


def _default_farm():
	"""With no farm chosen, the farm with the most active block profiles."""
	rows = frappe.db.sql("""SELECT farm, COUNT(*) n FROM `tabIrrigation Block Profile`
	                        WHERE is_active = 1 AND IFNULL(farm, '') != '' GROUP BY farm ORDER BY n DESC, farm ASC LIMIT 1""")
	return rows[0][0] if rows else None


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
	farm = farm or _default_farm()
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
	# a section pump with no Run Window rows runs in the default window, as the run sheet plans it
	from upande_irrigation.api import runsheet as RS
	default_rows = None
	for p in pumps:
		if p.pump_role != INTAKE and p.irrigation_section and not win_rows.get(p.name):
			default_rows = default_rows or RS._default_window(RS._settings())
			win_rows[p.name] = default_rows
	windows = {p.name: R.windows_for_date(today, win_rows.get(p.name, []), p.rest_dates) for p in pumps}
	section_pump = {p.irrigation_section: p for p in pumps if p.pump_role != INTAKE and p.irrigation_section}
	intake = next((p for p in pumps if p.pump_role == INTAKE), None)
	# a window opened yesterday may run past midnight into now
	carried = {p.name: [w for w in R.windows_for_date(today - datetime.timedelta(days=1), win_rows.get(p.name, []), p.rest_dates) if w[1] > now]
	           for p in pumps}
	if intake:
		live = any(a <= now <= b for a, b in windows[intake.name] + carried[intake.name])
		out["intake"] = _pump(intake, live, windows[intake.name])

	# today's runs, mapped to blocks through the shift mapping
	runs = frappe.db.sql(
		"""SELECT r.shift, r.section, r.status, r.planned_start, r.planned_end, rs.date AS sheet_date
		   FROM `tabIrrigation Run` r JOIN `tabIrrigation Run Sheet` rs ON rs.name = r.parent
		   WHERE r.parenttype = 'Irrigation Run Sheet' AND rs.farm = %s AND rs.date BETWEEN %s AND %s
		   ORDER BY r.planned_start""", (farm, today - datetime.timedelta(days=1), today), as_dict=True)
	members = {}
	for r in frappe.get_all("Irrigation Shift Block", filters={"parenttype": "Irrigation Scheduler", "is_active": 1,
	                        "block": ["in", blocks or [""]]}, fields=["shift", "block"], limit_page_length=0):
		members.setdefault(r.shift, []).append(r.block)
	runs_of, live_sections = {}, set()
	for r in runs:
		live = bool(_run_live(r, now))
		if live:
			live_sections.add(r.section)
		elif r.sheet_date != today:
			continue  # yesterday's sheet only matters for a cycle still running past midnight
		row = {"shift": r.shift, "start": str(r.planned_start or ""), "end": str(r.planned_end or ""), "status": r.status, "live": live}
		for b in members.get(r.shift, []):
			runs_of.setdefault(b, []).append(row)

	# tensiometers: newest first per block, last TREND_LEN rows
	tension = _recent_tension(blocks)
	balance = _latest_balance(blocks)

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
	out["reservoir"] = _reservoir(farm, farms, sections)
	out["records"] = _records(farm, sections, out["valves"], balance, tension)
	return out


# ── reservoir inflow ────────────────────────────────────────────────────────

def _wt_by_day(farm, farms):
	rows = frappe.db.sql(
		"""SELECT date, SUM(water_used) AS m3 FROM `tabWater Transfer`
		   WHERE docstatus < 2 AND (farm = %(farm)s OR (%(single)s AND IFNULL(farm, '') = ''))
		   GROUP BY date ORDER BY date DESC LIMIT 1""",
		{"farm": farm, "single": 1 if farms == [farm] else 0}, as_dict=True)
	return rows[0] if rows else None


def _rpr_by_day(farm):
	rows = frappe.db.sql(
		"""SELECT date, SUM(volume_of_water_used_m3) AS m3 FROM `tabReservoir Pumping Record`
		   WHERE docstatus < 2 AND farm = %s GROUP BY date ORDER BY date DESC LIMIT 1""", farm, as_dict=True)
	return rows[0] if rows else None


def _reservoir(farm, farms, sections):
	"""The day's inflow: Water Transfer, else Reservoir Pumping Record — never both,
	they record the same water. With nothing today, the most recent day either has."""
	wt, rpr = _wt_by_day(farm, farms), _rpr_by_day(farm)
	pick = None
	if wt and (not rpr or wt.date >= rpr.date):
		pick = (wt, "Water Transfer")
	elif rpr:
		pick = (rpr, "Reservoir Pumping Record")
	draw = sum(s["pump"]["flow"] for s in sections if s["source"] == "Reservoir" and s["pump"]["running"])
	return {
		"inflow_m3": float(pick[0].m3 or 0) if pick else None,
		"inflow_source": pick[1] if pick else None,
		"inflow_date": str(pick[0].date) if pick else None,
		"draw_m3_hr": round(draw, 2),
	}


# ── linked records: the latest row per doctype per node ─────────────────────

def _n(v, places=0):
	return f"{frappe.utils.flt(v, places):,.{places}f}"


def _latest(doctype, key, filters, fields, order_by, summary, date_field="date"):
	"""{key value: Rec} — the newest row per key. One query for the doctype; with no
	key only the newest row is read, with a key only rows on each key's newest
	date (the tables only grow, and this runs on every 30 s poll)."""
	out = {}
	if key:
		newest = {}
		for r in frappe.db.sql(f"""SELECT `{key}` AS k, MAX(`{date_field}`) AS d FROM `tab{doctype}` WHERE {_where(filters)} GROUP BY `{key}`""",
		                       as_dict=True):
			newest[r.k] = r.d
		if not newest:
			return out
		filters = [*_as_list(filters), [date_field, "in", list({d for d in newest.values()})]]
	rows = frappe.get_all(doctype, filters=filters, fields=["name", *fields], order_by=order_by, limit_page_length=0 if key else 1)
	for r in rows:
		k = r.get(key) if key else "_"
		if k in out:
			continue
		out[k] = {"name": r.name, "date": str(r.get(date_field) or "")[:16], "summary": summary(r)}
	return out


def _as_list(filters):
	return [[k, *(v if isinstance(v, list) else ["=", v])] for k, v in filters.items()] if isinstance(filters, dict) else list(filters)


def _lit(v):
	return str(int(v)) if isinstance(v, bool | int) else repr(float(v)) if isinstance(v, float) else frappe.db.escape(str(v))


def _where(filters):
	"""SQL for the simple dict filters _records uses: value, ["in", list] or [op, value]."""
	parts = []
	for field, op, val in _as_list(filters):
		if op == "in":
			parts.append(f"`{field}` IN ({', '.join(_lit(v) for v in (val or ['']))})")
		else:
			assert op in ("=", "<", ">", "<=", ">=", "!="), op
			parts.append(f"`{field}` {op} {_lit(val)}")
	return " AND ".join(parts) or "1=1"


def _records(farm, sections, valves, balance=None, tension=None):
	secs = [s["name"] for s in sections] or [""]
	blocks = [b["name"] for s in sections for b in s["blocks"]] or [""]
	vnames = list(valves) or [""]
	farm_recs = {}
	wt = _latest("Water Transfer", None, {"farm": farm, "docstatus": ["<", 2]}, ["date", "water_used", "electricity_used"], "date desc, creation desc",
	             lambda r: f"{_n(r.water_used)} m³ · {_n(r.electricity_used)} kWh")
	rp = _latest("Reservoir Pumping Record", None, {"farm": farm, "docstatus": ["<", 2]}, ["date", "volume_of_water_used_m3", "total_hours"], "date desc, creation desc",
	             lambda r: f"{_n(r.volume_of_water_used_m3)} m³ in · {_n(r.total_hours, 1)} h")
	wr = _latest("Weather Reading", None, {"farm": farm}, ["date", "rainfall_mm", "pan_depth_mm"], "date desc",
	             lambda r: f"rain {_n(r.rainfall_mm, 1)} mm · pan {_n(r.pan_depth_mm, 1)} mm")
	rs = _latest("Irrigation Run Sheet", None, {"farm": farm}, ["date", "status", "summary"], "date desc",
	             lambda r: f"{r.status or 'Draft'}" + (f" · {r.summary.splitlines()[0][:60]}" if r.summary else ""))
	sr = _latest("Irrigation Scheduler Run", None, {}, ["run_started_at", "status", "triggered_by"], "creation desc",
	             lambda r: f"{r.status} · {r.triggered_by or ''}".strip(" ·"), date_field="run_started_at")
	for dt, rec in (("Reservoir Pumping Record", rp), ("Water Transfer", wt), ("Weather Reading", wr),
	                ("Irrigation Run Sheet", rs), ("Irrigation Scheduler Run", sr)):
		if rec:
			farm_recs[dt] = rec["_"]

	section_recs = {s: {} for s in secs if s}
	for dt, rec in (
		("Water Meter Reading", _latest("Water Meter Reading", "irrigation_section", {"irrigation_section": ["in", secs], "docstatus": ["<", 2]},
		                                ["irrigation_section", "date", "units_used"], "date desc, creation desc", lambda r: f"{_n(r.units_used)} m³ since last")),
		("Electricity Meter Reading", _latest("Electricity Meter Reading", "irrigation_section", {"irrigation_section": ["in", secs], "docstatus": ["<", 2]},
		                                      ["irrigation_section", "date", "units_used"], "date desc, creation desc", lambda r: f"{_n(r.units_used)} kWh since last")),
		("Irrigation Pump Profile", _latest("Irrigation Pump Profile", "irrigation_section", {"farm": farm, "irrigation_section": ["in", secs]},
		                                    ["irrigation_section", "modified", "pump_flow_rate_m3_per_hr", "water_target_m3_per_week"], "modified desc",
		                                    lambda r: f"{_n(r.pump_flow_rate_m3_per_hr)} m³/h · target {_n(r.water_target_m3_per_week)} m³/wk", date_field="modified")),
	):
		for k, v in rec.items():
			section_recs.setdefault(k, {})[dt] = v

	block_recs = {b: {} for b in blocks if b}
	for dt, rec in (
		("Irrigation Block Balance", {b: {"name": r.name, "date": str(r.date), "summary": f"depletion {_n(r.depletion_mm, 1)} of {_n(r.raw_mm, 1)} mm"}
		                              for b, r in (balance if balance is not None else _latest_balance(blocks)).items()}),
		("Irrometer Reading", {b: {"name": rs[0].name, "date": str(rs[0].date),
		                           "summary": f"30 cm {_n(rs[0].irrometer_1ft_reading)} cb · 60 cm {_n(rs[0].irrometer_2ft_reading)} cb"}
		                       for b, rs in (tension if tension is not None else _recent_tension(blocks)).items() if rs}),
		("Irrigation Block Profile", _latest("Irrigation Block Profile", "block", {"block": ["in", blocks]}, ["block", "modified", "soil_texture", "raw_mm"],
		                                     "modified desc", lambda r: f"{r.soil_texture or 'default soil'} · RAW {_n(r.raw_mm, 1)} mm", date_field="modified")),
		("Valve Event", _latest("Valve Event", "block", {"block": ["in", blocks]}, ["block", "at", "to_state", "source"], "at desc",
		                        lambda r: f"{r.to_state} · {r.source}", date_field="at")),
	):
		for k, v in rec.items():
			block_recs.setdefault(k, {})[dt] = v

	valve_recs = {v: {} for v in vnames if v}
	for dt, rec in (
		("Valve Event", _latest("Valve Event", "valve", {"valve": ["in", vnames]}, ["valve", "at", "to_state", "source"], "at desc",
		                        lambda r: f"{r.to_state} · {r.source}", date_field="at")),
		("Tank And Valve", _latest("Tank And Valve", "name", {"name": ["in", vnames]}, ["manual_state", "modified"], "modified desc",
		                           lambda r: f"{r.manual_state or 'Auto'}", date_field="modified")),
	):
		for k, v in rec.items():
			valve_recs.setdefault(k, {})[dt] = v

	return {"farm": farm_recs, "section": section_recs, "block": block_recs, "valve": valve_recs}
