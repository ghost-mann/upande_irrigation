"""The week plan per section: Saturday draft, the manager's edits, approval, preview.

generate(farm, week_start):
  per section with active shifts, measure the Saturday–Friday before week_start
  (engine/weekly.measured_week), size every shift with the sheet's formula
  (hours = deficit ÷ mm/h × coverage/100, deficit = max(0, Σ ET crop × kc ×
  stage % − Σ rain)) and write a Draft. A Draft is refreshed in place; a row the
  manager edited keeps its hours / cycles / hours per cycle (only its
  computed_hours moves). An Approved plan is never refreshed.

The cycles table is a preview: the week laid on the section's lanes (shifts open at
once) inside its run windows. Each morning the run sheet re-places what is left
(today_requests), so a skipped cycle rolls to a later day of the same week.

Short weather never plans: fewer than min_weather_days readings gives 0 h on every
row and weather_note says why.
"""

import datetime
import json
import math
import time

import frappe

from upande_irrigation import shifts as S
from upande_irrigation.api import runsheet as RS
from upande_irrigation.engine import allocate, demand
from upande_irrigation.engine import runsheet as R
from upande_irrigation.engine import weekly as W

PLAN = "Irrigation Week Plan"
MANAGERS = ("System Manager", "Agriculture Manager")
READERS = (*MANAGERS, "Irrigation User")
NO_STAGE = "no season stage set — 100 % assumed"
EPS = 1e-3
RUN_PRECISION_H = 0.01  # Irrigation Run.planned_hours precision


def _today():
	return frappe.utils.getdate()


def default_week_start(today=None):
	"""The next Monday on or after `today` (a Monday is its own week)."""
	today = today or _today()
	return today + datetime.timedelta(days=(7 - today.weekday()) % 7)


def _week_start(week_start):
	if not week_start:
		return default_week_start()
	d = frappe.utils.getdate(week_start)
	if d.weekday() != 0:
		frappe.throw(f"A week plan starts on a Monday; {d} is a {d.strftime('%A')}.")
	return d


def _settings():
	s = frappe.get_cached_doc("Irrigation Settings")
	f = lambda v, d: float(v) if v not in (None, "") else d  # noqa: E731
	return {
		**RS._settings(),
		"et_crop_coefficient": f(s.get("et_crop_coefficient"), 0.65) or 0.65,
		"min_weather_days": int(s.get("min_weather_days") or 7),
		"default_application_rate_mm_hr": f(s.get("default_application_rate_mm_hr"), 0.0),
		"default_irrigation_coverage": f(s.get("default_irrigation_coverage"), 0.0),
		"default_open_shifts": int(s.get("default_open_shifts") or 0),
	}


def lanes_for(farm, section):
	"""Shifts the section's pump can feed at once: its Pump Profile's
	max_open_shifts, else Settings default_open_shifts, else 2."""
	n = frappe.db.get_value("Irrigation Pump Profile",
	                        {"farm": farm, "irrigation_section": section, "pump_role": ["!=", RS.INTAKE]},
	                        "max_open_shifts")
	if n and int(n) > 0:
		return int(n)
	return int(frappe.get_cached_doc("Irrigation Settings").get("default_open_shifts") or 0) or 2


def _week_windows(farm, section, week_start, settings=None):
	"""[(start, end)] over the 7 days: the section pump's windows and rest dates,
	else the default window every day."""
	settings = settings or _settings()
	prof = RS.pumps(farm).get(section)
	if prof:
		rows, rest = prof["windows"], prof["rest_dates"]
	else:
		rows = [{"day": "Every day", "start_time": settings["default_window_start"], "end_time": settings["default_window_end"]}]
		rest = ""
	out = []
	for i in range(7):
		out.extend(R.windows_for_date(week_start + datetime.timedelta(days=i), rows, rest))
	return sorted(out)


