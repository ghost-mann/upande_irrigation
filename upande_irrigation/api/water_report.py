"""Weekly water-requirements email: one per farm with active shifts.

Worked out the way the farm's "2026 Lokitela Avo water requirements and scheduling"
sheet does, through the planner's own engine (engine/weekly.shift_plan), so the
email and the week plan can never disagree on method:

  ET crop (Sat–Fri) × Kc × stage %  → ETc;  deficit = max(0, ETc − rain)
  hrs/shift = deficit ÷ mm/h × coverage   (23 HA shifts carry coverage 100 %)

The irrigation week is the Monday after the measured Saturday–Friday. The
scheduled job runs Monday 06:00 and reports the week starting that day.

Settings (Irrigation Settings → Weekly water report): send_water_report,
water_report_recipients (one address per line), water_report_sender (optional).
"""

import datetime

import frappe
from frappe.utils import add_days, fmt_money, formatdate, get_url, getdate

from upande_irrigation import shifts as S
from upande_irrigation.api import weekplan as WP
from upande_irrigation.engine import demand
from upande_irrigation.engine import weekly as W

TREND_WEEKS = 8
MANAGERS = ("System Manager", "Agriculture Manager")

# ---- theme tokens (Upande UFD set, upande_core/public/css/access.css)
INK, INK3, INK4, MUTE, FAINT = "#0a0a0a", "#3a3a34", "#5a5a52", "#8a8780", "#b8b6ae"
BG, SURF, WHITE, HAIR = "#f4f3ef", "#fafaf6", "#ffffff", "#e9e8e3"
GOLD, GOLD100 = "#d9a514", "#f7edcd"
WATER, WATER100, WARN, F_WARN, OK = "#1f5f8b", "#e3eef6", "#8a5a10", "#f8ead2", "#3f8f4f"
FONT = "Poppins,-apple-system,'Segoe UI',Arial,sans-serif"
LOGO_PATH = "/files/kaitet-limited-badge.png"


def _monday(d=None):
	d = getdate(d) if d else getdate()
	return d - datetime.timedelta(days=d.weekday())


def _label(section):
	# "70HA_SECTION - KL" -> "70 HA"
	return (section or "").split(" - ")[0].replace("_SECTION", "").replace("HA", " HA").strip()


def _num(v, places=1):
	return "&ndash;" if v is None else fmt_money(v, precision=places)


# ------------------------------------------------------------------ data


