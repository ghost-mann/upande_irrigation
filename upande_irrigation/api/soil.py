"""Soil water — one row per block from its irrometer, never from the balance model.

A block with no reading is blank on purpose: a computed deficit shown in the same
column would read as a measurement. The block offers two ways to fill it — enter a
reading by hand (api.flow.log_irrometer) or link the logger that reports it.

Callable as upande_irrigation.api.soil.{blocks, history, sensors, link_sensor}.
"""

import frappe
from frappe.utils import cint, date_diff, getdate, today

from upande_irrigation.api import balance as BA
from upande_irrigation.api.flow import DRY_ABOVE_CB, can_control

# A reading older than this is shown as stale: the soil has moved on since.
STALE_DAYS = 3


def _daily_latest(blocks):
	"""{block: latest Irrometer Reading row with a real 30 cm value}."""
	if not blocks:
		return {}
	rows = frappe.db.sql(
		"""SELECT r.irrigation_block AS block, r.date, r.irrometer_1ft_reading AS d30,
		          r.irrometer_2ft_reading AS d60, r.status, r.source, r.sensor, r.parent
		   FROM `tabIrrometer Reading` r
		   JOIN (SELECT irrigation_block, MAX(date) AS d FROM `tabIrrometer Reading`
		         WHERE irrigation_block IN %(b)s AND irrometer_1ft_reading > 0
		         GROUP BY irrigation_block) m
		     ON m.irrigation_block = r.irrigation_block AND m.d = r.date
		   WHERE r.irrometer_1ft_reading > 0
		   ORDER BY r.modified DESC""",
		{"b": tuple(blocks)},
		as_dict=True,
	)
	out = {}
	for r in rows:
		out.setdefault(r.block, r)  # newest edit wins when a day has two rows
	return out


def _logger_table():
	"""upande_sensors' per-uplink table when the site keeps one, else None."""
	if frappe.db.table_exists("Sensor Reading"):
		return "`tabSensor Reading`"
	return None


def _logger_latest(devs):
	"""{dev_eui: {value, at}} — each logger's newest uplink."""
	t = _logger_table()
	if not devs or not t:
		return {}
	rows = frappe.db.sql(
		f"""SELECT r.deveui, r.value, r.timestamp FROM {t} r
		    JOIN (SELECT deveui, MAX(timestamp) AS ts FROM {t} WHERE deveui IN %(d)s GROUP BY deveui) m
		      ON m.deveui = r.deveui AND m.ts = r.timestamp""",
		{"d": tuple(devs)},
		as_dict=True,
	)
	return {r.deveui: {"value": r.value, "at": r.timestamp} for r in rows}


def _latest(blocks):
	"""{block: the newest reading there is} — a linked logger's last uplink when it is
	at least as new as the block's last daily row, otherwise that daily row.

	Rows carry d30, d60, date, at (datetime or None), status, source, sensor, parent."""
	if not blocks:
		return {}
	daily = _daily_latest(blocks)
	devs = dict(frappe.get_all("Irrigation Block Profile", filters={"block": ["in", list(blocks)], "irrometer_sensor": ["is", "set"]},
	                           fields=["block", "irrometer_sensor"], as_list=True))
	live = _logger_latest(list(set(devs.values())))
	out = {}
	for b in blocks:
		d = daily.get(b)
		lg = live.get(devs.get(b)) if devs.get(b) else None
		if lg and lg["value"] is not None and float(lg["value"]) > 0 and (not d or getdate(lg["at"]) >= getdate(d.date)):
			v = round(float(lg["value"]), 1)
			out[b] = frappe._dict(
				block=b, date=getdate(lg["at"]), at=lg["at"], d30=v, d60=(d.d60 if d and getdate(d.date) == getdate(lg["at"]) else None),
				status="Dry" if v > DRY_ABOVE_CB else "Wet", source="Sensor (live)", sensor=devs[b], parent=None,
			)
		elif d:
			d.at = None
			out[b] = d
	return out


