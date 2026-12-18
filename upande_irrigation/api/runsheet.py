"""The daily Irrigation Run Sheet — generation, operator status, and the views.

generate(farm, date):
  1. keep every row the operator has already acted on (Running, Done, Partial,
     Skipped) and never re-plan a shift that has one;
  2. per section, today's hours come from the section's week plan
     (weekplan.today_requests: the week's hours less what already ran this week
     and less the preview's cycles on later days) — plan_from_week. A section
     with no plan gets no rows; a Draft plan is used and the sheet says so;
  3. per section, place those cycles on the section pump's lanes inside that
     day's run windows (engine/weekly.place); kept cycles keep their lane time;
  4. the water balance is only a check: balance_flags writes a disagreement onto
     the plan's rows and never changes the hours. A balance failure is logged and
     the sheet is still written.

A section whose pump has no Irrigation Pump Profile uses the settings' default run
window as its own queue, "<section> pump". Every row carries the reason.
"""

import datetime

import frappe

from upande_irrigation.api import balance as BA
from upande_irrigation.engine import runsheet as R

KEEP = ("Running", "Done", "Partial", "Skipped")
USES_PUMP = ("Planned", "Running", "Done", "Partial")
COUNTED = ("Running", "Done", "Partial")
INTAKE = "Reservoir intake"
FULL_REBUILD_GAP_DAYS = 14
NO_SHIFTS = "no shifts set up"
NOT_APPROVED = "plan not approved — computed figures used"
NO_SECTION = "shifts with no section (set Section on the shift rows) — not planned"
DUE_FLAG = "blocks are due by the water balance but the plan gives no hours"
WET_FLAG = "blocks are wet by the water balance (<50 % of RAW)"
WET_FRACTION = 0.5
BALANCE_SAVEPOINT = "irr_balance_check"
PASSED = "today's run window has already passed"


def _settings():
	s = frappe.get_cached_doc("Irrigation Settings")
	f = lambda v, d: float(v) if v not in (None, "") else d  # noqa: E731
	return {
		"min_run_hours": f(s.get("min_run_hours"), 0.5),
		"max_run_hours_per_day": f(s.get("max_run_hours_per_day"), 12.0),
		"irrigate_ahead_days": int(s.get("irrigate_ahead_days") or 0),
		"auto_cycle_threshold_hrs": f(s.get("auto_cycle_threshold_hrs"), 5.0),
		"cycles_when_below_threshold": int(s.get("cycles_when_below_threshold") or 1),
		"cycles_when_above_threshold": int(s.get("cycles_when_above_threshold") or 2),
		"cycle_rest_hours": f(s.get("cycle_rest_hours"), 2.0),
		"default_window_start": s.get("default_window_start") or "06:00:00",
		"default_window_end": s.get("default_window_end") or "18:00:00",
	}


def _pump_profiles(farm):
	for p in frappe.get_all("Irrigation Pump Profile", filters={"farm": farm},
	                        fields=["name", "pump_name", "pump_role", "water_source", "irrigation_section",
	                                "pump_flow_rate_m3_per_hr", "rest_dates"]):
		p.windows = frappe.get_all("Irrigation Run Window", filters={"parent": p.name, "parenttype": "Irrigation Pump Profile"},
		                           fields=["day", "start_time", "end_time"], order_by="idx asc")
		yield p


def pumps(farm):
	"""{section warehouse: {pump, flow, windows(rows), rest_dates, source}} from the
	farm's section pumps. A blank role is a section pump; a blank source, Reservoir.
	A profile with no pump name is "<section> pump", like a section with no profile.
	A profile with no Run Window rows runs in the default window (default_window
	True), like a section with no profile: no rows never means "never runs"."""
	out, cfg = {}, None
	for p in _pump_profiles(farm):
		if p.pump_role == INTAKE or not p.irrigation_section:
			continue
		windows = p.windows
		if not windows:
			cfg = cfg or _settings()
			windows = _default_window(cfg)
		out[p.irrigation_section] = {"pump": section_pump(p.irrigation_section, p.pump_name), "flow": float(p.pump_flow_rate_m3_per_hr or 0),
		                             "windows": windows, "default_window": not p.windows, "rest_dates": p.rest_dates or "",
		                             "source": p.water_source or "Reservoir"}
	return out


def section_pump(section, pump_name=None):
	"""The pump key a section's cycles queue on: its profile's pump name, else
	"<section> pump" — one queue per section, never shared between sections."""
	return pump_name or f"{section} pump"


def intake(farm):
	"""The farm's Reservoir intake {pump, flow, windows, rest_dates}, or None."""
	for p in _pump_profiles(farm):
		if p.pump_role == INTAKE:
			return {"pump": p.pump_name or p.name, "flow": float(p.pump_flow_rate_m3_per_hr or 0),
			        "windows": p.windows, "rest_dates": p.rest_dates or ""}
	return None