def build(farm, monday=None):
	"""Everything the email shows for `farm` and the irrigation week starting `monday`."""
	monday = _monday(monday)
	settings = WP._settings()
	m_from, m_to = W.measured_week(monday)
	sections, _ = WP._farm_sections(farm)
	rows = S.rows_once()

	readings = sorted(WP._readings(farm, m_from, m_to), key=lambda r: getdate(r.date))
	agg = demand.aggregate(readings)
	ok, why = demand.is_plannable(agg, settings)

	blocks = {r.block for r in rows if r.block and r.farm == farm}
	area = {
		b.block: float(b.area_ha or 0)
		for b in frappe.get_all(
			"Irrigation Block Profile",
			filters={"block": ["in", list(blocks) or [""]]},
			fields=["block", "area_ha"],
		)
	}
	plans = {
		p.section: p
		for p in frappe.get_all(
			"Irrigation Week Plan",
			filters={"farm": farm, "week_start": monday},
			fields=["name", "section", "status", "planned_hours"],
		)
	}

	out, in_shifts = [], {}
	for section in sorted(sections, key=_label):
		stages = frappe.get_all(
			"Irrigation Season Stage",
			filters={"section": section},
			fields=["stage", "stage_pct", "from_date"],
		)
		stage = W.stage_for(stages, monday)
		pct = float(stage["stage_pct"]) if stage else 100.0
		shift_rows, sec_blocks = [], set()
		for shift in sections[section]:
			o = S.shift_overrides(shift, rows)
			rate = o["application_rate_mm_hr"] or settings["default_application_rate_mm_hr"]
			cov = o["irrigation_coverage"] or settings["default_irrigation_coverage"]
			sp = W.shift_plan(agg, rate, cov, pct, settings)
			hours = sp["computed_hours"] if ok else 0.0
			cycles = sp["cycles"] if ok else 0
			mine = sorted({r.block for r in rows if r.shift == shift and r.block})
			for b in mine:
				in_shifts.setdefault(b, []).append(shift)
			sec_blocks.update(mine)
			shift_rows.append(
				{
					"shift": shift,
					"blocks": mine,
					"ha": sum(area.get(b, 0.0) for b in mine),
					"rate": rate,
					"cov": cov,
					"deficit": sp["deficit_mm"] if ok else 0.0,
					"hours": hours,
					"cycles": cycles,
					"per_cycle": hours / cycles if cycles else 0.0,
				}
			)
		ha = sum(area.get(b, 0.0) for b in sec_blocks)
		deficit = shift_rows[0]["deficit"] if shift_rows else 0.0
		cov0 = shift_rows[0]["cov"] if shift_rows else 0.0
		hours = [s["hours"] for s in shift_rows]
		top = max(shift_rows, key=lambda s: s["hours"]) if shift_rows else None
		out.append(
			{
				"section": section,
				"label": _label(section),
				"ha": ha,
				"shifts": shift_rows,
				"rates": sorted({s["rate"] for s in shift_rows}),
				"covs": sorted({s["cov"] for s in shift_rows}),
				"pct": pct,
				"stage": stage["stage"] if stage else WP.NO_STAGE,
				"deficit": deficit,
				"per": max(hours) if hours else 0.0,
				"min": min(hours) if hours else 0.0,
				"cycles": top["cycles"] if top else 0,
				"per_cycle": top["per_cycle"] if top else 0.0,
				"total": sum(hours),
				# water needed: deficit × coverage share × area, each block once (1 mm on 1 ha = 10 m³)
				"m3": deficit * cov0 / 100.0 * ha * 10,
				"plan": plans.get(section),
			}
		)

	kc = settings["et_crop_coefficient"]
	etc = agg["et_crop_mm"] * kc
	trend = _trend(farm, monday, settings, out)
	return {
		"farm": farm,
		"monday": monday,
		"sunday": monday + datetime.timedelta(days=6),
		"m_from": m_from,
		"m_to": m_to,
		"irr_week": monday.isocalendar()[1],
		"meas_week": (m_from + datetime.timedelta(days=2)).isocalendar()[1],
		"settings": settings,
		"kc": kc,
		"ok": ok,
		"why": why,
		"agg": agg,
		"readings": readings,
		"etc": etc,
		"deficit": max(0.0, etc - agg["rainfall_mm"]) if ok else 0.0,
		"sections": out,
		"twice": {b: s for b, s in sorted(in_shifts.items()) if len(s) > 1},
		"tot_ha": sum(o["ha"] for o in out),
		"tot_hours": sum(o["total"] for o in out),
		"tot_m3": sum(o["m3"] for o in out),
		"trend": trend,
	}


def _trend(farm, monday, settings, sections):
	"""The last TREND_WEEKS irrigation weeks at 100 % stage, one column per rate/coverage pair in use."""
	pairs = []
	for o in sections:
		for s in o["shifts"]:
			p = (s["rate"], s["cov"])
			if p not in pairs:
				pairs.append(p)
	start = monday - datetime.timedelta(days=7 * (TREND_WEEKS - 1))
	readings = WP._readings(farm, W.measured_week(start)[0], W.measured_week(monday)[1])
	out = []
	for i in range(TREND_WEEKS):
		irr = start + datetime.timedelta(days=7 * i)
		a, b = W.measured_week(irr)
		agg = demand.aggregate([r for r in readings if a <= getdate(r.date) <= b])
		ok, _ = demand.is_plannable(agg, settings)
		hours = [
			W.shift_plan(agg, p[0], p[1], 100, settings)["computed_hours"] if ok else None for p in pairs
		]
		etc = agg["et_crop_mm"] * settings["et_crop_coefficient"]
		out.append(
			{
				"irr": irr,
				"from": a,
				"to": b,
				"days": agg["days"],
				"ok": ok,
				"et": agg["et_crop_mm"],
				"etc": etc,
				"rain": agg["rainfall_mm"],
				"deficit": max(0.0, etc - agg["rainfall_mm"]),
				"hours": hours,
			}
		)
	return {
		"pairs": pairs,
		"weeks": out,
		"labels": [
			", ".join(o["label"] for o in sections if any((s["rate"], s["cov"]) == p for s in o["shifts"]))
			for p in pairs
		],
	}


# ------------------------------------------------------------------ render


def _h3(title, eyebrow):
	return (
		f'<tr><td style="padding:26px 28px 8px 28px"><div style="font-size:10px;letter-spacing:2px;text-transform:uppercase;color:{MUTE}">'
		f'<span style="color:{GOLD}">&#9472;&#9472;</span>&nbsp; {eyebrow}</div>'
		f'<div style="font-size:18px;font-weight:600;color:{INK};margin-top:4px">{title}</div></td></tr>'
	)


