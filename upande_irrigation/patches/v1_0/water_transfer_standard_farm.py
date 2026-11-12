"""Water Transfer's `farm` is now a standard field. Live sites carried it as a
site-level Custom Field; drop that record so the two do not clash. The column and
its data stay."""

import frappe


def execute():
	if frappe.db.exists("Custom Field", "Water Transfer-farm"):
		frappe.delete_doc("Custom Field", "Water Transfer-farm", ignore_permissions=True, force=True)
	# Same rule as Reservoir Pumping Record: on a single-farm site every blank row is that farm's.
	farms = frappe.get_all("Farm", pluck="name")
	if len(farms) == 1:
		frappe.db.sql("UPDATE `tabWater Transfer` SET farm = %s WHERE IFNULL(farm, '') = ''", farms[0])