def _ensure_balance(farm, date):
	"""Balance up to the day before `date` — never past yesterday, so planning a
	future date does not store balance rows for days that have not happened: a short
	partial rebuild when the stored state is there, else a full one from the origin."""
	yesterday = min(frappe.utils.getdate(frappe.utils.add_days(date, -1)), frappe.utils.getdate(frappe.utils.add_days(frappe.utils.getdate(), -1)))
	start = frappe.utils.add_days(date, -FULL_REBUILD_GAP_DAYS)
	have = frappe.db.count("Irrigation Block Balance", {"farm": farm, "date": frappe.utils.add_days(start, -1)})
	if have and frappe.utils.getdate(start) > BA.balance_start():
		BA.rebuild(farm=farm, start=start, end=yesterday)
	else:
		BA.rebuild(farm=farm, end=yesterday)


def plan(farm, date, skip_shifts=()):
	"""What the water balance alone would ask for (farm, date), without saving
	anything. The sheet's hours come from the week plan; this is only the check
	balance_flags compares against.

	Shifts are sized most urgent first. A block that belongs to two shifts (ten
	Lokitela blocks do) is credited with the water the first shift will give it,
	so the second is not sized to refill the same block again."""
	st = BA.state(farm, as_of=date)
	members = BA.shift_members()
	cfg = _settings()
	pump_of = pumps(farm)
	requests, windows = {}, {}
	depletion = {b: dict(v) for b, v in st.items()}
	first = []
	for shift, blocks in members.items():
		if shift in skip_shifts:
			continue
		mine = [st[b] for b in blocks if b in st]
		if mine:
			first.append((R.shift_need(mine, cfg)["urgency"], shift, blocks))
	for _u, shift, blocks in sorted(first, key=lambda x: (-x[0], x[1])):
		mine = [depletion[b] for b in blocks if b in depletion]
		need = R.shift_need(mine, cfg)
		if not need["kind"]:
			continue
		for m in mine:
			# This run refills its blocks; a later shift sharing one sees it full.
			m["depletion_mm"] = max(0.0, m["depletion_mm"] - need["hours"] * float(m["rate_mm_hr"] or 0) * float(m["application_efficiency"] or 0.9))
		section = mine[0]["section"]
		prof = pump_of.get(section)
		reasons = list(need["reasons"])
		if prof:
			pump = prof["pump"]
			windows[pump] = R.windows_for_date(date, prof["windows"], prof["rest_dates"])
			if prof.get("default_window"):
				reasons.append(NO_PUMP_WINDOW)
			flow = sum(float(m.get("block_flow_m3_hr") or 0) for m in mine)
			if prof["flow"] and flow > prof["flow"]:
				reasons.append(f"shift emitter flow {flow:.0f} m³/h exceeds the pump's {prof['flow']:.0f} m³/h")
		else:
			pump = section_pump(section)
			windows[pump] = R.windows_for_date(date, _default_window(cfg))
			reasons.append("no Pump Profile for this section — default run window")
		if any(m["stale_weather"] for m in mine):
			reasons.append("weather is estimated — no reading for 3+ days")
		defaulted = sorted({f for m in mine for f in m["using_defaults"] if f in ("soil_texture", "planting_year", "emitter_flow_lph")})
		if defaulted:
			reasons.append("using farm defaults for " + ", ".join(d.replace("_", " ") for d in defaulted))
		requests.setdefault(pump, []).append({"shift": shift, "section": section, "hours": need["hours"],
		                                      "net_mm": need["net_mm"], "urgency": need["urgency"],
		                                      "kind": need["kind"], "reasons": reasons})
	return requests, windows, cfg


def shift_flows(st, members, pump_of):
	"""{shift: m³/h} — its blocks' emitter flow, capped at its pump's flow: water
	cannot leave the reservoir faster than the section pump moves it."""
	out = {}
	for shift, blocks in members.items():
		mine = [st[b] for b in blocks if b in st]
		if not mine:
			continue
		flow = sum(float(m.get("block_flow_m3_hr") or 0) for m in mine)
		prof = pump_of.get(mine[0]["section"])
		if prof and prof["flow"]:
			flow = min(flow, prof["flow"])
		out[shift] = flow
	return out


def supply_check(farm, date, runs):
	"""engine.reservoir_check for the farm's sheet rows on `date`. An intake with no
	run windows or no flow is a profile still being filled in, not a dry river:
	the supply is reported unchecked rather than warned about every day."""
	pump_of = pumps(farm)
	ip = intake(farm)
	unset = bool(ip) and (not ip["flow"] or not ip["windows"])
	refill = None
	if ip and not unset:
		refill = ip["flow"] * R.window_hours(R.windows_for_date(frappe.utils.getdate(date), ip["windows"], ip["rest_dates"]))
	flows = shift_flows(BA.state(farm, as_of=date), BA.shift_members(), pump_of)
	out = R.reservoir_check(runs, flows, {s: p["source"] for s, p in pump_of.items()}, refill)
	if unset:
		out["note"] = "the Reservoir intake profile has no run windows or no flow — supply not checked"
	return out


