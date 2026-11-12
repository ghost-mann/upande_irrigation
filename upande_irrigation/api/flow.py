"""Water Flow view — the farm as one isometric map, and the writes it offers.

Who may act: anyone who may override a valve (write on Tank And Valve). The same
check gates switching a pump and logging a tensiometer reading, and both save with
ignore_permissions so an operator can switch a pump without being able to edit
its flow, run windows or rest dates.
"""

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
