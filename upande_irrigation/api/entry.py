"""Data entry: one service behind the dashboard's "Data entry" tabs.

Every manual irrigation record type is a tab described in TYPES: which doctype,
which field is its date and its farm, which per-tab filters the screen may send,
which columns the table shows and which fields the side-panel form edits. The
screen (view_entry.js) is generic; this module is the only thing that knows the
doctypes.

Rules every call keeps:
- Lists go through frappe.get_list, so the user's read permission and user
  permissions apply. Saves and submits use the normal document methods, never
  ignore_permissions.
- Nothing the client sends reaches a query or a document unchecked: filters are
  limited to the tab's declared `filters`, a save to its `form` fields, `name`
  and the declared child table (whose rows keep only their editable fields).
- `expected_rain` and `shifts` are rows of a Single's child table. They are
  listed by reading the Single and saved by editing that table and saving the
  Single, so the Single's write permission and validation decide.

Callable as frappe.call({method: 'upande_irrigation.api.entry.<fn>'}).
"""

import datetime

import frappe
from frappe import _
from frappe.query_builder.functions import Count
from frappe.utils import add_days, cint, cstr, getdate, today
from frappe.utils.data import cast

MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_METER_FORM = ["date", "pump", "irrigation_section", "previous_reading", "new_reading"]
_METER_COLUMNS = ["date", "farm", "irrigation_section", "pump", "previous_reading", "new_reading", "units_used", "flag"]
_SHIFT_FIELDS = ["shift", "block", "farm", "section", "is_active", "application_rate_mm_hr", "irrigation_coverage"]


# Submittable tabs: what `act` may do. Same rights as Desk; the user's own submit/cancel
# permission still decides.
SUBMIT_CANCEL = ("submit", "cancel")
MAX_PAGE = 500
MAX_MISSING_SPAN = 366  # days


def _t(doctype, date_field=None, farm_field="farm", filters=(), columns=(), form=(), child=None, read_only=False,
       append_only=False, actions=(), edit_rows_only=False, note="", in_force=False):
	"""append_only: records can be added here, never edited (`save` refuses a `name`).
	actions: what `act` may run on the tab's records.
	edit_rows_only: the child rows can be edited but not added or removed here; a
	row the client leaves out is kept (the generator owns which rows exist).
	note: one line the panel shows above the form.
	in_force: the records are settings that take effect from their date (season stages):
	the period keeps everything that started by its end, so the one in force stays listed."""
	return {"doctype": doctype, "date_field": date_field, "farm_field": farm_field, "filters": list(filters),
	        "columns": list(columns), "form": list(form), "child": child, "read_only": read_only,
	        "append_only": append_only, "actions": list(actions), "edit_rows_only": edit_rows_only, "note": note,
	        "in_force": in_force}