def _computed(hours, settings):
	"""(hours, cycles, hours_per_cycle) as the computation gives them."""
	cycles, each = allocate.cycle_plan(float(hours or 0), settings)
	return float(hours or 0), cycles, each


def _is_edited(row, settings):
	h, c, e = _computed(row.computed_hours, settings)
	return (abs(float(row.hours or 0) - h) > EPS or int(row.cycles or 0) != c
	        or abs(float(row.hours_per_cycle or 0) - e) > EPS)


def _farm_sections(farm, rows=None):
	"""{section: [shifts]} for the farm's active shift rows, sections with none
	dropped, and whether any active shift has no section. `rows`: the Scheduler's
	shift_blocks read once by the caller (shifts.rows_once)."""
	rows = S.rows_once() if rows is None else rows
	mine = {r.shift for r in rows if r.shift and r.is_active and r.farm == farm}
	memo, sections = {}, set()
	for shift in mine:
		sections.add(S.section_of(shift, rows, memo))
	out = {}
	for sec in sections:
		if not sec:
			continue
		names = S.shifts_of_section(sec, rows=rows)
		if names:
			out[sec] = names
	return out, None in sections


def _shift_farms():
	rows = frappe.get_all("Irrigation Shift Block", filters={"parent": S.SCHEDULER, "is_active": 1}, fields=["farm"])
	return sorted({r.farm for r in rows if r.farm})


def _readings(farm, start, end):
	return frappe.get_all("Weather Reading", filters={"farm": farm, "date": ["between", [start, end]]},
	                      fields=["date", "rainfall_mm", "et_pan", "et_crop", "minimum_temperature", "maximum_temperature"])


def _measure(plan, farm, section, week_start, settings):
	"""Fill the plan's header from the measured week; return (agg, stage_pct, ok)."""
	start, end = W.measured_week(week_start)
	agg = demand.aggregate(_readings(farm, start, end))
	ok, why = demand.is_plannable(agg, settings)
	stages = frappe.get_all("Irrigation Season Stage", filters={"section": section},
	                        fields=["stage", "stage_pct", "from_date"])
	stage = W.stage_for(stages, week_start)
	notes = [] if ok else [why]
	if plan.get("stage_overridden"):
		# the manager's stage % on this plan outlives a refresh
		stage_pct, stage_name = float(plan.stage_pct or 0), plan.stage or ""
	elif stage:
		stage_pct, stage_name = float(stage["stage_pct"] or 0), stage["stage"]
	else:
		stage_pct, stage_name = 100.0, ""
		notes.append(NO_STAGE)
	d = demand.demand(agg, 0, {**settings, "stage_pct": stage_pct})
	plan.update({
		"measured_from": start, "measured_to": end,
		"stage": stage_name, "stage_pct": stage_pct,
		"et_crop_mm": agg["et_crop_mm"], "kc": settings["et_crop_coefficient"], "rain_mm": agg["rainfall_mm"],
		"deficit_mm": d["week_deficit_mm"] if ok else 0, "weather_days": agg["days"],
		"weather_note": "; ".join(notes),
	})
	return agg, stage_pct, ok


def _size_rows(plan, shift_names, agg, stage_pct, ok, settings, keep_edits, shift_rows=None):
	old = {r.shift: r for r in plan.get("rows") or []}
	plan.set("rows", [])
	for shift in shift_names:
		o = S.shift_overrides(shift, shift_rows)
		rate = o["application_rate_mm_hr"] or settings["default_application_rate_mm_hr"]
		cover = o["irrigation_coverage"] or settings["default_irrigation_coverage"]
		if ok:
			sp = W.shift_plan(agg, rate, cover, stage_pct, settings)
			computed, cycles, each = sp["computed_hours"], sp["cycles"], sp["hours_per_cycle"]
		else:
			computed, cycles, each = 0.0, 0, 0.0
		prev = old.get(shift)
		row = {"shift": shift, "mm_hr": rate, "coverage_pct": cover, "computed_hours": computed,
		       "hours": computed, "cycles": cycles, "hours_per_cycle": each, "edited": 0,
		       "balance_flag": prev.balance_flag if prev else "", "notes": prev.notes if prev else ""}
		if keep_edits and prev and prev.edited:
			row.update(hours=prev.hours, cycles=prev.cycles, hours_per_cycle=prev.hours_per_cycle)
		r = plan.append("rows", row)
		r.edited = 1 if _is_edited(r, settings) else 0


