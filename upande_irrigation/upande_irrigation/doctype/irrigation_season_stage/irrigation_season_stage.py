"""Controller for Irrigation Season Stage: the crop-water share a section runs at from a date."""

import frappe
from frappe.model.document import Document

STAGE_PCT = {"Flowering → fruit expansion": 100, "Maintenance": 75, "Stress": 50}


class IrrigationSeasonStage(Document):
	def validate(self):
		if self.stage_pct in (None, ""):
			self.stage_pct = STAGE_PCT.get(self.stage)
		if self.section:
			self.farm = frappe.db.get_value("Warehouse", self.section, "custom_farm") or self.farm