def _body(inner):
	return '<tr><td style="padding:4px 28px 4px 28px">' + inner + "</td></tr>"


TABLE = (
	'<table cellpadding="6" cellspacing="0" border="0" width="100%" '
	f'style="border-collapse:collapse;font-size:12px;font-family:{FONT};color:{INK3}">'
)


def _th(cols, first_left=1):
	cells = "".join(
		'<th align="{}" style="color:{};font-weight:500;font-size:11px;letter-spacing:.3px">{}</th>'.format(
			"left" if i < first_left else "right", SURF, c
		)
		for i, c in enumerate(cols)
	)
	return f'<tr bgcolor="{INK}">{cells}</tr>'


def _td(v, left=False, bold=False, color=None, bg=None):
	st = f"border-bottom:1px solid {HAIR}"
	if bold:
		st += ";font-weight:600"
	if color:
		st += f";color:{color}"
	return '<td align="{}"{} style="{}">{}</td>'.format(
		"left" if left else "right", (f' bgcolor="{bg}"') if bg else "", st, v
	)


def _tile(label, value, unit, note, color):
	return (
		f'<td width="25%" valign="top" style="padding:6px"><table width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{WHITE}" '
		f'style="background:{WHITE};border-radius:14px;border:1px solid {HAIR}"><tr><td style="padding:14px">'
		f'<div style="font-size:10px;letter-spacing:1.6px;text-transform:uppercase;color:{MUTE}">{label}</div>'
		f'<div style="margin-top:6px"><b style="color:{color};font-size:22px">{value}</b> <span style="color:{INK4};font-size:12px">{unit}</span></div>'
		f'<div style="font-size:11px;color:{MUTE};margin-top:2px">{note}</div></td></tr></table></td>'
	)