def apply_supply_check(sheet):
	"""Write the check onto the sheet: on generation, and again whenever the
	operator's tick changes what will run."""
	check = supply_check(sheet.farm, sheet.date, [r.as_dict() for r in sheet.runs])
	sheet.reservoir_draw_m3 = check["draw_m3"]
	sheet.reservoir_refill_m3 = check["refill_m3"] or 0  # Float is NOT NULL; the note says "not checked"
	sheet.supply_warning = check["warning"] or check["note"]


NO_PUMP_WINDOW = "no run window on the pump — default run window"


def _default_window(cfg):
	return [{"day": "Every day", "start_time": cfg["default_window_start"], "end_time": cfg["default_window_end"]}]


def _plans(farm, date):
	"""({section: plan or None}, notes) for the farm's sections with active shifts."""
	from upande_irrigation.api import weekplan as WP

	by_section, blank = WP._farm_sections(farm)
	notes = [NO_SECTION] if blank else []
	if not by_section and not blank:
		notes.append(NO_SHIFTS)
	return {sec: WP.plan_for(sec, date) for sec in sorted(by_section)}, notes


def _row_section(r, shift_rows=None, memo=None):
	from upande_irrigation import shifts as S

	return r.get("section") or S.section_of(r.get("shift"), shift_rows, memo)


def _counted(farm, plan, date, kept):
	"""{shift: hours} already run in the plan's week: the sheets from Monday up to
	the day before `date` (Done/Partial at their actual hours, Running at its
	planned hours) plus today's kept rows."""
	rows = frappe.db.sql(
		"""
		SELECT r.shift, r.status, r.planned_hours, r.actual_hours
		FROM `tabIrrigation Run` r
		INNER JOIN `tabIrrigation Run Sheet` s ON s.name = r.parent
		WHERE r.parenttype = 'Irrigation Run Sheet' AND s.farm = %(farm)s
		  AND s.date >= %(monday)s AND s.date < %(date)s AND r.status IN %(counted)s
		""",
		{"farm": farm, "monday": plan.week_start, "date": date, "counted": COUNTED},
		as_dict=True,
	)
	out = {}
	for r in [*rows, *kept]:
		if r.get("status") not in COUNTED:
			continue
		if r.get("status") == "Running":
			h = float(r.get("planned_hours") or 0)
		else:
			h = float(r.get("actual_hours") or 0) or float(r.get("planned_hours") or 0)
		out[r.get("shift")] = out.get(r.get("shift"), 0.0) + h
	return out


def plan_from_week(farm, date, skip_shifts=(), kept=None):
	"""(rows, notes): today's Irrigation Run rows from each section's week plan,
	placed on the section pump's lanes, and the notes for the sheet's summary.

	`kept`: the sheet's rows the operator acted on (default: read from the saved
	sheet). Their shifts are in `skip_shifts`; their time stays busy on their lane."""
	from upande_irrigation import shifts as S
	from upande_irrigation.api import weekplan as WP
	from upande_irrigation.engine import weekly as W

	date = frappe.utils.getdate(date)
	if kept is None:
		name = frappe.db.get_value("Irrigation Run Sheet", {"farm": farm, "date": date})
		kept = [r for r in (frappe.get_doc("Irrigation Run Sheet", name).runs if name else [])
		        if r.shift in set(skip_shifts)]
	kept = [r.as_dict() if hasattr(r, "as_dict") else r for r in kept]
	cfg = _settings()
	plans, notes = _plans(farm, date)
	shift_rows, memo = (S.rows_once(), {}) if kept else (None, None)
	pump_of = pumps(farm)
	now = frappe.utils.now_datetime()
	not_before = now if date == now.date() else None
	rows = []
	for section, plan in plans.items():
		if not plan:
			notes.append(f"no week plan for {section}")
			continue
		reasons = []
		if plan.status != "Approved":
			if not plan.not_approved_used:
				plan.db_set("not_approved_used", 1)
			notes.append(f"{section}: {NOT_APPROVED}")
			reasons.append(NOT_APPROVED)
		if plan.weather_note:
			# short weather plans 0 h: say why on the sheet, not only on the plan
			notes.append(f"{section}: {plan.weather_note}")
		prof = pump_of.get(section)
		pump = prof["pump"] if prof else section_pump(section)
		if prof:
			windows = R.windows_for_date(date, prof["windows"], prof["rest_dates"])
			if prof.get("default_window"):
				reasons.append(NO_PUMP_WINDOW)
		else:
			windows = R.windows_for_date(date, _default_window(cfg))
			reasons.append("no Pump Profile for this section — default run window")
		lanes = WP.lanes_for(farm, section)
		mine = [r for r in kept if _row_section(r, shift_rows, memo) == section]
		requests = [r for r in WP.today_requests(plan, date, _counted(farm, plan, date, mine))
		            if r["shift"] not in skip_shifts]
		if not requests:
			continue
		# A kept row's lane is clamped into the section's lanes now: a lane past
		# them would otherwise open a phantom extra lane in the placement.
		busy = [(frappe.utils.get_datetime(r["planned_start"]), frappe.utils.get_datetime(r["planned_end"]),
		         min(max(int(r.get("lane") or 1), 1), lanes))
		        for r in mine if r.get("planned_start") and r.get("planned_end") and r.get("status") in USES_PUMP]
		placed = W.place([{"shift": r["shift"], "cycle_hours": r["cycle_hours"]} for r in requests],
		                 windows, lanes, cfg["cycle_rest_hours"], busy=busy, not_before=not_before)
		count = {r["shift"]: len(r["cycle_hours"]) for r in requests}
		for p in placed:
			why = list(reasons)
			if p["status"] != W.PLACED:
				why.append(_unplaced_reason(windows, not_before, p["planned_hours"]))
			rows.append({
				"shift": p["shift"], "section": section, "week_plan": plan.name, "pump": pump, "kind": "Due",
				"cycle_no": p["cycle_no"], "cycles": count[p["shift"]], "lane": p["lane"],
				"planned_start": p["planned_start"], "planned_end": p["planned_end"],
				"planned_hours": p["planned_hours"], "status": p["status"], "reason": "; ".join(why),
			})
	rows.sort(key=lambda r: (r["section"], r["planned_start"] or datetime.datetime.max, r["lane"] or 0, r["shift"]))
	return rows, notes