TYPES = {
	"weather": _t(
		"Weather Reading", "date",
		columns=["date", "farm", "rainfall_mm", "pan_cups", "minimum_temperature", "maximum_temperature", "humidity",
		         "et_pan", "et_crop"],
		form=["farm", "date", "rainfall_mm", "pan_cups", "minimum_temperature", "maximum_temperature", "humidity"],
		child="irrometer_reading"),
	"transfers": _t(
		"Water Transfer", "date", filters=["pump", "flag"],
		columns=["date", "farm", "pump", "start_time", "stop_time", "total_hours", "water_used", "electricity_used", "flag"],
		form=["farm", "date", "pump", "start_time", "stop_time", "water_meter_reading_start", "water_meter_reading_stop",
		      "electricity_meter_reading_start", "electricity_meter_reading_stop"],
		actions=SUBMIT_CANCEL),
	"water_meters": _t("Water Meter Reading", "date", filters=["irrigation_section", "pump", "flag"],
	                   columns=_METER_COLUMNS, form=_METER_FORM, actions=SUBMIT_CANCEL),
	"electricity": _t("Electricity Meter Reading", "date", filters=["irrigation_section", "pump"],
	                  columns=_METER_COLUMNS, form=_METER_FORM, actions=SUBMIT_CANCEL),
	# Valve Event has no farm of its own: the farm filter goes through its block.
	# Read + add only: an event is a log line, and one typed here is always the
	# operator's (source/user set by the server, see ON_INSERT).
	"valves": _t(
		"Valve Event", "at", farm_field=None, filters=["block", "valve", "source"],
		columns=["at", "valve", "block", "from_state", "to_state", "source", "user"],
		form=["valve", "block", "at", "from_state", "to_state"], append_only=True),
	"run_sheets": _t(
		"Irrigation Run Sheet", "date", filters=["status"],
		columns=["date", "farm", "status", "generated_at", "summary"],
		form=["farm", "date", "status", "notes"], child="runs", edit_rows_only=True),
	"expected_rain": _t("Irrigation Settings", child="rain_expected",
	                    columns=["farm", *MONTHS], form=["farm", *MONTHS]),
	"reservoir": _t(
		"Reservoir Pumping Record", "date",
		columns=["date", "farm", "pump_start_time", "pump_stop_time", "total_hours", "electricity_used_units",
		         "volume_of_water_used_m3"],
		form=["date", "farm", "pump_start_time", "pump_stop_time", "new_electricity_meter_reading",
		      "new_water_meter_reading"],
		actions=SUBMIT_CANCEL),
	"sensors": _t(
		"Sensor Reading", "timestamp", farm_field=None, filters=["deveui", "sensor_type", "site_name"],
		columns=["timestamp", "site_name", "sensor_name", "sensor_type", "value", "battery"], read_only=True),
	"pumps": _t(
		"Irrigation Pump Profile", filters=["irrigation_section", "pump_role", "is_active"],
		columns=["pump_name", "farm", "pump_role", "irrigation_section", "is_active", "pump_flow_rate_m3_per_hr",
		         "max_open_shifts"],
		form=["farm", "pump_name", "pump_role", "water_source", "irrigation_section", "is_active",
		      "water_meter_multiplier", "water_meter_serial", "electricity_meter_multiplier", "electricity_meter_serial",
		      "pump_flow_rate_m3_per_hr", "pump_kwh_per_hr", "max_open_shifts", "water_target_m3_per_week",
		      "kwh_target_per_week", "rest_dates", "installation_date", "notes"],
		child="run_windows"),
	"blocks": _t(
		"Irrigation Block Profile", filters=["section", "is_active", "soil_texture"],
		columns=["block", "farm", "section", "is_active", "area_ha", "tree_count", "planting_year", "soil_texture",
		         "application_rate_mm_hr"],
		form=["block", "is_active", "area_ha", "tree_count", "planting_year", "canopy_cover_pct", "root_depth_m",
		      "soil_texture", "depletion_fraction", "emitters_per_tree", "emitter_flow_lph", "application_efficiency",
		      "irrometer_sensor", "irrometer_sensor_name", "irrometer_depth_cm"]),
	"stages": _t(
		"Irrigation Season Stage", "from_date", filters=["section", "stage"],
		columns=["from_date", "section", "farm", "stage", "stage_pct", "notes"],
		form=["section", "stage", "stage_pct", "from_date", "notes"], in_force=True),
	"shifts": _t("Irrigation Scheduler", filters=["section", "block", "is_active"], child="shift_blocks",
	             columns=_SHIFT_FIELDS, form=_SHIFT_FIELDS,
	             note="Farm, section, active, rate and coverage apply to every block of this shift."),
}

LABELS = {
	"weather": "Weather", "transfers": "Water transfers", "water_meters": "Water meters",
	"electricity": "Electricity", "valves": "Valve events", "run_sheets": "Run sheets",
	"expected_rain": "Expected rain", "reservoir": "Reservoir pumping", "sensors": "Sensors",
	"pumps": "Pumps", "blocks": "Blocks", "stages": "Season stages", "shifts": "Shifts",
}

# Tabs whose doctype has no farm field: the farm filter goes through a Warehouse link.
FARM_VIA = {"valves": "block"}

# Provenance, set by the server on records created here; the client cannot send it.
# Values are constants or callables.
ON_INSERT = {"valves": {"source": "Operator", "user": lambda: frappe.session.user}}

# Child rows that may come from a device: (field, manual value). Rows added here get
# the manual value; a row carrying any other value (a logger's) is kept untouched
# and cannot be edited or removed through `save`.
CHILD_SOURCE = {"weather": ("source", "Manual")}

_NO_DATA = frozenset(("Section Break", "Column Break", "Tab Break", "HTML", "Button", "Fold", "Heading", "Image"))
_TABLES = frozenset(("Table", "Table MultiSelect"))


# ── config helpers ────────────────────────────────────────────────────────────

def _cfg(tab):
	cfg = TYPES.get(tab)
	if not cfg or not frappe.db.exists("DocType", cfg["doctype"]):
		frappe.throw(_("Unknown data entry tab: {0}").format(tab))
	return cfg


