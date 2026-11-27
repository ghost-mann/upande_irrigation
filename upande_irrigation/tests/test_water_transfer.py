"""Water Transfer: the main pump's log, river → reservoir.

Locks out: hours typed by hand that disagree with start/stop (07:00–14:00 stored
as 6:30 on Lokitela); a run past midnight counted as negative hours; the 10 m³
meter factor applied by some staff and not others; history recomputed.
"""

import frappe
from frappe.tests.utils import FrappeTestCase

from upande_irrigation.tests.helpers import NoCommit, make_farm, make_warehouse
from upande_irrigation.upande_irrigation.doctype.water_transfer.water_transfer import hours_between

FARM = "_Test WT Farm"


class TestHours(FrappeTestCase):
	def test_same_day(self):
		self.assertAlmostEqual(hours_between(7.0, 14.0), 7.0)

	def test_overnight_hours(self):
		self.assertAlmostEqual(hours_between(18.0, 6.0), 12.0)

	def test_decimal_hours_are_hours_not_minutes(self):
		self.assertAlmostEqual(hours_between(7.67, 12.83), 5.16)


class TestWaterTransfer(NoCommit, FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_farm(FARM)
		cls.sec = make_warehouse("_Test WT Section", is_group=1, farm=FARM)

	def setUp(self):
		frappe.db.delete("Water Transfer", {"farm": FARM})
		frappe.db.delete("Irrigation Pump Profile", {"farm": FARM})
		self.intake = frappe.get_doc({"doctype": "Irrigation Pump Profile", "farm": FARM, "pump_role": "Reservoir intake",
		                              "pump_name": "_WT Main", "water_meter_multiplier": 10,
		                              "pump_flow_rate_m3_per_hr": 100}).insert(ignore_permissions=True).name

	def transfer(self, **kw):
		return frappe.get_doc({"doctype": "Water Transfer", "farm": FARM, "date": "2026-10-05", **kw}).insert()

	def test_volume_uses_the_intake_multiplier(self):
		t = self.transfer(start_time=14, stop_time=21, water_meter_reading_start=47576, water_meter_reading_stop=47637,
		                  electricity_meter_reading_start=1000, electricity_meter_reading_stop=1236)
		self.assertEqual(t.water_used, 610)
		self.assertEqual(t.electricity_used, 236)
		self.assertEqual(str(t.total_hours), "7:00:00")

	def test_intake_is_filled_in(self):
		t = self.transfer(start_time=7, stop_time=8, water_meter_reading_start=1, water_meter_reading_stop=2)
		self.assertEqual(t.pump, self.intake)

	def test_a_section_pump_is_refused(self):
		sp = frappe.get_doc({"doctype": "Irrigation Pump Profile", "farm": FARM, "irrigation_section": self.sec,
		                     "pump_name": "_WT Section"}).insert(ignore_permissions=True).name
		with self.assertRaises(frappe.ValidationError):
			self.transfer(pump=sp, start_time=7, stop_time=8)

	def test_start_defaults_from_last_stop(self):
		self.transfer(date="2026-10-04", start_time=7, stop_time=8, water_meter_reading_start=100, water_meter_reading_stop=150,
		              electricity_meter_reading_start=10, electricity_meter_reading_stop=20).submit()
		t = self.transfer(start_time=7, stop_time=8, water_meter_reading_stop=160, electricity_meter_reading_stop=25)
		self.assertEqual(t.water_meter_reading_start, 150)
		self.assertEqual(t.electricity_meter_reading_start, 20)
		self.assertEqual(t.water_used, 100)

	def test_capacity_flag(self):
		t = self.transfer(start_time=7, stop_time=8, water_meter_reading_start=0, water_meter_reading_stop=20)
		self.assertEqual(t.flag, "Above pump capacity")

	def test_submitted_history_is_not_recomputed(self):
		t = self.transfer(start_time=7, stop_time=14, water_meter_reading_start=0, water_meter_reading_stop=50)
		t.submit()
		frappe.db.set_value("Water Transfer", t.name, "water_used", 999)
		t.reload()
		t.farm = FARM  # allow_on_submit save
		t.save()
		self.assertEqual(frappe.db.get_value("Water Transfer", t.name, "water_used"), 999)

	def test_linking_leaves_values_unchanged(self):
		from upande_irrigation.patches.v1_0.link_transfer_pumps import link

		t = self.transfer(start_time=7, stop_time=14, water_meter_reading_start=0, water_meter_reading_stop=50)
		t.submit()
		frappe.db.set_value("Water Transfer", t.name, {"pump": None, "water_used": 4321})
		link()
		self.assertEqual(frappe.db.get_value("Water Transfer", t.name, ["pump", "water_used"]), (self.intake, 4321))
