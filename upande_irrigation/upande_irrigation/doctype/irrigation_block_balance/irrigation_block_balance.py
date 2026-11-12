"""Controller for IrrigationBlockBalance."""

from frappe.model.document import Document


class IrrigationBlockBalance(Document):
	pass


def on_doctype_update():
	# Water flow reads the newest row per block on every poll.
	import frappe

	frappe.db.add_index("Irrigation Block Balance", ["block", "date"])