def _is_single_child(cfg):
	return bool(cfg["child"]) and bool(frappe.get_meta(cfg["doctype"]).issingle)


def _row_meta(cfg):
	"""Meta of the rows the tab lists: the child doctype for a Single's table."""
	meta = frappe.get_meta(cfg["doctype"])
	if _is_single_child(cfg):
		return frappe.get_meta(meta.get_field(cfg["child"]).options)
	return meta


def _child_meta(cfg):
	"""Meta of the child rows edited inside a record's form (not for Single tabs)."""
	if not cfg["child"] or _is_single_child(cfg):
		return None
	field = frappe.get_meta(cfg["doctype"]).get_field(cfg["child"])
	return frappe.get_meta(field.options) if field else None


def _describe(meta, fieldnames):
	out = []
	for fn in fieldnames:
		df = meta.get_field(fn)
		if not df:
			continue
		out.append({"fieldname": fn, "label": _(df.label) if df.label else fn, "fieldtype": df.fieldtype,
		            "options": df.options, "reqd": cint(df.reqd), "read_only": cint(df.read_only)})
	return out


def _editable(meta, exclude=()):
	"""Child-row fields a user may type: data fields that are neither read-only nor tables."""
	return [df.fieldname for df in meta.fields
	        if df.fieldtype not in _NO_DATA and df.fieldtype not in _TABLES and not df.read_only
	        and df.fieldname not in exclude]


def _name(value):
	"""A record or row name from the client: a non-empty string, or None."""
	if value in (None, ""):
		return None
	if not isinstance(value, str):
		frappe.throw(_("Invalid name: {0}").format(frappe.as_json(value)[:80]), frappe.ValidationError)
	return value


def _perms(cfg):
	dt = cfg["doctype"]
	if cfg["read_only"]:
		return {"can_read": bool(frappe.has_permission(dt, "read")), "can_create": False, "can_write": False,
		        "can_submit": False, "can_cancel": False}
	meta = frappe.get_meta(dt)
	write = bool(frappe.has_permission(dt, "write"))
	return {
		"can_read": bool(frappe.has_permission(dt, "read")),
		"can_create": write if meta.issingle else bool(frappe.has_permission(dt, "create")),
		"can_write": write,
		"can_submit": bool(meta.is_submittable) and bool(frappe.has_permission(dt, "submit")),
		# submit and cancel are separate rights (Irrigation User may submit, not cancel)
		"can_cancel": bool(meta.is_submittable) and bool(frappe.has_permission(dt, "cancel")),
	}


# ── API ───────────────────────────────────────────────────────────────────────

@frappe.whitelist(methods=["GET"])
def types():
	"""Every tab this site can show, with field labels/types from meta and the user's rights."""
	out = []
	for tab, cfg in TYPES.items():
		if not frappe.db.exists("DocType", cfg["doctype"]):
			continue
		meta = _row_meta(cfg)
		child = _child_meta(cfg)
		out.append({
			"tab": tab, "label": _(LABELS.get(tab) or cfg["doctype"]), "doctype": cfg["doctype"],
			"date_field": cfg["date_field"], "farm_field": cfg["farm_field"] or FARM_VIA.get(tab),
			"child": cfg["child"], "single": _is_single_child(cfg), "read_only": cfg["read_only"],
			"submittable": bool(frappe.get_meta(cfg["doctype"]).is_submittable),
			"columns": _describe(meta, cfg["columns"]),
			"filters": _describe(meta, cfg["filters"]),
			"form": _describe(meta, cfg["form"]),
			"child_fields": _describe(child, [df.fieldname for df in child.fields if df.fieldtype not in _NO_DATA])
			if child else [],
			"child_source": CHILD_SOURCE.get(tab, (None,))[0],
			"append_only": cfg["append_only"], "actions": cfg["actions"], "edit_rows_only": cfg["edit_rows_only"],
			"note": _(cfg["note"]) if cfg["note"] else "",
			**_perms(cfg),
		})
	return out


