"""api.resources.fetch: usage per pump for the Water & Energy charts.

Locks out: the tab reading only Reservoir Pumping Record (empty on live) and
missing Water Transfer; a river-direct section counted as reservoir draw;
legacy rows with no pump dropped from the farm totals.
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, nowdate

from upande_irrigation.api import resources
from upande_irrigation.tests.helpers import NoCommit, make_farm, make_warehouse

FARM = "_Test Res Farm"


class TestResourcesFetch(NoCommit, FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_farm(FARM)
		cls.res_sec = make_warehouse("_Test Res 56HA_SECTION", is_group=1, farm=FARM)
		cls.riv_sec = make_warehouse("_Test Res 23HA_SECTION", is_group=1, farm=FARM)
		cls.old_sec = make_warehouse("_Test Res Old Section", is_group=1, farm=FARM)

	def setUp(self):
		for dt in ("Water Transfer", "Water Meter Reading", "Electricity Meter Reading", "Irrigation Pump Profile"):
			frappe.db.delete(dt, {"farm": FARM})
		frappe.db.delete("Water Meter Reading", {"irrigation_section": self.old_sec})
		mk = lambda **kw: frappe.get_doc({"doctype": "Irrigation Pump Profile", "farm": FARM, **kw}).insert(ignore_permissions=True).name  # noqa: E731
		self.intake = mk(pump_role="Reservoir intake", pump_name="_Res Main", water_meter_multiplier=10)
		self.p56 = mk(irrigation_section=self.res_sec, pump_name="_Res 56")
		self.p23 = mk(irrigation_section=self.riv_sec, pump_name="_Res 23", water_source="River direct")
		self.today = nowdate()
		self.yday = add_days(self.today, -1)

	def water(self, pump=None, section=None, prev=0, new=0, day=None):
		d = frappe.get_doc({"doctype": "Water Meter Reading", "date": f"{day or self.today} 07:00:00", "pump": pump,
		                    "irrigation_section": section, "previous_reading": prev, "new_reading": new}).insert()
		d.submit()

	def test_transfers_feed_the_reservoir(self):
		frappe.get_doc({"doctype": "Water Transfer", "farm": FARM, "date": self.today, "start_time": 7, "stop_time": 14,
		                "water_meter_reading_start": 100, "water_meter_reading_stop": 161,
		                "electricity_meter_reading_start": 0, "electricity_meter_reading_stop": 305}).insert().submit()
		got = resources.fetch(days=7, farm=FARM)
		self.assertEqual(got["intake"]["water"][-1], 610)
		self.assertEqual(got["intake"]["elec"][-1], 305)
		self.assertEqual(got["intake"]["eff"][-1], 2.0)
		self.assertIsNone(got["intake"]["water"][0])
		self.assertEqual(got["totals"]["inflow_m3"], 610)

	def test_river_direct_is_not_reservoir_draw(self):
		self.water(self.p56, new=100, day=self.yday)
		self.water(self.p56, prev=100, new=150)
		self.water(self.p23, new=40, day=self.yday)
		self.water(self.p23, prev=40, new=70)
		got = resources.fetch(days=7, farm=FARM)
		self.assertEqual(got["balance"]["draw"][-1], 50)
		self.assertEqual(len(got["balance"]["excluded"]), 1)
		self.assertTrue(got["balance"]["excluded"][0].endswith("23 ha"))

	def test_legacy_rows_count_as_unassigned_only_for_the_farm(self):
		self.water(section=self.old_sec, new=5)
		got = resources.fetch(days=7, farm=FARM)
		self.assertIn("Unassigned", [s["key"] for s in got["sections"]])
		one = resources.fetch(days=7, farm=FARM, pump=self.p56)
		self.assertEqual([s["key"] for s in one["sections"]], [self.p56])

	def test_weekly_granularity_for_a_quarter(self):
		got = resources.fetch(days=90, farm=FARM)
		self.assertEqual(got["meta"]["granularity"], "week")
		self.assertEqual(len(got["meta"]["labels"]), len(got["intake"]["water"]))

	def test_a_chosen_range_is_used(self):
		got = resources.fetch(farm=FARM, from_date="2026-10-01", to_date="2026-10-07")
		self.assertEqual((got["meta"]["start_date"], got["meta"]["end_date"]), ("2026-10-01", "2026-10-07"))
		self.assertEqual(len(got["meta"]["labels"]), 7)
