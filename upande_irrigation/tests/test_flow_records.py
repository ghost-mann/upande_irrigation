"""Water Flow fetch: reservoir inflow and the records linked to each node.

Locks out: Water Transfer and Reservoir Pumping Record added together (double
counting the same water); a transfer with no farm counted for the wrong farm;
an older meter reading shown as the latest.
"""

import datetime

import frappe
from frappe.tests.utils import FrappeTestCase

from upande_irrigation.api import flow
from upande_irrigation.tests.helpers import NoCommit, make_farm, make_warehouse

FARM = "_Test FR Farm"
OTHER = "_Test FR Other Farm"


class TestFlowRecords(NoCommit, FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for f in (FARM, OTHER):
			make_farm(f)
		cls.sec = make_warehouse("_Test FR 56HA_SECTION", is_group=1, farm=FARM)
		cls.blk = make_warehouse("_FR MIMA BLK 1", parent=cls.sec, farm=FARM)
		osec = make_warehouse("_Test FR Other Section", is_group=1, farm=OTHER)
		for b, f in ((cls.blk, FARM), (make_warehouse("_FR Other BLK 1", parent=osec, farm=OTHER), OTHER)):
			frappe.get_doc({"doctype": "Irrigation Block Profile", "block": b, "area_ha": 2, "tree_count": 500}).insert(ignore_permissions=True)
		cls.today = frappe.utils.getdate()
		cls.pump = frappe.get_doc({"doctype": "Irrigation Pump Profile", "farm": FARM, "irrigation_section": cls.sec,
		                           "pump_name": "_FR Pump", "pump_flow_rate_m3_per_hr": 44, "manual_state": "Forced On"}
		                          ).insert(ignore_permissions=True).name
		for day, used in ((cls.today - datetime.timedelta(days=2), 100), (cls.today - datetime.timedelta(days=1), 128)):
			frappe.get_doc({"doctype": "Water Meter Reading", "irrigation_section": cls.sec, "date": f"{day} 06:10:00",
			                "previous_reading": 0, "new_reading": used, "units_used": used}).insert(ignore_permissions=True)

	def tearDown(self):
		frappe.set_user("Administrator")
		for dt, names in (("Water Transfer", self._made_wt), ("Reservoir Pumping Record", self._made_rpr)):
			if names:
				frappe.db.delete(dt, {"name": ["in", names]})
			names.clear()

	_made_wt, _made_rpr = [], []

	def transfer(self, used, farm=FARM, day=None):
		doc = frappe.get_doc({"doctype": "Water Transfer", "farm": farm, "date": day or self.today, "start_time": 5, "stop_time": 13,
		                       "water_meter_reading_start": 0, "water_meter_reading_stop": used / 10, "water_used": used}
		                     ).insert(ignore_permissions=True)
		self._made_wt.append(doc.name)
		return doc

	def rpr(self, used, day=None):
		doc = frappe.get_doc({"doctype": "Reservoir Pumping Record", "farm": FARM, "date": day or self.today,
		                       "volume_of_water_used_m3": used}).insert(ignore_permissions=True)
		self._made_rpr.append(doc.name)
		return doc

	def test_inflow_prefers_water_transfer(self):
		self.transfer(570)
		self.rpr(400)
		r = flow.fetch(FARM)["reservoir"]
		self.assertEqual((r["inflow_m3"], r["inflow_source"]), (570, "Water Transfer"))

	def test_inflow_falls_back_to_rpr(self):
		self.rpr(400)
		r = flow.fetch(FARM)["reservoir"]
		self.assertEqual((r["inflow_m3"], r["inflow_source"], r["inflow_date"]), (400, "Reservoir Pumping Record", str(self.today)))

	def test_inflow_uses_latest_day_when_none_today(self):
		self.transfer(300, day=self.today - datetime.timedelta(days=3))
		r = flow.fetch(FARM)["reservoir"]
		self.assertEqual((r["inflow_m3"], r["inflow_date"]), (300, str(self.today - datetime.timedelta(days=3))))

	def test_inflow_ignores_unfarmed_transfer_on_multi_farm_site(self):
		doc = self.transfer(999)
		frappe.db.set_value("Water Transfer", doc.name, "farm", None)
		r = flow.fetch(FARM)["reservoir"]
		self.assertNotEqual(r["inflow_m3"], 999)

	def test_records_latest_per_node(self):
		rec = flow.fetch(FARM)["records"]["section"][self.sec]["Water Meter Reading"]
		self.assertTrue(rec["date"].startswith(str(self.today - datetime.timedelta(days=1))))
		self.assertIn("m³", rec["summary"])

	def test_draw_sums_running_reservoir_pumps(self):
		self.assertEqual(flow.fetch(FARM)["reservoir"]["draw_m3_hr"], 44)