def _unplaced_reason(windows, not_before, hours):
	"""Why a cycle found no slot today: no window at all; the clock (the cycle
	would fit an empty window but not what is left of any after `not_before`);
	else the windows are full."""
	if not windows:
		return "no run window for this pump today"
	length = datetime.timedelta(hours=float(hours or 0))
	if not_before and any(e - s >= length for s, e in windows) and not any(e - max(s, not_before) >= length for s, e in windows):
		return PASSED
	return "the pump's run windows are full today"


def balance_flags(farm, date, rows):
	"""{shift: flag} where the water balance disagrees with the plan. `rows`:
	[{shift, hours (the plan's week hours), today_hours (placed today)}]. Never
	changes hours.

	- the balance says Due but the plan gives the shift 0 h this week;
	- the plan waters the shift today but its blocks are all below 50 % of RAW."""
	due = {r["shift"] for reqs in plan(farm, date)[0].values() for r in reqs if r["kind"] == "Due"}
	st = BA.state(farm, as_of=date)
	members = BA.shift_members()
	out = {}
	for r in rows:
		shift = r["shift"]
		mine = [st[b] for b in members.get(shift, []) if b in st]
		if float(r.get("hours") or 0) <= 0 and shift in due:
			out[shift] = DUE_FLAG
		elif (float(r.get("today_hours") or 0) > 0 and mine
		      and all(float(m["raw_mm"] or 0) > 0 and float(m["depletion_mm"] or 0) < WET_FRACTION * float(m["raw_mm"]) for m in mine)):
			out[shift] = WET_FLAG
	return out


def _balance_check(farm, date, rows, rebuild=True):
	"""Bring the balance up to date and write balance_flags onto the plans' rows.
	A failure here is logged and skipped: the balance never stops the sheet.

	The rebuild runs first, outside the savepoint: BA.rebuild ends with a COMMIT,
	and a COMMIT releases every savepoint, so one taken before it would be gone
	by the time a later failure tried to roll back to it. `rebuild=False`: the
	caller already ran it (rebuild_balance) before taking its own savepoint."""
	if rebuild:
		rebuild_balance(farm, date)
	frappe.db.savepoint(BALANCE_SAVEPOINT)
	try:
		plans = [p for p in _plans(farm, date)[0].values() if p]
		today = {}
		for r in rows:
			if r["status"] == "Planned":
				today[r["shift"]] = today.get(r["shift"], 0.0) + float(r["planned_hours"] or 0)
		flags = balance_flags(farm, date, [{"shift": r.shift, "hours": r.hours, "today_hours": today.get(r.shift, 0.0)}
		                                    for p in plans for r in p.rows])
		for p in plans:
			changed = False
			for r in p.rows:
				flag = flags.get(r.shift, "")
				if (r.balance_flag or "") != flag:
					r.balance_flag, changed = flag, True
			if changed:
				p.save(ignore_permissions=True)
	except Exception:
		trace = frappe.get_traceback()
		try:
			frappe.db.rollback(save_point=BALANCE_SAVEPOINT)
		except Exception:
			pass  # the savepoint went with a commit; nothing of ours to undo
		frappe.log_error(title="Upande Irrigation — run sheet balance check failed", message=trace)


def rebuild_balance(farm, date):
	"""_ensure_balance, logged and skipped on failure. It COMMITs (BA.rebuild), so
	run it before taking any savepoint."""
	try:
		_ensure_balance(farm, date)
	except Exception:
		frappe.log_error(title="Upande Irrigation — run sheet balance rebuild failed", message=frappe.get_traceback())