def render(d):
	"""The email body for build()'s result."""
	f = lambda x, fmt: formatdate(x, fmt)  # noqa: E731
	agg, st = d["agg"], d["settings"]
	H = [
		f'<table width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{BG}" style="background:{BG};font-family:{FONT}"><tr><td align="center" style="padding:24px 10px">',
		f'<table width="760" cellpadding="0" cellspacing="0" border="0" bgcolor="{SURF}" style="max-width:760px;width:100%;background:{SURF};border-radius:18px;overflow:hidden;font-family:{FONT};color:{INK3};font-size:13px;line-height:1.55">',
	]
	H.append(
		'<tr><td bgcolor="{}" style="background:{};background-image:linear-gradient(135deg,#0a0a0a 0%,#3a3a34 100%);padding:24px 28px">'
		'<table width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
		'<td width="72" valign="middle"><img src="{}" width="64" height="64" alt="" style="display:block;border-radius:50%;background:#ffffff"></td>'
		'<td valign="middle" style="padding-left:14px">'
		'<div style="font-size:10px;letter-spacing:2.2px;text-transform:uppercase;color:{}">Upande &middot; Irrigation</div>'
		'<div style="font-size:22px;font-weight:600;color:{};line-height:1.25">Week {} water requirements</div>'
		'<div style="font-size:12px;color:{}">{} &middot; irrigate {} &ndash; {} &middot; measured {} &ndash; {} (wk {})</div>'
		"</td></tr></table></td></tr>"
		'<tr><td height="3" bgcolor="{}" style="background:{};background-image:linear-gradient(90deg,#a87d0d 0%,#edc23c 100%);font-size:0;line-height:0">&nbsp;</td></tr>'.format(
			INK,
			INK,
			get_url(LOGO_PATH),
			FAINT,
			SURF,
			d["irr_week"],
			FAINT,
			d["farm"],
			f(d["monday"], "EEE dd MMM"),
			f(d["sunday"], "EEE dd MMM yyyy"),
			f(d["m_from"], "EEE dd MMM"),
			f(d["m_to"], "EEE dd MMM"),
			d["meas_week"],
			GOLD,
			GOLD,
		)
	)

	tiles = [
		_tile("ET crop", _num(agg["et_crop_mm"]), "mm", "pan &times; 0.95, {} days".format(agg["days"]), INK),
		_tile("Crop need (ETc)", _num(d["etc"]), "mm", "ET crop &times; Kc {}".format(d["kc"]), INK),
		_tile("Rain", _num(agg["rainfall_mm"]), "mm", "Sat &ndash; Fri", WATER),
		_tile(
			"Deficit",
			_num(d["deficit"]),
			"mm",
			"ETc &minus; rain, at 100 % stage",
			WARN if d["deficit"] > 0 else OK,
		),
	]
	H.append(
		'<tr><td style="padding:18px 22px 0 22px"><table width="100%" cellpadding="0" cellspacing="0" border="0"><tr>{}</tr></table></td></tr>'.format(
			"".join(tiles)
		)
	)

	if not d["ok"]:
		H.append(
			_body(
				'<div style="background:{};color:{};padding:10px 12px;border-radius:10px;margin-top:10px">'
				"<b>Not enough weather to plan from:</b> {}. Hours show 0 until the missing days are entered.</div>".format(
					F_WARN, WARN, d["why"]
				)
			)
		)

	secs = d["sections"]
	H.append(_h3("What to run this week", "Week {}".format(d["irr_week"])))
	if not secs:
		H.append(_body("<p style='margin:0'>No active shifts are set up for {}.</p>".format(d["farm"])))
	elif d["ok"] and d["deficit"] > 0:
		groups = {}
		for o in secs:
			groups.setdefault(round(o["per"], 2), []).append(o["label"])
		parts = [
			"<b>{} h</b> per shift on {}".format(_num(h, 2), ", ".join(names)) for h, names in groups.items()
		]
		H.append(
			_body(
				'<p style="margin:0">Irrigate {}: <b>{} h</b> of shift time in all, about <b>{} m&sup3;</b> of water over {} ha.</p>'.format(
					" and ".join(parts), _num(d["tot_hours"]), _num(d["tot_m3"], 0), _num(d["tot_ha"])
				)
			)
		)
	elif d["ok"]:
		H.append(
			_body(
				'<p style="margin:0">Rain ({} mm) met the crop need ({} mm). <b>No irrigation required</b> this week.</p>'.format(
					_num(agg["rainfall_mm"]), _num(d["etc"])
				)
			)
		)

	if secs:
		t = [
			TABLE,
			_th(
				[
					"Section",
					"Ha",
					"Shifts",
					"mm/h",
					"Coverage",
					"Stage",
					"Deficit mm",
					"Hrs/shift",
					"Cycles",
					"Hrs/cycle",
					"Shift hrs",
					"Water m&sup3;",
				]
			),
		]
		for o in secs:
			per = (
				_num(o["per"], 2)
				if abs(o["per"] - o["min"]) < 0.005
				else "{}&ndash;{}".format(_num(o["min"], 2), _num(o["per"], 2))
			)
			t.append(
				"<tr>"
				+ _td(o["label"], True, True, INK)
				+ _td(_num(o["ha"]))
				+ _td(len(o["shifts"]))
				+ _td(" / ".join(_num(x, 2) for x in o["rates"]))
				+ _td(" / ".join(f"{x:.0f}%" for x in o["covs"]))
				+ _td(f"{o['pct']:.0f}%")
				+ _td(_num(o["deficit"], 2))
				+ _td(per, bold=True, color=WATER, bg=WATER100)
				+ _td(o["cycles"])
				+ _td(_num(o["per_cycle"], 2))
				+ _td(_num(o["total"]))
				+ _td(_num(o["m3"], 0))
				+ "</tr>"
			)
		t.append(
			f'<tr bgcolor="{GOLD100}">'
			+ _td("All sections", True, True, INK)
			+ _td(_num(d["tot_ha"]), bold=True)
			+ _td(sum(len(o["shifts"]) for o in secs), bold=True)
			+ _td("") * 7
			+ _td(_num(d["tot_hours"]), bold=True)
			+ _td(_num(d["tot_m3"], 0), bold=True)
			+ "</tr></table>"
		)
		t.append(
			'<div style="font-size:11px;color:{};margin-top:6px">Hrs/shift = deficit &divide; mm/h &times; coverage, as in the scheduling sheet '
			"(the 23 HA tab uses no coverage, so its shifts carry 100 %). Cycles: one if a shift needs {} h or less, otherwise {}. "
			"Water = deficit &times; coverage &times; area &times; 10 m&sup3;/ha/mm, each block counted once.</div>".format(
				MUTE, _num(st.get("auto_cycle_threshold_hrs"), 0), st.get("cycles_when_above_threshold")
			)
		)
		H.append(_body("".join(t)))

	if d["twice"]:
		H.append(
			_body(
				'<div style="font-size:11px;color:{};background:{};padding:8px 10px;border-radius:10px;margin-top:8px">'
				"<b>{} block(s) appear in two shifts</b>, most likely split across two valves: {}. If a shift waters the whole block rather than its part, that block gets water twice.</div>".format(
					WARN,
					F_WARN,
					len(d["twice"]),
					"; ".join(
						"{} ({})".format(b.split(" - ")[0].title(), " + ".join(s))
						for b, s in d["twice"].items()
					),
				)
			)
		)

	if any(o["plan"] for o in secs):
		t, flag = (
			[TABLE, _th(["Section", "Week plan", "Status", "Planned hrs", "Sheet hrs", "Difference"])],
			False,
		)
		for o in secs:
			p = o["plan"]
			if not p:
				t.append(
					"<tr>"
					+ _td(o["label"], True, True, INK)
					+ _td("none yet")
					+ _td("")
					+ _td("")
					+ _td(_num(o["total"]))
					+ _td("")
					+ "</tr>"
				)
				continue
			diff = float(p.planned_hours or 0) - o["total"]
			off = abs(diff) > max(0.5, 0.05 * o["total"])
			flag = flag or off
			t.append(
				"<tr>"
				+ _td(o["label"], True, True, INK)
				+ _td(p.name)
				+ _td(p.status)
				+ _td(_num(p.planned_hours))
				+ _td(_num(o["total"]))
				+ _td(
					("+" if diff > 0 else "") + _num(diff),
					bold=off,
					color=WARN if off else OK,
					bg=F_WARN if off else None,
				)
				+ "</tr>"
			)
		t.append("</table>")
		if flag:
			t.append(
				f'<div style="font-size:11px;color:{WARN};margin-top:6px">The week plan differs from the sheet figure: it was made before the '
				"planner used the sheet rule, or its hours were edited. Re-lay or edit the plan if the sheet hours are what should run.</div>"
			)
		H.append(_h3("Against the week plan", "Check"))
		H.append(_body("".join(t)))

	H.append(
		_h3(
			"Weather, {} &ndash; {}".format(f(d["m_from"], "dd MMM"), f(d["m_to"], "dd MMM")),
			"Measured week {}".format(d["meas_week"]),
		)
	)
	t = [TABLE, _th(["Day", "ET pan mm", "ET crop mm", "Rain mm"])]
	for r in d["readings"]:
		t.append(
			"<tr>"
			+ _td(f(r.date, "EEE dd MMM"), True)
			+ _td(_num(r.et_pan, 2))
			+ _td(_num(r.et_crop, 2))
			+ _td(_num(r.rainfall_mm), color=WATER if (r.rainfall_mm or 0) > 0 else None)
			+ "</tr>"
		)
	t.append(
		f'<tr bgcolor="{GOLD100}">'
		+ _td("Week", True, True, INK)
		+ _td("")
		+ _td(_num(agg["et_crop_mm"], 2), bold=True)
		+ _td(_num(agg["rainfall_mm"]), bold=True)
		+ "</tr></table>"
	)
	t.append(
		'<div style="font-size:11px;color:{};margin-top:6px">ET pan = rain + cups &times; 0.5; ET crop = ET pan &times; 0.95 (Weather Reading, {}).</div>'.format(
			MUTE, d["farm"]
		)
	)
	H.append(_body("".join(t)))

	tr = d["trend"]
	if tr["pairs"]:
		H.append(_h3(f"Last {TREND_WEEKS} weeks", "Trend"))
		t = [
			TABLE,
			_th(
				["Irrigation week", "Measured", "ET crop", "ETc", "Rain", "Deficit"]
				+ [f"Hrs/shift {lbl}" for lbl in tr["labels"]]
			),
		]
		for w in tr["weeks"]:
			cur = w["irr"] == d["monday"]
			bg = GOLD100 if cur else None
			t.append(
				"<tr>"
				+ _td(
					"Wk {} &middot; {}".format(w["irr"].isocalendar()[1], f(w["irr"], "dd MMM")),
					True,
					cur,
					INK,
					bg,
				)
				+ _td(
					"{}&ndash;{}{}".format(
						f(w["from"], "dd MMM"),
						f(w["to"], "dd MMM"),
						"" if w["ok"] else " ({} d)".format(w["days"]),
					),
					bg=bg,
					color=None if w["ok"] else WARN,
				)
				+ _td(_num(w["et"]), bg=bg)
				+ _td(_num(w["etc"]), bg=bg)
				+ _td(_num(w["rain"]), bg=bg, color=WATER if w["rain"] > 0 else None)
				+ _td(_num(w["deficit"]), bg=bg)
				+ "".join(_td(_num(h, 2), bold=True, bg=bg) for h in w["hours"])
				+ "</tr>"
			)
		t.append("</table>")
		t.append(
			'<div style="font-size:11px;color:{};margin-top:6px">At 100 % stage: {}. A week with fewer than {} readings shows no hours.</div>'.format(
				MUTE,
				"; ".join(f"{_num(p[0], 2)} mm/h &times; {p[1]:.0f} %" for p in tr["pairs"]),
				st["min_weather_days"],
			)
		)
		H.append(_body("".join(t)))

	H.append(
		'<tr><td style="padding:18px 28px 22px 28px;border-top:1px solid {}"><table width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
		'<td style="font-size:11px;color:{}">Source: Weather Reading, Irrigation Scheduler shifts, Irrigation Season Stage, Irrigation Block Profile, '
		"Irrigation Week Plan. Method from the 2026 Lokitela Avo water requirements and scheduling sheet. Generated {}.</td>"
		'<td align="right" style="font-size:11px;color:{};font-weight:600;white-space:nowrap;padding-left:12px">Powered by Upande</td>'
		"</tr></table></td></tr></table></td></tr></table>".format(
			HAIR, MUTE, f(getdate(), "dd MMM yyyy"), INK4
		)
	)
	return "\n".join(H)


