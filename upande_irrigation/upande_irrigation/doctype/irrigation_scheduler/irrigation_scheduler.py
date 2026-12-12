"""Controller for Irrigation Scheduler."""

import frappe
from frappe.model.document import Document

from upande_irrigation.migration.shift_loader import validate_mapping


class IrrigationScheduler(Document):
	def validate(self):
		"""A shift is one row per block, so its shift-level columns (shift_loader.
		SHIFT_LEVEL: farm, section, active, rate, coverage) repeat on every row. Rows
		that disagree would plan the shift twice or pick a value at random: refuse
		them, from Desk and from Data entry alike."""
		defects = validate_mapping([r.as_dict() for r in self.get("shift_blocks") or [] if r.shift])
		if defects:
			frappe.throw("Shift rows must agree:\n" + "\n".join(defects), title="Shift rows disagree")