@frappe.whitelist(methods=["POST"])
def generate(farm=None, date=None):
	"""Create or refresh the farm's run sheet for `date` (default today)."""
	frappe.only_for(("System Manager", "Agriculture Manager", "Irrigation User"))
	date = frappe.utils.getdate(date) if date else frappe.utils.getdate()
	farms = [farm] if farm else _sheet_farms()
	out = [build_sheet(f, date) for f in farms]
	frappe.db.commit()
	return out


def build_sheet(f, date, rebuild=True):
	"""Create or refresh one farm's sheet for `date`; no commit. `rebuild=False`
	when the caller already ran rebuild_balance (see _balance_check)."""
	name = frappe.db.get_value("Irrigation Run Sheet", {"farm": f, "date": date})
	sheet = frappe.get_doc("Irrigation Run Sheet", name) if name else frappe.new_doc("Irrigation Run Sheet")
	if not name:
		sheet.farm, sheet.date, sheet.status = f, date, "Issued"
	# A shift the operator has touched keeps ALL its rows (its remaining
	# cycles too) and is not re-planned; its placed time is busy on its lane.
	acted = {r.shift for r in sheet.get("runs") or [] if r.status in KEEP}
	kept = [r for r in sheet.get("runs") or [] if r.shift in acted]
	rows, notes = plan_from_week(f, date, skip_shifts=acted, kept=kept)
	_balance_check(f, date, rows, rebuild=rebuild)
	sheet.set("runs", [])
	for r in kept:
		sheet.append("runs", r.as_dict())
	for r in rows:
		sheet.append("runs", r)
	planned = [r for r in rows if r["status"] == "Planned"]
	unplaced = [r for r in rows if r["status"] == "Not placed"]
	apply_supply_check(sheet)
	sheet.generated_at = frappe.utils.now_datetime()
	sheet.summary = "; ".join([
		f"{len({r['shift'] for r in planned})} shifts in {len(planned)} cycles, "
		f"{sum(r['planned_hours'] for r in planned):.1f} h planned",
		*([f"{len(unplaced)} not placed ({sum(r['planned_hours'] for r in unplaced):.1f} h)"] if unplaced else []),
		*([f"{len(kept)} already acted on kept"] if kept else []),
		*notes,
	])
	sheet.save(ignore_permissions=True)
	return {"farm": f, "run_sheet": sheet.name, "summary": sheet.summary}


def _sheet_farms():
	"""Farms with a water balance or with active shifts: either can have a sheet."""
	from upande_irrigation.api import weekplan as WP

	return sorted(set(_balance_farms()) | set(WP._shift_farms()))


def _balance_farms():
	return sorted({p.farm for p in frappe.get_all("Irrigation Block Profile", filters={"is_active": 1}, fields=["farm"]) if p.farm})


@frappe.whitelist(methods=["POST"])
def set_status(run, status, actual_hours=None, skip_reason=None, notes=None):
	"""The operator's tick on one cycle: Running, Done, Partial (actual hours) or Skipped (reason)."""
	frappe.only_for(("System Manager", "Agriculture Manager", "Irrigation User"))
	if status not in ("Planned", "Running", "Done", "Partial", "Skipped"):
		frappe.throw(f"Unknown status {status!r}.")
	parent = frappe.db.get_value("Irrigation Run", run, "parent")
	if not parent:
		raise frappe.DoesNotExistError(f"Run {run} not found")
	sheet = frappe.get_doc("Irrigation Run Sheet", parent)
	row = next(r for r in sheet.runs if r.name == run)
	previous = row.status
	now = frappe.utils.now_datetime()
	if status == "Partial" and not frappe.utils.flt(actual_hours):
		frappe.throw("Enter the hours actually run for a partial cycle.")
	if status == "Skipped" and not (skip_reason or "").strip():
		frappe.throw("Give a reason for skipping.")
	row.status = status
	if status == "Running":
		row.actual_start = now
	elif status in ("Done", "Partial"):
		if previous == "Not placed" and not frappe.utils.flt(actual_hours):
			frappe.throw("This cycle was never placed — enter the hours actually run.")
		row.actual_hours = frappe.utils.flt(actual_hours) or row.planned_hours
		row.actual_start = row.actual_start or row.planned_start or now
		row.actual_end = frappe.utils.add_to_date(frappe.utils.get_datetime(row.actual_start), hours=row.actual_hours)
	elif status == "Skipped":
		row.skip_reason = skip_reason.strip()
	elif status == "Planned":
		row.actual_start = row.actual_end = None
		row.actual_hours = 0
		row.skip_reason = None
		if not row.planned_start:
			row.status = "Not placed"  # undo returns a never-placed cycle to where it was
	if notes is not None:
		row.notes = notes
	apply_supply_check(sheet)
	sheet.save(ignore_permissions=True)
	frappe.db.commit()
	return {"ok": True, "run": run, "status": row.status}


def _sheet_rows(farm, date):
	name = frappe.db.get_value("Irrigation Run Sheet", {"farm": farm, "date": date})
	if not name:
		return None, []
	sheet = frappe.get_doc("Irrigation Run Sheet", name)
	return sheet, [r.as_dict() for r in sheet.runs]


