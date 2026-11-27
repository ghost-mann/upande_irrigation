"""Water Transfer now names its pump. Link each farm's existing transfers to its
main pump (Reservoir intake) when the farm has exactly one. Values stay as stored.
Profiles created later link their farm's transfers when saved (Irrigation Pump Profile.on_update)."""

import frappe

INTAKE = "Reservoir intake"


def link(farm=None):
	filters = {"pump_role": INTAKE}
	if farm:
		filters["farm"] = farm
	by_farm = {}
	for p in frappe.get_all("Irrigation Pump Profile", filters=filters, fields=["name", "farm"]):
		by_farm.setdefault(p.farm, []).append(p.name)
	for f, pumps in by_farm.items():
		if f and len(pumps) == 1:
			frappe.db.sql("UPDATE `tabWater Transfer` SET pump = %s WHERE farm = %s AND IFNULL(pump, '') = ''", (pumps[0], f))


def execute():
	link()