def _totals(plan, settings):
	windows = _week_windows(plan.farm, plan.section, frappe.utils.getdate(plan.week_start), settings)
	plan.lanes = lanes_for(plan.farm, plan.section)
	plan.capacity_hours = round(plan.lanes * R.window_hours(windows), 2)
	plan.planned_hours = round(sum(float(r.hours or 0) for r in plan.rows), 4)
	return windows


PASSED_REASON = "this week has already passed"


def _relay(plan, settings, windows=None):
	"""Lay the preview from today on; cycles that started before today stay."""
	week_start = frappe.utils.getdate(plan.week_start)
	windows = windows if windows is not None else _week_windows(plan.farm, plan.section, week_start, settings)
	cutoff = max(week_start, _today())
	cut = datetime.datetime.combine(cutoff, datetime.time.min)
	kept = [c for c in plan.get("cycles") or []
	        if c.planned_start and frappe.utils.get_datetime(c.planned_start) < cut]
	done = {}
	for c in kept:
		done[c.shift] = done.get(c.shift, 0) + 1
	todo = []
	for r in plan.rows:
		left = int(r.cycles or 0) - done.get(r.shift, 0)
		if left > 0 and float(r.hours_per_cycle or 0) > 0:
			todo.append({"shift": r.shift, "cycles": left, "hours_per_cycle": float(r.hours_per_cycle)})
	busy = [(frappe.utils.get_datetime(c.planned_start), frappe.utils.get_datetime(c.planned_end), c.lane)
	        for c in kept if c.planned_end and c.lane]
	open_windows = [w for w in windows if w[1] > cut]
	placed = W.place(todo, open_windows, plan.lanes or 1, settings["cycle_rest_hours"],
	                 busy=busy, not_before=cut)
	if not open_windows:
		# nothing is left of the week: say that, not "run windows full"
		for c in placed:
			if c.get("status") == W.NOT_PLACED:
				c["reason"] = PASSED_REASON
	plan.set("cycles", [])
	for c in kept:
		plan.append("cycles", c.as_dict())
	for c in placed:
		plan.append("cycles", {**c, "cycle_no": c["cycle_no"] + done.get(c["shift"], 0)})


def _payload(plan, settings=None):
	settings = settings or _settings()
	windows = _week_windows(plan.farm, plan.section, frappe.utils.getdate(plan.week_start), settings)
	lanes = lanes_for(plan.farm, plan.section)
	hours = R.window_hours(windows)
	return {**plan.as_dict(), "lanes": lanes, "window_hours": hours, "capacity_hours": round(lanes * hours, 2)}


@frappe.whitelist(methods=["POST"])
def generate(farm=None, week_start=None, force=False):
	"""Create or refresh every section's Draft for the week. `force` also resets the
	manager's edited rows to the computed figures; an Approved plan is never touched."""
	frappe.only_for(MANAGERS)
	return generate_week(farm, week_start, force)[0]