@frappe.whitelist()
def today(farm=None, date=None):
	"""The run sheet(s) for a date, with each shift's blocks and their water state."""
	date = frappe.utils.getdate(date) if date else frappe.utils.getdate()
	farms = [farm] if farm else _balance_farms()
	members = BA.shift_members()
	out = []
	for f in farms:
		sheet, rows = _sheet_rows(f, date)
		st = BA.state(f, as_of=date)
		for r in rows:
			r["blocks"] = [{"block": b, "label": st[b]["label"], "depletion_pct": st[b]["depletion_pct"],
			                "raw_mm": st[b]["raw_mm"], "depletion_mm": st[b]["depletion_mm"]}
			               for b in members.get(r["shift"], []) if b in st]
		out.append({
			"farm": f, "date": str(date), "run_sheet": sheet.name if sheet else None,
			"status": sheet.status if sheet else None, "summary": sheet.summary if sheet else None,
			"generated_at": str(sheet.generated_at) if sheet and sheet.generated_at else None,
			"supply_warning": sheet.supply_warning if sheet else None,
			"reservoir_draw_m3": sheet.reservoir_draw_m3 if sheet else None,
			"reservoir_refill_m3": sheet.reservoir_refill_m3 if sheet else None,
			"runs": rows,
		})
	return {"date": str(date), "sheets": out}


def _planned_hours(f, days, today_rows):
	"""{(shift, date): hours} from what the planner will actually dispatch:
	today's run sheet for `days[0]`, each section's week plan preview for later
	days. A day whose week has no plan yet is absent from `covered`."""
	from upande_irrigation.api import weekplan as WP

	hours, covered = {}, set()
	plans = {}
	for name in frappe.get_all("Irrigation Week Plan", filters={"farm": f, "week_start": ["between", [
			frappe.utils.add_days(days[0], -6), days[-1]]]}, pluck="name"):
		doc = frappe.get_doc(WP.PLAN, name)
		plans[(doc.section, str(doc.week_start))] = doc
	for i, d in enumerate(days):
		dd = frappe.utils.getdate(d)
		monday = str(dd - datetime.timedelta(days=dd.weekday()))
		for (section, wk), doc in plans.items():
			if wk != monday:
				continue
			covered.add((section, d))
			if i == 0 and today_rows is not None:
				continue
			for c in doc.cycles or []:
				if c.status == "Planned" and c.planned_start and str(frappe.utils.get_datetime(c.planned_start).date()) == d:
					hours[(c.shift, d)] = hours.get((c.shift, d), 0.0) + float(c.planned_hours or 0)
	if today_rows is not None:
		for r in today_rows:
			if r.get("status") in ("Planned", "Running", "Done", "Partial"):
				covered.add((r.get("section"), days[0]))
				hours[(r["shift"], days[0])] = hours.get((r["shift"], days[0]), 0.0) + float(r.get("planned_hours") or 0)
	return hours, covered


@frappe.whitelist()
def week(farm=None, date=None):
	"""7-day outlook per shift: the hours the planner will run each day — today's
	run sheet, then the section's week plan — plus pump load per day. Each cell
	keeps the block water balance's depletion % for reference; `source` says
	where its hours came from ("plan", or "no plan" before the week is drafted)."""
	date = frappe.utils.getdate(date) if date else frappe.utils.getdate()
	farms = [farm] if farm else _balance_farms()
	members = BA.shift_members()
	cfg = _settings()
	days = [str(frappe.utils.add_days(date, k)) for k in range(7)]
	out = []
	for f in farms:
		st = BA.state(f, as_of=date)
		pump_of = pumps(f)
		sheet, today_rows = _sheet_rows(f, date)
		planned, covered = _planned_hours(f, days, today_rows if sheet else None)
		shifts = []
		load = {}
		for shift, blocks in sorted(members.items()):
			mine = [st[b] for b in blocks if b in st]
			if not mine:
				continue
			cells = []
			ds = {m["block"]: float(m["depletion_mm"]) for m in mine}
			for k in range(7):
				for m in mine:
					ds[m["block"]] += float(m["mean_etc_mm"] or 0)
				worst = max(mine, key=lambda m: ds[m["block"]] / m["raw_mm"] if m["raw_mm"] else 0)
				due = worst["raw_mm"] and ds[worst["block"]] >= worst["raw_mm"]
				hours = 0.0
				if due:
					from upande_irrigation.engine.balance import hours_to_refill

					hours = min(hours_to_refill(ds[worst["block"]], worst["rate_mm_hr"], worst["application_efficiency"]),
					            cfg["max_run_hours_per_day"])
					for m in mine:
						ds[m["block"]] = max(0.0, ds[m["block"]] - hours * float(m["rate_mm_hr"] or 0) * float(m["application_efficiency"] or 0.9))
				cells.append({"date": days[k], "due": bool(due), "hours": round(hours, 1),
				              "depletion_pct": round(100 * ds[worst["block"]] / worst["taw_mm"], 0) if worst["taw_mm"] else 0})
			section = mine[0]["section"]
			# Hours come from the plan, not the balance forecast: the balance
			# refills the driest block (≈12 h) where the plan runs the sheet's hours.
			for c in cells:
				if (section, c["date"]) in covered:
					h = round(planned.get((shift, c["date"]), 0.0), 2)
					c.update(hours=h, due=h > 0, source="plan")
				else:
					c.update(hours=0.0, due=False, source="no plan")
			pump = (pump_of.get(section) or {}).get("pump") or section_pump(section)
			for c in cells:
				load.setdefault(pump, {}).setdefault(c["date"], 0.0)
				load[pump][c["date"]] += c["hours"]
			shifts.append({"shift": shift, "section": section, "pump": pump, "cells": cells,
			               "depletion_pct": max(m["depletion_pct"] for m in mine)})
		capacity = {}
		for pump in load:
			prof = next((p for p in pump_of.values() if p["pump"] == pump), None)
			for d in days:
				dd = frappe.utils.getdate(d)
				rows = prof["windows"] if prof else _default_window(cfg)
				w = R.windows_for_date(dd, rows, prof["rest_dates"] if prof else "")
				capacity.setdefault(pump, {})[d] = round(sum((b - a).total_seconds() for a, b in w) / 3600.0, 1)
		out.append({"farm": f, "days": days, "shifts": shifts, "load": load, "capacity": capacity})
	return {"date": str(date), "farms": out}


