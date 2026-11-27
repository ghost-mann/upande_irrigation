"""Water and Electricity Meter Reading, adopted from the retired upande_kaitet.

On v15 the arithmetic lived in a Client Script, so a reading saved any other way
(import, API, the dashboard) stored whatever units_used it was given. It moves to
validate(), which insert_preserving suppresses — migrated rows keep their stored
units_used verbatim (67 of the 82 v15 water rows use a x10 meter factor that the
form's formula does not, and silently recomputing them would change history).
"""

import frappe
from frappe.tests.utils import FrappeTestCase

from upande_irrigation.tests.helpers import NoCommit, make_warehouse

SECTION_A = "_Test Meter Section A"
SECTION_B = "_Test Meter Section B"


def _section(name):
	return make_warehouse(name, is_group=1)


class TestMeterReadings(NoCommit, FrappeTestCase):
	def setUp(self):
		frappe.db.delete("Electricity Meter Reading")
		frappe.db.delete("Water Meter Reading")

	def reading(self, doctype, **kw):
		return frappe.get_doc({"doctype": doctype, "date": "2026-09-01", **kw}).insert()

	def test_units_used_is_new_minus_previous(self):
		d = self.reading("Electricity Meter Reading", previous_reading=100, new_reading=130)
		self.assertEqual(d.units_used, 30)

	def test_a_reading_below_the_previous_is_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			self.reading("Electricity Meter Reading", previous_reading=100, new_reading=90)

	def test_previous_defaults_from_the_latest_reading(self):
		self.reading("Electricity Meter Reading", previous_reading=0, new_reading=500).submit()
		b = self.reading("Electricity Meter Reading", date="2026-09-02", new_reading=520)
		self.assertEqual(b.previous_reading, 500)
		self.assertEqual(b.units_used, 20)

	def test_water_previous_is_scoped_to_its_section(self):
		a, b = _section(SECTION_A), _section(SECTION_B)
		self.reading("Water Meter Reading", irrigation_section=a, previous_reading=0, new_reading=1000).submit()
		self.reading("Water Meter Reading", irrigation_section=b, previous_reading=0, new_reading=40).submit()
		nxt = self.reading("Water Meter Reading", irrigation_section=a, date="2026-09-02", new_reading=1010)
		self.assertEqual(nxt.previous_reading, 1000)
		self.assertEqual(nxt.units_used, 10)

	def test_a_back_dated_reading_takes_the_reading_before_it(self):
		"""An operator filling in a missed day: its baseline is the reading before
		that date, not the newest one (which would reject it as going backwards)."""
		self.reading("Electricity Meter Reading", date="2026-09-01", previous_reading=0, new_reading=12300).submit()
		self.reading("Electricity Meter Reading", date="2026-09-03", previous_reading=12400, new_reading=12500).submit()
		missed = self.reading("Electricity Meter Reading", date="2026-09-02", new_reading=12400)
		self.assertEqual(missed.previous_reading, 12300)
		self.assertEqual(missed.units_used, 100)

	def test_a_typed_previous_reading_is_kept(self):
		"""A new or replaced meter: the operator states its starting register."""
		self.reading("Electricity Meter Reading", previous_reading=0, new_reading=90000).submit()
		fresh = self.reading("Electricity Meter Reading", date="2026-09-02", previous_reading=15, new_reading=40)
		self.assertEqual(fresh.previous_reading, 15)
		self.assertEqual(fresh.units_used, 25)

	def test_cancelled_readings_are_not_a_baseline(self):
		first = self.reading("Electricity Meter Reading", previous_reading=0, new_reading=500)
		first.submit()
		first.cancel()
		nxt = self.reading("Electricity Meter Reading", date="2026-09-02", new_reading=520)
		self.assertEqual(nxt.previous_reading, 0)

	def test_migration_insert_keeps_stored_units(self):
		from upande_irrigation.migration import pull

		rec = {
			"name": "WMR-2026-01-99999", "creation": "2026-01-06 10:00:00", "modified": "2026-01-06 10:00:00",
			"owner": "Administrator", "modified_by": "Administrator", "docstatus": 1,
			"date": "2026-01-06 00:00:00", "irrigation_section": _section(SECTION_A),
			"previous_reading": 31633.0, "new_reading": 31647.0, "units_used": 140.0,
		}
		pull.insert_preserving("Water Meter Reading", [rec])
		self.assertEqual(frappe.db.get_value("Water Meter Reading", rec["name"], "units_used"), 140.0)