@frappe.whitelist(methods=["GET"])
def list_rows(tab: str, farm=None, from_date=None, to_date=None, filters=None, start=0, page_length=50):
	"""One page of a tab's records: {"rows", "total", "missing_days"}.

	`filters` may only name the tab's declared filter fields (others are dropped);
	each is an equality. `missing_days` is filled for `weather` with one farm and a
	period: the days up to today with no reading for that farm."""
	cfg = _cfg(tab)
	clean = _clean_filters(cfg, frappe.parse_json(filters) if filters else {})
	start, page_length = max(cint(start), 0), min(max(cint(page_length), 0) or 50, MAX_PAGE)
	if _is_single_child(cfg):
		return _list_single_child(cfg, farm, clean, start, page_length)

	meta = frappe.get_meta(cfg["doctype"])
	conds = [[k, "=", v] for k, v in clean.items()]
	if farm:
		if cfg["farm_field"]:
			conds.append([cfg["farm_field"], "=", farm])
		elif FARM_VIA.get(tab):
			conds.append([FARM_VIA[tab], "in", _farm_warehouses(farm) or [""]])
	conds += _date_conditions(cfg, meta, from_date, to_date)

	fields = ["name"] + [f for f in cfg["columns"] if meta.has_field(f)]
	if meta.is_submittable:
		fields.append("docstatus")
	order = f"{cfg['date_field']} desc, creation desc" if cfg["date_field"] else "modified desc"
	rows = frappe.get_list(cfg["doctype"], filters=conds, fields=fields, order_by=order,
	                       limit_start=start, limit_page_length=page_length)
	return {"rows": rows, "total": _count(cfg["doctype"], conds),
	        "missing_days": _missing_days(farm, from_date, to_date) if tab == "weather" else []}


@frappe.whitelist(methods=["POST"])
def save(tab: str, doc):
	"""Insert or update one record of a tab (or one row of a Single's table); returns it."""
	cfg = _cfg(tab)
	if cfg["read_only"]:
		frappe.throw(_("{0} are read-only here.").format(_(LABELS.get(tab, tab))))
	doc = frappe.parse_json(doc) or {}
	if not isinstance(doc, dict):
		frappe.throw(_("Expected a record."), frappe.ValidationError)
	name = _name(doc.get("name"))
	if name and cfg["append_only"]:
		frappe.throw(_("{0} can be added here but not changed.").format(_(LABELS.get(tab, tab))))
	if _is_single_child(cfg):
		return _save_single_child(cfg, doc, name)

	values = {k: doc[k] for k in cfg["form"] if k in doc}
	if name:
		record = frappe.get_doc(cfg["doctype"], name)
		_refuse_stale(record, doc.get("modified"))
		record.update(values)
	else:
		forced = {k: v() if callable(v) else v for k, v in ON_INSERT.get(tab, {}).items()}
		record = frappe.get_doc({"doctype": cfg["doctype"], **values, **forced})
	child = _child_meta(cfg)
	if child and cfg["child"] in doc:
		rows = doc.get(cfg["child"]) or []
		if not isinstance(rows, list):
			frappe.throw(_("Expected a list of rows."), frappe.ValidationError)
		_replace_rows(record, cfg["child"], child, rows, CHILD_SOURCE.get(tab), edit_only=cfg["edit_rows_only"])
	if record.is_new():
		record.insert()
	else:
		record.save()
	return record.as_dict()


@frappe.whitelist(methods=["POST"])
def act(tab: str, name: str, action: str):
	"""Submit or cancel a record of a submittable tab, with the user's own rights."""
	cfg = _cfg(tab)
	if cfg["read_only"] or not frappe.get_meta(cfg["doctype"]).is_submittable or action not in cfg["actions"]:
		frappe.throw(_("{0}: {1} is not allowed here.").format(_(LABELS.get(tab, tab)), action))
	name = _name(name)
	if not name:
		frappe.throw(_("Which record?"), frappe.ValidationError)
	record = frappe.get_doc(cfg["doctype"], name)
	record.submit() if action == "submit" else record.cancel()
	return record.as_dict()


LINK_LIMIT = 20


@frappe.whitelist(methods=["GET"])
def link_options(doctype: str, txt: str = ""):
	"""Names (at most 20) of `doctype` containing `txt`, for a Link input's suggestions.

	Only doctypes some tab's form, filters or child rows link to are served; any
	other is refused. A user without read or select permission on it gets [],
	not an error (the screen offers no suggestions rather than failing), and the
	list itself goes through frappe.get_list, so permissions are never widened."""
	if not isinstance(doctype, str) or doctype not in _link_doctypes():
		# ValidationError, not PermissionError: the dashboard reads any 403 as an expired session
		frappe.throw(_("No suggestions for {0} here.").format(cstr(doctype)[:80]), frappe.ValidationError)
	if not (frappe.has_permission(doctype, "select") or frappe.has_permission(doctype, "read")):
		return []
	pattern = cstr(txt).strip()[:140]
	pattern = "".join("\\" + c if c in "\\%_" else c for c in pattern)
	try:
		return frappe.get_list(doctype, filters=[["name", "like", f"%{pattern}%"]], pluck="name", order_by="name asc",
		                       limit_page_length=LINK_LIMIT)
	except frappe.PermissionError:
		frappe.clear_last_message()
		return []