@frappe.whitelist()
def live_sections(farm=None):
	"""Irrigation Now: per section, the cycle running now and the next few, from
	today's run sheet. Same shape the Now view has always rendered."""
	now = frappe.utils.now_datetime()
	date = now.date()
	out = []
	for f in ([farm] if farm else _balance_farms()):
		_sheet, rows = _sheet_rows(f, date)
		by_section = {}
		for r in rows:
			if r["status"] not in ("Planned", "Running") or not r.get("planned_start"):
				continue
			by_section.setdefault(r.get("section") or "—", []).append(r)
		sections = []
		for section, rs in sorted(by_section.items()):
			rs.sort(key=lambda r: r["planned_start"])
			current = None
			for r in rs:
				start, end = frappe.utils.get_datetime(r["planned_start"]), frappe.utils.get_datetime(r["planned_end"])
				if r["status"] == "Running" or start <= now <= end:
					same = [x for x in rs if x["shift"] == r["shift"]]
					current = {
						"shift": r["shift"], "started_at": str(r.get("actual_start") or start), "ends_at": str(end),
						"cycles_count": r.get("cycles") or 1, "cycle_hours_each": r.get("planned_hours") or 0,
						"cycles": [{"n": x["cycle_no"], "starts_at": str(x["planned_start"]), "ends_at": str(x["planned_end"])} for x in same],
						"run": r["name"],
					}
					break
			upcoming = [
				{"shift": r["shift"], "starts_at": str(r["planned_start"]), "shift_hours": r["planned_hours"],
				 "cycles_count": r.get("cycles") or 1, "cycle_hours_each": r["planned_hours"]}
				for r in rs if frappe.utils.get_datetime(r["planned_start"]) > now
			][:3]
			sections.append({"section": section, "current": current, "upcoming": upcoming})
		if sections:
			out.append({"farm": f, "sections": sections})
	return {"farms": out, "now": str(now)}