@frappe.whitelist()
def blocks(farm=None):
	"""Every active block profile with its latest reading, or blank."""
	filters = {"is_active": 1}
	if farm:
		filters["farm"] = farm
	profs = frappe.get_all(
		"Irrigation Block Profile",
		filters=filters,
		fields=["block", "farm", "section", "irrometer_sensor", "irrometer_sensor_name", "irrometer_depth_cm"],
		order_by="farm asc, section asc, block asc",
		limit_page_length=0,
	)
	labels = dict(frappe.get_all("Warehouse", filters={"name": ["in", [p.block for p in profs] or [""]]},
	                             fields=["name", "warehouse_name"], as_list=True))
	latest = _latest([p.block for p in profs])
	now = getdate(today())
	rows = []
	for p in profs:
		r = latest.get(p.block)
		age = date_diff(now, r.date) if r else None
		rows.append({
			"block": p.block,
			"label": labels.get(p.block) or p.block,
			"farm": p.farm,
			"section": p.section,
			"sensor": p.irrometer_sensor or None,
			"sensor_name": p.irrometer_sensor_name or None,
			"sensor_depth_cm": cint(p.irrometer_depth_cm or 30),
			"date": str(r.date) if r else None,
			"at": str(r.at) if r and r.at else None,
			"age_days": age,
			"stale": age is not None and age > STALE_DAYS,
			"d30": r.d30 if r else None,
			"d60": (r.d60 or None) if r else None,
			"status": (r.status or ("Dry" if r.d30 > DRY_ABOVE_CB else "Wet")) if r else None,
			"source": (r.source or "Manual") if r else None,
			"weather_reading": r.parent if r else None,
		})
	# Blocks with a reading first (newest first), then the blank ones in farm/section order.
	rows.sort(key=lambda x: (x["date"] is None, x["age_days"] if x["date"] else 0))
	read = [x for x in rows if x["date"]]
	farm_counts = {}
	for f in frappe.get_all("Irrigation Block Profile", filters={"is_active": 1}, pluck="farm"):
		if f:
			farm_counts[f] = farm_counts.get(f, 0) + 1
	return {
		"rows": rows,
		"farms": [{"farm": f, "blocks": n} for f, n in sorted(farm_counts.items())],
		"dry_above_cb": DRY_ABOVE_CB,
		"stale_days": STALE_DAYS,
		"can_enter": can_control(),
		"counts": {
			"blocks": len(rows),
			"with_reading": len(read),
			"fresh": len([x for x in read if not x["stale"]]),
			"dry": len([x for x in read if x["status"] == "Dry" and not x["stale"]]),
			"with_sensor": len([x for x in rows if x["sensor"]]),
		},
	}


# Up to this many days the graph is hourly; beyond it, daily.
HOURLY_MAX_DAYS = 14


@frappe.whitelist()
def history(block, from_date=None, to_date=None, days=7):
	"""One block's irrometer readings on a time axis, for the x/y graph.

	keys/labels are evenly spaced buckets (hours up to HOURLY_MAX_DAYS, else days)
	covering the whole range, so the x axis is real time and a silent spell shows
	as a gap. logger = the linked logger's mean per bucket with its min–max;
	d30/d60 = the daily Irrometer Reading rows placed on their day (noon when
	hourly). latest = the newest reading there is, whatever the range."""
	end = getdate(to_date) if to_date else getdate(today())
	start = getdate(from_date) if from_date else frappe.utils.add_days(end, -max(1, min(cint(days) or 7, 3650)) + 1)
	if start > end:
		start, end = end, start
	span = date_diff(end, start) + 1
	gran = "hour" if span <= HOURLY_MAX_DAYS else "day"
	now = frappe.utils.now_datetime()

	day_list = [frappe.utils.add_days(start, i) for i in range(span)]
	if gran == "hour":
		keys = [f"{d} {h:02d}:00" for d in day_list for h in range(24)
		        if frappe.utils.get_datetime(f"{d} {h:02d}:00:00") <= now]
		# the date at midnight, the hour elsewhere — full "1 Dec 06:00" labels collide
		labels = [f"{getdate(k[:10]).day} {getdate(k[:10]).strftime('%b')}" if k.endswith(" 00:00") else k[11:] for k in keys]
	else:
		keys = [str(d) for d in day_list]
		labels = [f"{d.day} {d.strftime('%b')}" for d in day_list]
	pos = {k: i for i, k in enumerate(keys)}

	rows = frappe.get_all(
		"Irrometer Reading",
		filters={"irrigation_block": block, "date": ["between", [start, end]]},
		fields=["date", "irrometer_1ft_reading as d30", "irrometer_2ft_reading as d60", "status",
		        "source", "sensor", "parent"],
		order_by="date desc, modified desc",
		limit_page_length=0,
	)
	d30 = [None] * len(keys)
	d60 = [None] * len(keys)
	for r in reversed(rows):  # oldest first, so the newest row of a day wins
		k = f"{r.date} 12:00" if gran == "hour" else str(r.date)
		if k in pos:
			if r.d30:
				d30[pos[k]] = r.d30
			if r.d60:
				d60[pos[k]] = r.d60

	dev = frappe.db.get_value("Irrigation Block Profile", {"block": block}, "irrometer_sensor")
	logger = {"avg": [None] * len(keys), "lo": [None] * len(keys), "hi": [None] * len(keys), "count": 0}
	t = _logger_table()
	if dev and t:
		fmt = "%%Y-%%m-%%d %%H:00" if gran == "hour" else "%%Y-%%m-%%d"
		for b in frappe.db.sql(
			f"""SELECT DATE_FORMAT(`timestamp`, '{fmt}') AS k, ROUND(AVG(value), 1) AS v,
			          ROUND(MIN(value), 1) AS lo, ROUND(MAX(value), 1) AS hi, COUNT(*) AS n
			   FROM {t}
			   WHERE deveui = %(dev)s AND `timestamp` BETWEEN %(a)s AND %(b)s
			   GROUP BY 1""",
			{"dev": dev, "a": f"{start} 00:00:00", "b": f"{end} 23:59:59"},
			as_dict=True,
		):
			if b.k in pos:
				i = pos[b.k]
				logger["avg"][i], logger["lo"][i], logger["hi"][i] = b.v, b.lo, b.hi
				logger["count"] += b.n

	lt = _latest([block]).get(block)
	latest = None
	if lt:
		latest = {"value": lt.d30, "d60": lt.d60 or None, "date": str(lt.date), "at": str(lt.at) if lt.at else None,
		          "source": lt.source or "Manual", "status": lt.status}
		# change over the last 24 h, from the logger when there is one
		if t and dev and lt.at:
			prev = frappe.db.sql(
				f"""SELECT value FROM {t} WHERE deveui = %(dev)s AND `timestamp` <= %(ts)s
				    ORDER BY `timestamp` DESC LIMIT 1""",
				{"dev": dev, "ts": frappe.utils.add_to_date(lt.at, hours=-24)},
			)
			latest["change_24h"] = round(lt.d30 - float(prev[0][0]), 1) if prev else None

	st = BA.state(blocks=[block]).get(block) or {}
	return {
		"block": block,
		"from": str(start),
		"to": str(end),
		"granularity": gran,
		"keys": keys,
		"labels": labels,
		"logger": logger,
		"d30": d30,
		"d60": d60,
		"rows": rows,
		"sensor": dev,
		"latest": latest,
		"dry_above_cb": DRY_ABOVE_CB,
		# Shown beside the readings, labelled as the model's estimate, so the two can be compared.
		"model": {k: st.get(k) for k in ("depletion_mm", "raw_mm", "taw_mm", "depletion_pct", "trigger_day")} if st else None,
	}