def _link_doctypes():
	"""Every doctype a tab's form, filters or editable child rows link to."""
	out = set()
	for tab, cfg in TYPES.items():
		if not frappe.db.exists("DocType", cfg["doctype"]):
			continue
		metas = [(_row_meta(cfg), cfg["form"] + cfg["filters"])]
		child = _child_meta(cfg)
		if child:
			metas.append((child, _editable(child)))
		for meta, fields in metas:
			for fn in fields:
				df = meta.get_field(fn)
				if df and df.fieldtype == "Link" and df.options:
					out.add(df.options)
	return out


# ── internals ─────────────────────────────────────────────────────────────────

def _clean_filters(cfg, filters):
	"""Only declared filter fields, only scalar values, Checks as 0/1; blanks dropped."""
	if not isinstance(filters, dict):
		return {}
	meta = _row_meta(cfg)
	out = {}
	for key in cfg["filters"]:
		val = filters.get(key)
		if val in (None, "") or isinstance(val, (list, dict, tuple)):
			continue
		df = meta.get_field(key)
		out[key] = cint(val) if df and df.fieldtype == "Check" else val
	return out


def _date_conditions(cfg, meta, from_date, to_date):
	fn = cfg["date_field"]
	if not fn or not (from_date or to_date):
		return []
	is_dt = (meta.get_field(fn) and meta.get_field(fn).fieldtype == "Datetime") or fn in ("creation", "modified")
	conds = []
	if from_date and not cfg.get("in_force"):
		d = getdate(from_date)
		conds.append([fn, ">=", f"{d} 00:00:00" if is_dt else d])
	if to_date:
		d = getdate(to_date)
		# a Datetime compares by day: everything before the next midnight
		conds.append([fn, "<", f"{add_days(d, 1)} 00:00:00"] if is_dt else [fn, "<=", d])
	return conds


def _count(doctype, conds):
	"""Permission-aware total for the same filters (v16 get_list refuses COUNT() in fields)."""
	sub = frappe.get_list(doctype, filters=conds, fields=["name"], order_by=None, limit_page_length=0, run=0)
	return frappe.qb.from_(sub).select(Count("*")).run()[0][0]


def _farm_warehouses(farm):
	if not frappe.get_meta("Warehouse").has_field("custom_farm"):
		return []
	return frappe.get_all("Warehouse", filters={"custom_farm": farm}, pluck="name")


def _missing_days(farm, from_date, to_date):
	if not (farm and from_date and to_date):
		return []
	start, end = getdate(from_date), min(getdate(to_date), getdate(today()))
	if end < start:
		return []
	start = max(start, end - datetime.timedelta(days=MAX_MISSING_SPAN - 1))
	have = {getdate(d) for d in frappe.get_list(
		"Weather Reading", filters=[["farm", "=", farm], ["date", ">=", start], ["date", "<=", end]],
		pluck="date", limit_page_length=0)}
	days = (start + datetime.timedelta(days=i) for i in range((end - start).days + 1))
	return [str(d) for d in days if d not in have]


def _refuse_stale(record, loaded):
	"""The client sends the `modified` it loaded. If the record changed since (the
	morning generator re-wrote a run sheet, another user saved), saving the old copy
	would overwrite that: refuse instead."""
	if loaded in (None, ""):
		return
	try:
		same = frappe.utils.get_datetime(cstr(loaded)) == frappe.utils.get_datetime(record.modified)
	except Exception:
		same = False
	if not same:
		frappe.throw(_("{0} was changed by someone else after you opened it. Reload it and make your change again.")
		             .format(record.name), frappe.TimestampMismatchError, title=_("Changed since you opened it"))