@frappe.whitelist()
def reservoir_budget(farm=None, weeks=8, start=None):
	"""Per farm per week (Monday start): water pumped from the river into the
	reservoir (submitted Water Transfers; a Reservoir Pumping Record only on a day
	with no transfer) against water the reservoir-fed
	sections' meters drew out. A River-direct section never touches the reservoir,
	so its meter is left out. The difference is what the reservoir lost (seepage,
	evaporation, an unmetered draw) or a meter to check."""
	weeks = max(1, min(int(weeks or 8), 52))
	if start:
		start = frappe.utils.getdate(start)
	else:
		today = frappe.utils.getdate()
		start = frappe.utils.add_days(today, -today.weekday() - 7 * (weeks - 1))
	args = {"start": start, "farm": farm}
	# Water Transfer is what staff log; Reservoir Pumping Record counts only on a
	# day with no transfer for that farm, never on top of one.
	by_day = {}
	for doctype, col in (("Water Transfer", "water_used"), ("Reservoir Pumping Record", "volume_of_water_used_m3")):
		rows = frappe.db.sql(
			f"""
			SELECT NULLIF(farm, '') AS farm, date, SUM({col}) AS m3
			FROM `tab{doctype}`
			WHERE docstatus = 1 AND date >= %(start)s {"AND farm = %(farm)s" if farm else ""}
			GROUP BY 1, 2
			""",
			args,
			as_dict=True,
		)
		for r in rows:
			by_day.setdefault((r.farm, str(r.date)), float(r.m3 or 0))
	intake_rows = []
	for (f, d), m3 in by_day.items():
		day = frappe.utils.getdate(d)
		intake_rows.append(frappe._dict(farm=f, week=frappe.utils.add_days(day, -day.weekday()), m3=m3))
	weekly = {}
	for r in intake_rows:
		weekly[(r.farm, str(r.week))] = weekly.get((r.farm, str(r.week)), 0.0) + r.m3
	intake_rows = [frappe._dict(farm=k[0], week=k[1], m3=v) for k, v in weekly.items()]
	river = set(frappe.get_all("Irrigation Pump Profile", filters={"water_source": "River direct"}, pluck="irrigation_section"))
	drawn_rows = frappe.db.sql(
		f"""
		SELECT w.custom_farm AS farm, m.irrigation_section AS section,
		       DATE_SUB(DATE(m.date), INTERVAL WEEKDAY(m.date) DAY) AS week, SUM(m.units_used) AS m3
		FROM `tabWater Meter Reading` m
		INNER JOIN `tabWarehouse` w ON w.name = m.irrigation_section
		WHERE m.docstatus = 1 AND m.date >= %(start)s {"AND w.custom_farm = %(farm)s" if farm else ""}
		GROUP BY 1, 2, 3
		""",
		args,
		as_dict=True,
	)
	drawn = {}
	for r in drawn_rows:
		if r.section not in river:
			key = (r.farm, str(r.week))
			drawn[key] = drawn.get(key, 0.0) + float(r.m3 or 0)
	# Only farms that have a reservoir: an intake profile or intake records.
	has_intake = set(frappe.get_all("Irrigation Pump Profile", filters={"pump_role": INTAKE}, pluck="farm"))
	intake_m3 = {(r.farm, str(r.week)): float(r.m3 or 0) for r in intake_rows}
	keys = set(intake_m3) | {k for k in drawn if k[0] in has_intake}
	out = []
	for f, week in sorted(keys, key=lambda k: (k[0] or "~", k[1])):
		i = intake_m3.get((f, week))
		d = drawn.get((f, week), 0.0)
		loss = round(i - d, 0) if i is not None else None
		out.append({
			"farm": f, "week": week, "intake_m3": round(i, 0) if i is not None else None, "drawn_m3": round(d, 0),
			"loss_m3": loss, "loss_pct": round(100.0 * loss / i, 0) if i else None,
		})
	return {"weeks": weeks, "from": str(start), "rows": out}


@frappe.whitelist()
def budget(farm=None, weeks=8):
	"""Per section per week (Monday start): water the crop needed (ETc over the
	block areas), water recorded as applied (gross, from the balance), and water
	metered (Water Meter Reading), with the recorded-vs-metered gap."""
	weeks = max(1, min(int(weeks or 8), 52))
	today = frappe.utils.getdate()
	start = frappe.utils.add_days(today, -today.weekday() - 7 * (weeks - 1))
	args = {"start": start, "farm": farm, "eff": BA.agronomy()["defaults"]["default_application_efficiency"] or 0.9}
	farm_clause = " AND b.farm = %(farm)s" if farm else ""
	# mm over ha → m³: 1 mm on 1 ha = 10 m³. Recorded net ÷ efficiency = gross applied.
	rows = frappe.db.sql(
		f"""
		SELECT w.parent_warehouse AS section, b.farm AS farm,
		       DATE_SUB(b.date, INTERVAL WEEKDAY(b.date) DAY) AS week,
		       SUM(b.etc_mm * p.area_ha * 10) AS needed_m3,
		       SUM(b.effective_rain_mm * p.area_ha * 10) AS rain_m3,
		       SUM(b.irrigation_mm / IF(p.application_efficiency > 0, p.application_efficiency, %(eff)s) * p.area_ha * 10) AS recorded_m3
		FROM `tabIrrigation Block Balance` b
		JOIN `tabIrrigation Block Profile` p ON p.name = b.block
		JOIN `tabWarehouse` w ON w.name = b.block
		WHERE b.date >= %(start)s {farm_clause}
		GROUP BY section, b.farm, week
		ORDER BY section, week
		""",
		args,
		as_dict=True,
	)
	metered = frappe.db.sql(
		"""
		SELECT irrigation_section AS section, DATE_SUB(DATE(date), INTERVAL WEEKDAY(date) DAY) AS week,
		       SUM(units_used) AS m3
		FROM `tabWater Meter Reading`
		WHERE docstatus = 1 AND date >= %(start)s
		GROUP BY section, week
		""",
		args,
		as_dict=True,
	)
	meter = {(m.section, str(m.week)): float(m.m3 or 0) for m in metered}
	out = []
	for r in rows:
		m3 = meter.get((r.section, str(r.week)))
		rec = float(r.recorded_m3 or 0)
		out.append({
			"section": r.section, "farm": r.farm, "week": str(r.week),
			"needed_m3": round(float(r.needed_m3 or 0), 0), "rain_m3": round(float(r.rain_m3 or 0), 0),
			"recorded_m3": round(rec, 0), "metered_m3": round(m3, 0) if m3 is not None else None,
			"gap_pct": round(100.0 * (m3 - rec) / m3, 0) if m3 else None,
		})
	return {"weeks": weeks, "from": str(start), "rows": out}