def generate_week(farm=None, week_start=None, force=False):
	"""generate's work: (plans, failed sections). A section's error is logged and
	counted, never raised, so callers that must retry read `failed`."""
	week_start = _week_start(week_start)
	force = frappe.utils.cint(force)
	settings = _settings()
	started, t0 = frappe.utils.now_datetime(), time.monotonic()
	audit = frappe.new_doc("Irrigation Scheduler Run")
	audit.update({"run_started_at": started, "status": "Running",
	              "triggered_by": "Manual" if getattr(frappe.local, "request", None) else "Cron",
	              "triggered_by_user": frappe.session.user, "from_date": week_start,
	              "to_date": week_start + datetime.timedelta(days=6)})
	out, errors, attempted, created, skipped, failed = [], [], 0, 0, 0, 0
	farms = [farm] if farm else _shift_farms()
	sections_seen, no_section = 0, False
	shift_rows = S.rows_once()  # one read of the Scheduler for the whole pass
	for f in farms:
		by_section, blank = _farm_sections(f, shift_rows)
		if blank:
			no_section = True
			audit.append("shift_results", {"farm": f, "status": "Skipped",
			                               "message": "shifts with no section (set Section on the shift rows) — no plan"})
		for section, names in sorted(by_section.items()):
			sections_seen += 1
			attempted += len(names)
			try:
				res = _generate_section(f, section, names, week_start, settings, force, shift_rows)
			except Exception as e:
				failed += 1
				errors.append(f"{section}: {e}")
				frappe.log_error(title="Upande Irrigation — week plan failed", message=frappe.get_traceback())
				audit.append("shift_results", {"farm": f, "section": section, "status": "Error", "message": str(e)[:500]})
				continue
			out.append(res)
			if res.get("skipped"):
				skipped += 1
			else:
				created += 1
			audit.append("shift_results", {"farm": f, "section": section,
			                               "status": "Skipped" if res.get("skipped") else "Created",
			                               "shift_hours": res["planned_hours"],
			                               "message": f"{res['plan']} {res['status']}"
			                               + (" — approved, not refreshed" if res.get("skipped") else "")
			                               + (f" — {res['weather_note']}" if res["weather_note"] else "")})
	audit.update({"run_completed_at": frappe.utils.now_datetime(), "duration_seconds": round(time.monotonic() - t0, 3),
	              "status": "Failed" if failed and not out else "Partial" if failed else "Success",
	              "farms_processed": len(farms), "sections_processed": sections_seen, "shifts_attempted": attempted,
	              "planners_created": created, "planners_skipped": skipped, "planners_failed": failed,
	              "summary": _summary(week_start, sections_seen, no_section, created, skipped, failed),
	              "error_summary": "\n".join(errors)})
	audit.insert(ignore_permissions=True)
	frappe.db.commit()
	return out, failed


def _summary(week_start, sections_seen, no_section, created, skipped, failed):
	"""The run's one line. A run that saw no section says why instead of "0 drafted"."""
	head = f"Week plans for {week_start}: "
	if not sections_seen:
		if no_section:
			return head + "active shift rows have no section (set Section on the shift rows) — nothing to plan"
		return head + "no farm has active shift rows — nothing to plan"
	return head + f"{created} drafted, {skipped} approved (kept), {failed} failed"


def _generate_section(farm, section, shift_names, week_start, settings, force, shift_rows=None):
	if not section:
		frappe.throw("A week plan needs a section.")
	name = frappe.db.get_value(PLAN, {"section": section, "week_start": week_start})
	plan = frappe.get_doc(PLAN, name) if name else frappe.new_doc(PLAN)
	if name and plan.status == "Approved":
		return {"plan": plan.name, "section": section, "status": plan.status, "planned_hours": plan.planned_hours,
		        "weather_note": plan.weather_note or "", "skipped": "approved"}
	if not name:
		plan.update({"farm": farm, "section": section, "week_start": week_start, "status": "Draft"})
	agg, stage_pct, ok = _measure(plan, farm, section, week_start, settings)
	_size_rows(plan, shift_names, agg, stage_pct, ok, settings, keep_edits=not force, shift_rows=shift_rows)
	windows = _totals(plan, settings)
	_relay(plan, settings, windows)
	plan.save(ignore_permissions=True)
	return {"plan": plan.name, "section": section, "status": plan.status, "planned_hours": plan.planned_hours,
	        "weather_note": plan.weather_note or ""}