def _replace_rows(record, fieldname, child_meta, rows, source=None, edit_only=False):
	"""Make `record`'s table exactly `rows`: a row with a known `name` keeps its stored
	values and takes only the editable fields sent; a row without one is added; rows
	not sent are removed.

	With `edit_only`: a row without a known `name` is refused and rows not sent are
	kept, so a stale copy can never drop rows it did not know about.

	With `source` = (field, manual value): new rows are marked manual whatever the
	client says; a stored row with another source (a device's) is kept as it is —
	sent unchanged, left out, or refused if the client changed it."""
	src_field, manual = source or (None, None)
	allowed = _editable(child_meta, exclude=(src_field,))
	existing = {r.name: r for r in record.get(fieldname) or []}

	def locked(row):
		return bool(src_field) and row.get(src_field) not in (None, "", manual)

	keep = []
	for raw in rows:
		if not isinstance(raw, dict):
			continue
		values = {k: raw[k] for k in allowed if k in raw}
		row = existing.pop(_name(raw.get("name")), None)  # pop: a name sent twice is added, not shared
		if edit_only and not row:
			frappe.throw(_("Rows cannot be added here; only the rows already on {0} can be edited.").format(record.name))
		if row and locked(row):
			changed = [k for k, v in values.items()
			           if cast(child_meta.get_field(k).fieldtype, v) != cast(child_meta.get_field(k).fieldtype, row.get(k))]
			if src_field in raw and cstr(raw[src_field]) != cstr(row.get(src_field)):
				changed.append(src_field)
			if changed:
				frappe.throw(_("Row {0} came from {1} and cannot be edited here ({2}).").format(
					row.idx, row.get(src_field), ", ".join(changed)))
		elif row:
			row.update(values)
		elif src_field:
			values[src_field] = manual
		keep.append(row or values)
	keep += [r for r in existing.values() if edit_only or locked(r)]  # never dropped here
	if edit_only:  # same rows as stored: keep their stored order too
		order = {r.name: i for i, r in enumerate(record.get(fieldname) or [])}
		keep.sort(key=lambda r: order.get(r.name, len(order)))
	record.set(fieldname, [])
	for i, row in enumerate(keep, 1):
		record.append(fieldname, row).idx = i


def _apply_to_shift(rows, row, values, before):
	"""A shift is one row per block and its shift-level fields (shift_loader.
	SHIFT_LEVEL) must agree on every row, so a change made on one row is the
	shift's change:

	- a row joining a shift (new, or renamed into it) takes each shift-level field
	  it leaves blank from the shift's other rows (for is_active an unticked box
	  counts as blank, and 0 rate/coverage already means "inherit");
	- a value the save sets explicitly (on a joining row: non-blank; on an edited
	  row: changed) is copied to every other row of the shift — the last edit wins."""
	from upande_irrigation.migration.shift_loader import SHIFT_LEVEL

	siblings = [r for r in rows if r is not row and r.shift and r.shift == row.shift]
	if not siblings:
		return
	joining = before is None or before.get("shift") != row.shift
	for field in SHIFT_LEVEL:
		if joining:
			explicit = field in values and values[field] not in (None, "", 0, "0")
		else:
			explicit = field in values and (before.get(field) or None) != (row.get(field) or None)
		if explicit:
			for s in siblings:
				s.set(field, row.get(field))
		elif joining:
			row.set(field, siblings[0].get(field))


def _single_rows(cfg):
	frappe.has_permission(cfg["doctype"], "read", throw=True)
	return frappe.get_doc(cfg["doctype"]).get(cfg["child"]) or []


def _list_single_child(cfg, farm, clean, start, page_length):
	rows = []
	for r in _single_rows(cfg):
		if farm and cfg["farm_field"] and r.get(cfg["farm_field"]) != farm:
			continue
		if any(r.get(k) != v for k, v in clean.items()):
			continue
		rows.append({"name": r.name, **{f: r.get(f) for f in cfg["columns"]}})
	return {"rows": rows[start:start + page_length], "total": len(rows), "missing_days": []}


def _save_single_child(cfg, doc, name):
	frappe.has_permission(cfg["doctype"], "write", throw=True)
	single = frappe.get_doc(cfg["doctype"])
	values = {k: doc[k] for k in cfg["form"] if k in doc}
	if name:
		row = next((r for r in single.get(cfg["child"]) if r.name == name), None)
		if not row:
			frappe.throw(_("Row {0} no longer exists.").format(name), frappe.DoesNotExistError)
		before = row.as_dict()
		row.update(values)
	else:
		before = None
		row = single.append(cfg["child"], values)
	if cfg["child"] == "shift_blocks":
		_apply_to_shift(single.get(cfg["child"]), row, values, before)
	single.save()
	return {"name": row.name, **{f: row.get(f) for f in cfg["columns"]}}
