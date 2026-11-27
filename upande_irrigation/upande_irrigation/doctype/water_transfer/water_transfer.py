"""Controller for Water Transfer: the main pump's log, river → reservoir.

Hours, m³ and kWh are worked out from the start/stop times and meter readings,
with the pump's meter factors (the Lokitela reservoir water meter counts in
10 m³). Only drafts are computed: submitted history keeps what was stored."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from upande_irrigation.meters import INTAKE, capacity_flag, pump_of


def hours_between(start, stop):
	"""Hours from `start` to `stop`, both decimal hours of the day (13.5 = 13:30).
	A stop earlier than the start ran past midnight."""
	h = flt(stop) - flt(start)
	return round(h + 24 if h < 0 else h, 4)


def _as_time(hours):
	secs = int(round(hours * 3600))
	return f"{secs // 3600}:{secs % 3600 // 60:02d}:{secs % 60:02d}"


class WaterTransfer(Document):
	def validate(self):
		if not self.pump and self.farm:
			intakes = frappe.get_all("Irrigation Pump Profile", filters={"farm": self.farm, "pump_role": INTAKE}, pluck="name")
			if len(intakes) == 1:
				self.pump = intakes[0]
		pump = pump_of(self.pump)
		if self.pump:
			if not pump or pump.pump_role != INTAKE:
				frappe.throw(_("{0} is not a main pump (Reservoir intake). Section pumps are logged as meter readings.").format(self.pump))
			self.farm = self.farm or pump.farm
		if self.docstatus != 0:
			return
		self.fill_starts()
		hours = None
		if self.start_time not in (None, "") and self.stop_time not in (None, ""):
			hours = hours_between(self.start_time, self.stop_time)
			self.total_hours = _as_time(hours)
		wf = flt(pump.water_meter_multiplier) or 1 if pump else 1
		ef = flt(pump.electricity_meter_multiplier) or 1 if pump else 1
		for start, stop, out, factor, what in (
			("water_meter_reading_start", "water_meter_reading_stop", "water_used", wf, _("Water")),
			("electricity_meter_reading_start", "electricity_meter_reading_stop", "electricity_used", ef, _("Electricity")),
		):
			a, b = self.get(start), self.get(stop)
			if a in (None, "") or b in (None, "") or not flt(b):
				continue
			if flt(b) < flt(a):
				frappe.throw(_("{0} meter stop ({1}) is below its start ({2}).").format(what, flt(b), flt(a)),
				             title=_("Meter went backwards"))
			self.set(out, round((flt(b) - flt(a)) * factor, 3))
		self.flag = None
		if pump and hours:
			self.flag = capacity_flag(self.water_used, pump.pump_flow_rate_m3_per_hr, hours) or \
				capacity_flag(self.electricity_used, pump.pump_kwh_per_hr, hours)

	def fill_starts(self):
		"""Start readings default to the previous transfer's stop readings on the same pump."""
		if not self.pump:
			return
		need = [f for f in ("water_meter_reading_start", "electricity_meter_reading_start") if not flt(self.get(f))]
		if not need:
			return
		prev = frappe.get_all(
			"Water Transfer",
			filters={"pump": self.pump, "docstatus": ["<", 2], "name": ["!=", self.name or ""], "date": ["<=", self.date]},
			fields=["water_meter_reading_stop", "electricity_meter_reading_stop"],
			order_by="date desc, stop_time desc, creation desc", limit=1)
		if prev:
			if "water_meter_reading_start" in need:
				self.water_meter_reading_start = prev[0].water_meter_reading_stop
			if "electricity_meter_reading_start" in need:
				self.electricity_meter_reading_start = prev[0].electricity_meter_reading_stop