@frappe.whitelist(methods=["POST"])
def save_rows(plan, rows, stage_pct=None):
	"""The manager's figures per shift. Allowed on Draft and Approved; re-lays the
	preview from today on. `stage_pct` overrides the season stage on this plan:
	every row is re-sized from the plan's stored measured week with it (edited rows
	keep their figures) and a refresh keeps it."""
	frappe.only_for(MANAGERS)
	if isinstance(rows, str):
		rows = json.loads(rows)
	doc = frappe.get_doc(PLAN, plan)
	doc.check_permission("write")  # role gate above; this applies User Permissions (Farm)
	settings = _settings()
	if stage_pct not in (None, ""):
		_override_stage(doc, frappe.utils.flt(stage_pct), settings)
	by_shift = {r.shift: r for r in doc.rows}
	for given in rows or []:
		row = by_shift.get(given.get("shift"))
		if not row:
			frappe.throw(f"{given.get('shift')!r} is not a shift in {doc.name}.")
		hours = frappe.utils.flt(given.get("hours", row.hours))
		cycles = frappe.utils.cint(given.get("cycles", row.cycles))
		each = given.get("hours_per_cycle")
		each = frappe.utils.flt(each) if each not in (None, "") else (round(hours / cycles, 4) if cycles else 0.0)
		if hours < 0 or cycles < 0 or each < 0:
			frappe.throw(f"{row.shift}: hours, cycles and hours per cycle cannot be negative.")
		if hours > 0 and (cycles < 1 or each <= 0):
			frappe.throw(f"{row.shift}: give at least one cycle and its hours for {hours:g} h.")
		row.hours, row.cycles, row.hours_per_cycle = hours, cycles, each
		row.edited = 1 if _is_edited(row, settings) else 0
	windows = _totals(doc, settings)
	_relay(doc, settings, windows)
	doc.save(ignore_permissions=True)
	frappe.db.commit()
	return {**_payload(doc, settings), **_refresh_today(doc)}


TODAY_SAVEPOINT = "irr_weekplan_today"


def _refresh_today(doc):
	"""When the plan's week holds today, rebuild today's run sheet for its farm so
	the edit or approval reaches it (acted-on rows are kept). Runs after the plan
	is committed; a failure is logged and reported, never undoes the plan.

	rebuild_balance first, then the savepoint: BA.rebuild COMMITs, which would
	release a savepoint taken before it."""
	today = _today()
	start = frappe.utils.getdate(doc.week_start)
	if not (start <= today <= start + datetime.timedelta(days=6)):
		return {"today_updated": False, "today_note": ""}
	RS.rebuild_balance(doc.farm, today)
	frappe.db.savepoint(TODAY_SAVEPOINT)
	try:
		RS.build_sheet(doc.farm, today, rebuild=False)
	except Exception:
		trace = frappe.get_traceback()
		try:
			frappe.db.rollback(save_point=TODAY_SAVEPOINT)
		except Exception:
			pass  # the savepoint went with a commit; nothing of ours to undo
		frappe.log_error(title="Upande Irrigation — today's run sheet after week plan change failed", message=trace)
		return {"today_updated": False,
		        "today_note": f"Plan saved, but today's run sheet ({today}) could not be updated — regenerate it on Today."}
	frappe.db.commit()
	return {"today_updated": True, "today_note": f"Today's run sheet ({today}) was rebuilt from this plan."}


