"""Dev-only demo data for the Water flow view. Never wired into hooks or patches.

    bench --site webstore.localhost execute upande_irrigation.dev.seed_flow_demo.run

Idempotent. Adds, for Lokitela: Pump Profiles (main pump off the river, 23 ha off
the river, 56/65/70 ha off the reservoir); tensiometer rows on the farm's last 14
existing Weather Readings (no weather is invented); and today's run sheet.
"""

import frappe

PUMPS = [
	# (pump_name, role, source, section, flow, start, end)
	("Lokitela Reservoir Intake", "Reservoir intake", "River direct", None, 42, "05:00:00", "13:00:00"),
	("23 ha pump", "Section pump", "River direct", "23HA_SECTION - KL", 38, "05:00:00", "18:00:00"),
	("56 ha pump", "Section pump", "Reservoir", "56HA_SECTION - KL", 46, "05:00:00", "18:00:00"),
	("65 ha pump", "Section pump", "Reservoir", "65HA_SECTION - KL", 44, "05:00:00", "18:00:00"),
	("70 ha pump", "Section pump", "Reservoir", "70HA_SECTION - KL", 48, "05:00:00", "18:00:00"),
]


def run(farm="Lokitela"):
	for name, role, source, section, flow, start, end in PUMPS:
		if frappe.db.exists("Irrigation Pump Profile", {"farm": farm, "pump_name": name}):
			continue
		frappe.get_doc({"doctype": "Irrigation Pump Profile", "farm": farm, "pump_name": name, "pump_role": role,
		                "water_source": source, "irrigation_section": section, "pump_flow_rate_m3_per_hr": flow,
		                "run_windows": [{"day": "Every day", "start_time": start, "end_time": end}]}).insert(ignore_permissions=True)

	blocks = frappe.get_all("Tank And Valve", filters={"farm": farm, "asset_type": "Valve", "block": ["is", "set"]}, pluck="block")
	blocks = sorted(set(blocks))
	readings = frappe.get_all("Weather Reading", filters={"farm": farm}, fields=["name", "date"], order_by="date desc", limit=14)
	added = 0
	for day_idx, wr in enumerate(reversed(readings)):
		doc = frappe.get_doc("Weather Reading", wr.name)
		have = {r.irrigation_block for r in doc.get("irrometer_reading") or []}
		for i, b in enumerate(blocks):
			if b in have:
				continue
			base = 8 + (i * 7) % 50  # each block its own level
			d30 = base + day_idx * 1.5
			doc.append("irrometer_reading", {"date": wr.date, "irrigation_block": b, "irrometer_1ft_reading": round(d30),
			                                 "irrometer_2ft_reading": round(d30 * 0.7), "status": "Dry" if d30 > 40 else "Wet"})
			added += 1
		doc.flags.ignore_permissions = True
		doc.flags.ignore_validate = True
		doc.save()

	from upande_irrigation.api import runsheet
	runsheet.generate(farm, frappe.utils.today())
	frappe.db.commit()
	return {"pumps": len(PUMPS), "irrometer_rows": added, "blocks": len(blocks)}
