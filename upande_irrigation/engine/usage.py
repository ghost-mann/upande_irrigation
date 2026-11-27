"""Usage per period for the Water & Energy charts. Pure: no database.

A meter reading's units cover every day since the previous reading on the same
meter, so they are spread evenly over those days (and marked as spread). A
reading taken the day after the previous one, or a meter's first reading, books
to its own day. A period with nothing booked is None, never 0: "nothing logged"
and "nothing used" are different facts.
"""

import calendar
import datetime as dt

MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _d(v):
	if isinstance(v, dt.datetime):
		return v.date()
	if isinstance(v, dt.date):
		return v
	return dt.date.fromisoformat(str(v)[:10])


def granularity(days):
	days = int(days)
	return "day" if days <= 62 else "week" if days <= 366 else "month"


def slot_key(day, gran):
	day = _d(day)
	if gran == "day":
		return day.isoformat()
	if gran == "week":
		return (day - dt.timedelta(days=day.weekday())).isoformat()
	return day.strftime("%Y-%m")


def slots(start, end, gran):
	"""[(key, label, days_in_slot_within_range)] from start to end inclusive."""
	start, end = _d(start), _d(end)
	out, seen = [], {}
	day = start
	while day <= end:
		k = slot_key(day, gran)
		if k not in seen:
			if gran == "day":
				label = f"{day.day} {MON[day.month - 1]}"
			elif gran == "week":
				mon = _d(k)
				label = f"{mon.day} {MON[mon.month - 1]}"
			else:
				label = f"{MON[day.month - 1]} {str(day.year)[2:]}"
			seen[k] = len(out)
			out.append([k, label, 0])
		out[seen[k]][2] += 1
		day += dt.timedelta(days=1)
	return [tuple(s) for s in out]


def spread(readings, start, end):
	"""{iso_day: (units, spread_days)} for days within [start, end].

	`readings`: [{date, units}] for ONE meter, any order; pass the latest reading
	before `start` too, so the first reading in range knows where its span began.
	Several readings on one day add up."""
	start, end = _d(start), _d(end)
	per_day = {}
	for r in readings:
		if r.get("units") is None:
			continue
		day = _d(r["date"])
		per_day[day] = per_day.get(day, 0.0) + float(r["units"])
	out = {}
	prev = None
	for day in sorted(per_day):
		units = per_day[day]
		gap = (day - prev).days if prev else 1
		n = max(1, gap)
		for i in range(n):
			d = day - dt.timedelta(days=i)
			if start <= d <= end:
				u, _ = out.get(d.isoformat(), (0.0, 1))
				out[d.isoformat()] = (u + units / n, n)
		prev = day
	return out


def direct(rows, field, start, end):
	"""{iso_day: (sum, 1)} for session records (transfers) that belong to their own day."""
	start, end = _d(start), _d(end)
	out = {}
	for r in rows:
		v = r.get(field)
		if v is None:
			continue
		day = _d(r["date"])
		if start <= day <= end:
			u, _ = out.get(day.isoformat(), (0.0, 1))
			out[day.isoformat()] = (u + float(v), 1)
	return out


def bucket(daily, slot_list, gran):
	"""(values, spread_flags) per slot from a {iso_day: (units, spread_days)} map."""
	vals = [None] * len(slot_list)
	flags = [False] * len(slot_list)
	idx = {s[0]: i for i, s in enumerate(slot_list)}
	for day, (units, n) in daily.items():
		i = idx.get(slot_key(day, gran))
		if i is None:
			continue
		vals[i] = (vals[i] or 0.0) + units
		flags[i] = flags[i] or n > 1
	return [None if v is None else round(v, 2) for v in vals], flags


def ratio(a, b, places=2):
	return [round(x / y, places) if x is not None and y else None for x, y in zip(a, b)]


def add(*series):
	"""Slot-wise sum; None only where every series is None."""
	out = []
	for vals in zip(*series):
		got = [v for v in vals if v is not None]
		out.append(round(sum(got), 2) if got else None)
	return out


def targets(weekly, slot_list):
	"""A weekly target scaled to each slot's length (a day is 1/7 of it)."""
	if not weekly:
		return None
	return [round(float(weekly) * s[2] / 7, 2) for s in slot_list]


def days_in_month(key):
	y, m = map(int, key.split("-"))
	return calendar.monthrange(y, m)[1]