def to_csv(d):
	"""One row per shift."""
	lines = ["Section,Shift,Blocks,Ha,mm/h,Coverage %,Stage %,Deficit mm,Hrs/shift,Cycles,Hrs/cycle"]
	for o in d["sections"]:
		for s in o["shifts"]:
			vals = [
				o["label"],
				s["shift"],
				" + ".join(s["blocks"]),
				round(s["ha"], 2),
				s["rate"],
				s["cov"],
				o["pct"],
				round(s["deficit"], 2),
				round(s["hours"], 2),
				s["cycles"],
				round(s["per_cycle"], 2),
			]
			lines.append(",".join('"{}"'.format(str(v).replace('"', "'")) for v in vals))
	return "\n".join(lines)


def subject(d):
	return "{} avocado – Week {} water requirements ({} – {})".format(
		d["farm"], d["irr_week"], formatdate(d["monday"], "dd MMM"), formatdate(d["sunday"], "dd MMM")
	)


# ------------------------------------------------------------------ sending


def recipients():
	raw = frappe.get_cached_doc("Irrigation Settings").get("water_report_recipients") or ""
	return [e.strip() for e in raw.replace(",", "\n").splitlines() if e.strip()]


def send(farm, monday=None, to=None):
	d = build(farm, monday)
	to = to or recipients()
	if not to:
		return None
	sender = frappe.get_cached_doc("Irrigation Settings").get("water_report_sender") or None
	frappe.sendmail(
		recipients=to,
		sender=sender,
		subject=subject(d),
		message=render(d),
		attachments=[
			{
				"fname": "{} water wk {}-{} shifts.csv".format(farm, d["irr_week"], d["monday"].year),
				"fcontent": to_csv(d),
			}
		],
		delayed=True,
	)
	return {"farm": farm, "week": d["irr_week"], "to": to}


def send_weekly():
	"""Scheduler: Monday 06:00, every farm with active shifts, when switched on."""
	if not frappe.get_cached_doc("Irrigation Settings").get("send_water_report"):
		return []
	if not recipients():
		return []
	out = []
	for farm in WP._shift_farms():
		try:
			out.append(send(farm))
		except Exception:
			frappe.log_error(title=f"Water report failed: {farm}")
	return out


def _guard():
	if not set(MANAGERS) & set(frappe.get_roles()):
		frappe.throw(
			"Only an Agriculture Manager can preview or send the water report.", frappe.PermissionError
		)


@frappe.whitelist()
def preview(farm=None, week_start=None):
	"""The email body as HTML, nothing sent."""
	_guard()
	farm = farm or (WP._shift_farms() or [None])[0]
	if not farm:
		return ""
	return render(build(farm, week_start))


@frappe.whitelist(methods=["POST"])
def send_now(farm=None, week_start=None):
	"""Send this week's report to the configured recipients now."""
	_guard()
	farms = [farm] if farm else WP._shift_farms()
	return [send(f, week_start) for f in farms]
