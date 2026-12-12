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
		self._unique_section_date()

	def _unique_section_date(self):
		"""One stage per (section, from_date). The name (SS-{section}-{from_date})
		fixes the pair only at insert; an edit of either field must not make a twin,
		or stage_for would pick one of the two at random."""
		if not (self.section and self.from_date):
			return
		filters = {"section": self.section, "from_date": self.from_date}
		if not self.is_new():  # a new record's name is already set, to its would-be twin's
			filters["name"] = ["!=", self.name]
		twin = frappe.db.get_value("Irrigation Season Stage", filters)
		if twin:
			frappe.throw(f"{self.section} already has a season stage from {self.from_date} ({twin}).",
			             frappe.UniqueValidationError, title="Season stage exists")