class TestReadingsBelongToAPump(NoCommit, FrappeTestCase):
	"""A reading names its pump; the section, farm and meter factor follow from it."""

	FARM = "_Test Pump Meter Farm"

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		from upande_irrigation.tests.helpers import make_farm

		make_farm(cls.FARM)
		cls.sec_a = make_warehouse("_Test PM Section A", is_group=1, farm=cls.FARM)
		cls.sec_b = make_warehouse("_Test PM Section B", is_group=1, farm=cls.FARM)

	def setUp(self):
		frappe.db.delete("Electricity Meter Reading")
		frappe.db.delete("Water Meter Reading")
		frappe.db.delete("Irrigation Pump Profile", {"farm": self.FARM})
		self.pa = self.pump(self.sec_a, "_PM Pump A", water_meter_multiplier=10, pump_flow_rate_m3_per_hr=25)
		self.pb = self.pump(self.sec_b, "_PM Pump B")

	def pump(self, section, name, **kw):
		return frappe.get_doc({"doctype": "Irrigation Pump Profile", "farm": self.FARM, "irrigation_section": section,
		                       "pump_name": name, **kw}).insert(ignore_permissions=True).name

	def water(self, **kw):
		return frappe.get_doc({"doctype": "Water Meter Reading", "date": "2026-09-01 07:00:00", **kw}).insert()

	def test_units_use_the_pump_multiplier(self):
		d = self.water(pump=self.pa, previous_reading=100, new_reading=130)
		self.assertEqual(d.units_used, 300)
		self.assertEqual(d.multiplier, 10)

	def test_previous_is_scoped_to_the_pump(self):
		self.water(pump=self.pa, previous_reading=0, new_reading=1000).submit()
		self.water(pump=self.pb, previous_reading=0, new_reading=40).submit()
		nxt = self.water(pump=self.pa, date="2026-09-02 07:00:00", new_reading=1010)
		self.assertEqual(nxt.previous_reading, 1000)
		self.assertEqual(nxt.units_used, 100)

	def test_a_back_dated_reading_between_two_takes_the_one_before(self):
		self.water(pump=self.pa, date="2026-09-01 07:00:00", previous_reading=0, new_reading=100).submit()
		self.water(pump=self.pa, date="2026-09-03 07:00:00", previous_reading=120, new_reading=140).submit()
		missed = self.water(pump=self.pa, date="2026-09-02 07:00:00", new_reading=120)
		self.assertEqual(missed.previous_reading, 100)

	def test_section_and_farm_come_from_the_pump(self):
		d = self.water(pump=self.pa, irrigation_section=self.sec_b, previous_reading=0, new_reading=1)
		self.assertEqual(d.irrigation_section, self.sec_a)
		self.assertEqual(d.farm, self.FARM)

	def test_meter_reading_rejects_an_intake_pump(self):
		intake = frappe.get_doc({"doctype": "Irrigation Pump Profile", "farm": self.FARM, "pump_role": "Reservoir intake",
		                         "pump_name": "_PM Intake"}).insert(ignore_permissions=True).name
		with self.assertRaises(frappe.ValidationError):
			self.water(pump=intake, previous_reading=0, new_reading=1)

	def test_capacity_flag(self):
		"""25 m³/h for 24 h is 600 m³; 70 units × 10 = 700 m³ in a day is more than the pump can deliver."""
		self.water(pump=self.pa, previous_reading=0, new_reading=1000).submit()
		ok = self.water(pump=self.pa, date="2026-09-02 07:00:00", new_reading=1050)
		self.assertFalse(ok.flag)
		ok.submit()
		high = self.water(pump=self.pa, date="2026-09-03 07:00:00", new_reading=1120)
		self.assertEqual(high.flag, "Above pump capacity")

	def test_changing_the_multiplier_keeps_old_units(self):
		d = self.water(pump=self.pa, previous_reading=0, new_reading=10)
		d.submit()
		frappe.db.set_value("Irrigation Pump Profile", self.pa, "water_meter_multiplier", 1)
		self.assertEqual(frappe.db.get_value("Water Meter Reading", d.name, "units_used"), 100)

	def test_electricity_uses_its_own_factor_and_kwh_rate(self):
		frappe.db.set_value("Irrigation Pump Profile", self.pb, {"electricity_meter_multiplier": 2, "pump_kwh_per_hr": 1})
		e = frappe.get_doc({"doctype": "Electricity Meter Reading", "date": "2026-09-01 07:00:00", "pump": self.pb,
		                    "previous_reading": 0, "new_reading": 5}).insert()
		self.assertEqual(e.units_used, 10)