@frappe.whitelist()
def sensors():
	"""Choices for "Link sensor": irrometer loggers the site knows about.

	upande_sensors' Sensor register when that app is installed; otherwise the devices
	seen in Sensor Readings. Either may be absent — the user can always type a DevEUI."""
	out, seen = [], set()

	def add(dev, name, kind, source):
		dev = (dev or "").strip().lower()
		if dev and dev not in seen:
			seen.add(dev)
			out.append({"dev_eui": dev, "name": name or dev, "type": kind or "", "source": source})

	if frappe.db.table_exists("Sensor"):
		meta = frappe.get_meta("Sensor")
		fields = ["name"] + [f for f in ("sensor_name", "deveui", "dev_eui", "sensor_type") if meta.has_field(f)]
		for s in frappe.get_all("Sensor", fields=fields, limit_page_length=0):
			kind = s.get("sensor_type") or ""
			label = s.get("sensor_name") or s.name
			if any(w in f"{kind} {label}".lower() for w in ("irrometer", "tension", "soil")):
				add(s.get("deveui") or s.get("dev_eui") or s.name, label, kind, "Sensor")

	if frappe.db.table_exists("Sensor Reading") or frappe.db.table_exists("Sensor Readings"):
		from upande_irrigation.api.sensors import table

		for s in frappe.db.sql(
			f"""SELECT deveui, MAX(sensor_name) AS name, MAX(sensor_type) AS kind
			   FROM {table()} WHERE IFNULL(deveui, '') != '' GROUP BY deveui""",
			as_dict=True,
		):
			add(s.deveui, s.name, s.kind, "Sensor readings")

	for p in frappe.get_all("Irrigation Block Profile", filters={"irrometer_sensor": ["is", "set"]},
	                        fields=["irrometer_sensor", "irrometer_sensor_name"]):
		add(p.irrometer_sensor, p.irrometer_sensor_name, "", "Linked")
	return out


@frappe.whitelist(methods=["POST"])
def link_sensor(block, dev_eui=None, name=None, depth=30):
	"""Point a block at the logger that reports it; an empty dev_eui unlinks it."""
	prof = frappe.db.get_value("Irrigation Block Profile", {"block": block}, "name")
	if not prof:
		frappe.throw(f"{block} has no Irrigation Block Profile.")
	if not frappe.has_permission("Irrigation Block Profile", "write", prof):
		raise frappe.PermissionError("Not permitted to change this block's sensor.")
	dev = (dev_eui or "").strip().lower()
	depth = cint(depth) if cint(depth) in (30, 60) else 30
	doc = frappe.get_doc("Irrigation Block Profile", prof)
	doc.irrometer_sensor = dev or None
	doc.irrometer_sensor_name = ((name or "").strip() or None) if dev else None
	doc.irrometer_depth_cm = str(depth)
	doc.save()
	frappe.db.commit()
	return {"ok": True, "block": block, "sensor": doc.irrometer_sensor, "depth": depth}