def _override_stage(plan, stage_pct, settings):
	"""Re-size every row from the plan's stored et_crop_mm / rain_mm / kc at
	`stage_pct`. A plan short of weather stays at 0 h."""
	if stage_pct < 0:
		frappe.throw("Stage % cannot be negative.")
	plan.stage_pct, plan.stage_overridden = stage_pct, 1
	cfg = {**settings, "et_crop_coefficient": float(plan.kc or settings["et_crop_coefficient"])}
	agg = {"days": plan.weather_days, "et_crop_mm": float(plan.et_crop_mm or 0), "rainfall_mm": float(plan.rain_mm or 0)}
	ok = int(plan.weather_days or 0) >= int(settings["min_weather_days"])
	if ok:
		plan.deficit_mm = demand.demand(agg, 0, {**cfg, "stage_pct": stage_pct})["week_deficit_mm"]
	for r in plan.rows:
		if ok:
			sp = W.shift_plan(agg, float(r.mm_hr or 0), float(r.coverage_pct or 0), stage_pct, cfg)
			computed, cycles, each = sp["computed_hours"], sp["cycles"], sp["hours_per_cycle"]
		else:
			computed, cycles, each = 0.0, 0, 0.0
		r.computed_hours = computed
		if not r.edited:
			r.hours, r.cycles, r.hours_per_cycle = computed, cycles, each
		r.edited = 1 if _is_edited(r, settings) else 0


@frappe.whitelist(methods=["POST"])
def approve(plan):
	frappe.only_for(MANAGERS)
	doc = frappe.get_doc(PLAN, plan)
	doc.check_permission("write")  # role gate above; this applies User Permissions (Farm)
	settings = _settings()
	doc.update({"status": "Approved", "approved_by": frappe.session.user,
	            "approved_at": frappe.utils.now_datetime(), "not_approved_used": 0})
	windows = _totals(doc, settings)
	_relay(doc, settings, windows)
	doc.save(ignore_permissions=True)
	frappe.db.commit()
	return {**_payload(doc, settings), **_refresh_today(doc)}


@frappe.whitelist(methods=["GET"])
def get(farm=None, week_start=None):
	frappe.only_for(READERS)
	week_start = _week_start(week_start)
	filters = {"week_start": week_start}
	if farm:
		filters["farm"] = farm
	settings = _settings()
	# get_list, not get_all: the user's User Permissions (Farm) decide which plans show
	names = frappe.get_list(PLAN, filters=filters, fields=["name"], order_by="section asc")
	plans = []
	for n in names:
		doc = frappe.get_doc(PLAN, n.name)
		doc.check_permission("read")
		plans.append(_payload(doc, settings))
	return {"week_start": str(week_start), "plans": plans}


def plan_for(section, on):
	"""The section's plan for the week containing `on`, or None."""
	on = frappe.utils.getdate(on)
	monday = on - datetime.timedelta(days=on.weekday())
	name = frappe.db.get_value(PLAN, {"section": section, "week_start": monday})
	return frappe.get_doc(PLAN, name) if name else None


def today_requests(plan, on, counted):
	"""What each shift still needs today: its weekly hours less what already ran
	(`counted`) and less the preview cycles still to come after `on`. Cut into
	cycles of at most hours_per_cycle; `cycle_hours` sums to the remainder."""
	if isinstance(plan, str):
		plan = frappe.get_doc(PLAN, plan)
	on = frappe.utils.getdate(on)
	counted = counted or {}
	later = {}
	for c in plan.get("cycles") or []:
		if c.status == W.PLACED and c.planned_start and frappe.utils.get_datetime(c.planned_start).date() > on:
			later[c.shift] = later.get(c.shift, 0.0) + float(c.planned_hours or 0)
	out = []
	for r in plan.rows:
		remaining = round(float(r.hours or 0) - float(counted.get(r.shift) or 0) - later.get(r.shift, 0.0), 4)
		# Runs keep hours to 2 places, so a finished shift can leave a few
		# thousandths of an hour behind; less than one run's precision is done.
		if remaining < RUN_PRECISION_H:
			continue
		size = float(r.hours_per_cycle or 0) or remaining
		cycles = max(1, math.ceil(remaining / size - EPS))
		pieces = [round(size, 4)] * (cycles - 1)
		pieces.append(round(remaining - size * (cycles - 1), 4))
		out.append({"plan": plan.name, "section": plan.section, "shift": r.shift, "hours": remaining,
		            "cycles": cycles, "hours_per_cycle": round(min(size, remaining), 4), "cycle_hours": pieces})
	return out
