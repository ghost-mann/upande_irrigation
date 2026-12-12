"""The week's hours and where they go on the lanes. Pure: no database, no clock.

The measured week is the Saturday-to-Friday that closed before the planned Monday.
Placement spreads each shift's cycles over parallel lanes (pumps/valves running at
once) inside the run windows, never letting a cycle straddle a window's end.
"""

import datetime

from upande_irrigation.engine import allocate, demand

PLACED = "Planned"
NOT_PLACED = "Not placed"
FULL_REASON = "run windows full this week"


def measured_week(week_start):
	"""Saturday 9 days before ... Friday 3 days before the Monday week_start."""
	return (
		week_start - datetime.timedelta(days=9),
		week_start - datetime.timedelta(days=3),
	)


def stage_for(stages, on):
	"""The stage row with the latest from_date on or before `on`, else None."""
	best = None
	for row in stages or []:
		start = row.get("from_date")
		if start is None or start > on:
			continue
		if best is None or start > best["from_date"]:
			best = row
	return best


def shift_plan(agg, rate_mm_hr, coverage_pct, stage_pct, settings):
	"""Hours, cycles and deficit for one shift from the measured week."""
	merged = {
		**settings,
		"default_application_rate_mm_hr": rate_mm_hr,
		"default_irrigation_coverage": coverage_pct,
		"stage_pct": stage_pct,
	}
	d = demand.demand(agg, 0, merged)
	hours = d["required_hours"]
	cycles, each = allocate.cycle_plan(hours, settings)
	return {
		"computed_hours": hours,
		"cycles": cycles,
		"hours_per_cycle": each,
		"deficit_mm": d["week_deficit_mm"],
		"clean_et_crop_mm": d["clean_et_crop_mm"],
	}


def _earliest(lane_busy, windows, earliest, length):
	"""Earliest start >= earliest where `length` fits wholly inside one window and
	clear of every busy interval on the lane; None if nowhere."""
	for w_start, w_end in windows:
		cand = max(w_start, earliest)
		moved = True
		while moved:
			moved = False
			for b_start, b_end in lane_busy:
				if b_start < cand + length and cand < b_end:
					cand = b_end
					moved = True
		if cand + length <= w_end:
			return cand
	return None


def _cycles(s):
	return len(s["cycle_hours"]) if s.get("cycle_hours") else int(s.get("cycles") or 0)


def place(shifts, windows, lanes, rest_hours, busy=(), not_before=None):
	"""Lay every shift's cycles onto lanes, round-robin by cycle number.

	A shift may give `cycle_hours` (one length per cycle); then it has
	len(cycle_hours) cycles and cycle i runs cycle_hours[i - 1] hours. Otherwise it
	has `cycles` cycles of `hours_per_cycle` each."""
	windows = sorted(windows)
	rest = datetime.timedelta(hours=float(rest_hours or 0))
	lane_busy = {n: [] for n in range(1, max(1, int(lanes)) + 1)}
	for b_start, b_end, lane in busy or ():
		lane_busy.setdefault(lane, []).append((b_start, b_end))

	prev_end = {}
	out = []
	rounds = max((_cycles(s) for s in shifts), default=0)
	for cycle_no in range(1, rounds + 1):
		for s in shifts:
			if cycle_no > _cycles(s):
				continue
			hours = float(s["cycle_hours"][cycle_no - 1] if s.get("cycle_hours") else s.get("hours_per_cycle") or 0)
			length = datetime.timedelta(hours=hours)
			earliest = not_before
			if s["shift"] in prev_end:
				floor = prev_end[s["shift"]] + rest
				earliest = floor if earliest is None else max(earliest, floor)
			if earliest is None:
				earliest = datetime.datetime.min

			best = None
			for lane in sorted(lane_busy):
				start = _earliest(lane_busy[lane], windows, earliest, length)
				if start is not None and (best is None or start < best[0]):
					best = (start, lane)

			row = {"shift": s["shift"], "cycle_no": cycle_no, "planned_hours": hours}
			if best is None:
				out.append({**row, "lane": None, "planned_start": None, "planned_end": None,
				            "status": NOT_PLACED, "reason": FULL_REASON})
				continue
			start, lane = best
			end = start + length
			lane_busy[lane].append((start, end))
			prev_end[s["shift"]] = end
			out.append({**row, "lane": lane, "planned_start": start, "planned_end": end,
			            "status": PLACED, "reason": ""})
	return out
