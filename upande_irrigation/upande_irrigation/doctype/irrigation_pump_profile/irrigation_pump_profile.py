"""Controller for Irrigation Pump Profile.

A Section pump drives one section's shifts and draws either from the reservoir or
straight from the river. A Reservoir intake is the river pump that fills the
reservoir; there is at most one per farm, and it serves no section.

Every meter reading and Water Transfer belongs to a pump, so a section has at
most one active pump, and the pump carries its meters' multipliers."""

import frappe
from frappe.model.document import Document

INTAKE = "Reservoir intake"


class IrrigationPumpProfile(Document):
	def validate(self):
		if self.pump_role == INTAKE:
			self.irrigation_section = None
			self.water_source = None
			other = frappe.db.exists("Irrigation Pump Profile",
			                         {"farm": self.farm, "pump_role": INTAKE, "name": ["!=", self.name or ""]})
			if other:
				frappe.throw(f"{self.farm} already has a Reservoir intake ({other}). A farm has one reservoir intake.")
		elif not self.irrigation_section:
			frappe.throw("A section pump needs its Section (Warehouse).")
		elif self.is_active:
			other = frappe.db.exists("Irrigation Pump Profile", {
				"irrigation_section": self.irrigation_section, "is_active": 1,
				"pump_role": ["!=", INTAKE], "name": ["!=", self.name or ""]})
			if other:
				frappe.throw(f"{self.irrigation_section} already has an active pump ({other}). "
				             "Mark that one inactive first: each reading must belong to one pump.")

	def on_update(self):
		if self.pump_role == INTAKE:
			from upande_irrigation.patches.v1_0.link_transfer_pumps import link

			link(self.farm)
