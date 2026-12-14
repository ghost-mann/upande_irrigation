"""Water Flow fetch: the farm's topology and live state in one payload.

Locks out: a section with no Pump Profile breaking the map; a block in two
shifts losing one of its runs; water shown flowing to a block whose pump is
forced off; the trend coming back newest-first.
"""

import datetime

import frappe
from frappe.tests.utils import FrappeTestCase

from upande_irrigation.api import flow
from upande_irrigation.tests.helpers import NoCommit, make_farm, make_warehouse
from upande_irrigation.tests.test_flow_actions import make_user

FARM = "_Test FL Farm"


class TestFlowFetch(NoCommit, FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_farm(FARM)
		cls.river = make_warehouse("_Test FL 23HA_SECTION", is_group=1, farm=FARM)
		cls.res = make_warehouse("_Test FL 56HA_SECTION", is_group=1, farm=FARM)
		cls.b = [make_warehouse(f"_FL MIMA BLK {i}", parent=cls.river, farm=FARM) for i in (1, 2, 3)]
		cls.c = [make_warehouse(f"_FL DAIRY BLK {i}", parent=cls.res, farm=FARM) for i in (1, 2)]
		for blk in cls.b + cls.c:
			frappe.get_doc({"doctype": "Irrigation Block Profile", "block": blk, "area_ha": 2, "tree_count": 500}).insert(ignore_permissions=True)
		for blk in cls.b[:2] + cls.c[:1]:
			frappe.get_doc({"doctype": "Tank And Valve", "asset_type": "Valve", "asset_label": f"VLV {blk}", "farm": FARM,
			                "block": blk}).insert(ignore_permissions=True)
		cls.valve = {blk: frappe.db.get_value("Tank And Valve", {"block": blk}, "name") for blk in cls.b[:2] + cls.c[:1]}
		cls.pump = frappe.get_doc({"doctype": "Irrigation Pump Profile", "farm": FARM, "irrigation_section": cls.river,
		                           "pump_name": "_FL River Pump", "water_source": "River direct", "pump_flow_rate_m3_per_hr": 38,
		                           "run_windows": [{"day": "Every day", "start_time": "00:00:00", "end_time": "23:59:00"}]}
		                          ).insert(ignore_permissions=True).name
		shifts = {"_FL - SHIFT A": [cls.b[0], cls.b[1]], "_FL - SHIFT B": [cls.b[1]], "_FL - SHIFT C": [cls.c[0]]}
		for shift, blocks in shifts.items():
			for blk in blocks:
				frappe.get_doc({"doctype": "Irrigation Shift Block", "parent": "Irrigation Scheduler", "parenttype": "Irrigation Scheduler",
				                "parentfield": "shift_blocks", "shift": shift, "block": blk, "farm": FARM, "is_active": 1}).db_insert()
		now = frappe.utils.now_datetime()
		h = datetime.timedelta(hours=1)
		frappe.get_doc({"doctype": "Irrigation Run Sheet", "farm": FARM, "date": now.date(), "runs": [
			{"shift": "_FL - SHIFT A", "section": cls.river, "pump": "_FL River Pump", "status": "Running",
			 "planned_start": now - h, "planned_end": now + h, "planned_hours": 2},
			{"shift": "_FL - SHIFT B", "section": cls.river, "pump": "_FL River Pump", "status": "Planned",
			 "planned_start": now + 3 * h, "planned_end": now + 4 * h, "planned_hours": 1},
			{"shift": "_FL - SHIFT C", "section": cls.res, "pump": "Default pump (no Pump Profile)", "status": "Running",
			 "planned_start": now - h, "planned_end": now + h, "planned_hours": 2},
		]}).insert(ignore_permissions=True)
		wr_day = now.date() - datetime.timedelta(days=8)
		for i in range(8):
			frappe.get_doc({"doctype": "Weather Reading", "farm": FARM, "date": wr_day + datetime.timedelta(days=i + 1),
			                "rainfall_mm": 0, "pan_cups": 10, "minimum_temperature": 12, "maximum_temperature": 28,
			                "irrometer_reading": [{"date": wr_day + datetime.timedelta(days=i + 1), "irrigation_block": cls.b[0],
			                                       "irrometer_1ft_reading": 10 + i, "irrometer_2ft_reading": 5 + i}]}
			               ).insert(ignore_permissions=True)
		frappe.get_doc({"doctype": "Irrigation Block Balance", "block": cls.b[0], "farm": FARM, "date": now.date() - datetime.timedelta(days=1),
		                "depletion_mm": 21, "raw_mm": 38}).insert(ignore_permissions=True)

	def tearDown(self):
		frappe.set_user("Administrator")

	def data(self):
		return flow.fetch(FARM)

	def section(self, d, name):
		return next(s for s in d["sections"] if s["name"] == name)

	def block(self, d, name):
		return next(b for s in d["sections"] for b in s["blocks"] if b["name"] == name)

	def test_shape_and_order(self):
		d = self.data()
		for k in ("farm", "farms", "now", "can_control", "intake", "sections", "valves"):
			self.assertIn(k, d)
		self.assertEqual(d["sections"][0]["name"], self.river)
		self.assertEqual(d["sections"][0]["source"], "River")
		self.assertTrue(d["sections"][0]["label"].endswith("ha"))
		self.assertTrue(d["can_control"])

	def test_fetch_without_pump_profiles(self):
		s = self.section(self.data(), self.res)
		self.assertIsNone(s["pump"]["profile"])
		self.assertEqual(s["source"], "Reservoir")
		self.assertTrue(s["pump"]["scheduled"])  # a Running run on its section
		self.assertIsNone(self.data()["intake"])

	def test_block_irrigating_needs_pump(self):
		self.assertTrue(self.block(self.data(), self.b[0])["irrigating"])
		flow.set_pump_override(self.pump, "Forced Off")
		d = self.data()
		self.assertFalse(self.section(d, self.river)["pump"]["running"])
		self.assertFalse(self.block(d, self.b[0])["irrigating"])
		flow.set_pump_override(self.pump, "Auto")

	def test_block_in_two_shifts(self):
		blk = self.block(self.data(), self.b[1])
		self.assertEqual(sorted(r["shift"] for r in blk["runs"]), ["_FL - SHIFT A", "_FL - SHIFT B"])
		self.assertTrue(blk["irrigating"])

	def test_block_without_valve_never_irrigates(self):
		self.assertFalse(self.block(self.data(), self.b[2])["irrigating"])
		self.assertEqual(self.block(self.data(), self.b[2])["valves"], [])

	def test_tension_latest_and_trend(self):
		t = self.block(self.data(), self.b[0])["tension"]
		self.assertEqual(t["d30"], 17)
		self.assertEqual(t["d60"], 12)
		self.assertEqual(t["trend"], [11, 12, 13, 14, 15, 16, 17])
		self.assertIsNone(self.block(self.data(), self.b[2])["tension"])

	def test_balance_latest(self):
		self.assertEqual(self.block(self.data(), self.b[0])["balance"]["depletion_mm"], 21)

	def test_group_and_label_parsing(self):
		self.assertEqual(flow._block_label("MIMA BLK 9 - KL"), ("MIMA", "BLK 9"))
		self.assertEqual(flow._block_label("BLOCK BLK 1 - KL"), ("", "BLK 1"))
		self.assertEqual(flow._section_label("23HA_SECTION - KL"), "23 ha")
		self.assertEqual(flow._section_label("Endebess - KL"), "Endebess")

	def test_valves_keyed_by_name(self):
		d = self.data()
		v = d["valves"][self.valve[self.b[0]]]
		self.assertEqual(v["effective_state"], "ON")
		self.assertEqual(self.block(d, self.b[0])["valves"], [self.valve[self.b[0]]])

	def test_default_farm_is_the_one_with_most_blocks(self):
		counts = frappe.db.sql("""SELECT farm, COUNT(*) n FROM `tabIrrigation Block Profile` WHERE is_active = 1 AND IFNULL(farm, '') != ''
		                          GROUP BY farm ORDER BY n DESC, farm ASC""", as_dict=True)
		self.assertEqual(flow.fetch()["farm"], counts[0].farm)

	def test_overnight_cycle_on_yesterdays_sheet_runs_the_pump(self):
		sec = make_warehouse("_Test FL 70HA_SECTION", is_group=1, farm=FARM)
		blk = make_warehouse("_FL WESA BLK 1", parent=sec, farm=FARM)
		frappe.get_doc({"doctype": "Irrigation Block Profile", "block": blk, "area_ha": 2, "tree_count": 500}).insert(ignore_permissions=True)
		frappe.get_doc({"doctype": "Irrigation Pump Profile", "farm": FARM, "irrigation_section": sec, "pump_name": "_FL Night Pump",
		                "pump_flow_rate_m3_per_hr": 30}).insert(ignore_permissions=True)
		now = frappe.utils.now_datetime()
		frappe.get_doc({"doctype": "Irrigation Run Sheet", "farm": FARM, "date": now.date() - datetime.timedelta(days=1), "runs": [
			{"shift": "_FL - SHIFT N", "section": sec, "pump": "_FL Night Pump", "status": "Planned",
			 "planned_start": now - datetime.timedelta(hours=10), "planned_end": now + datetime.timedelta(hours=1), "planned_hours": 11}]}
		).insert(ignore_permissions=True)
		self.assertTrue(self.section(self.data(), sec)["pump"]["scheduled"])

	def test_pump_without_run_windows_shows_the_default_window(self):
		sec = make_warehouse("_Test FL 65HA_SECTION", is_group=1, farm=FARM)
		blk = make_warehouse("_FL BONDENI BLK 1", parent=sec, farm=FARM)
		frappe.get_doc({"doctype": "Irrigation Block Profile", "block": blk, "area_ha": 2, "tree_count": 500}).insert(ignore_permissions=True)
		frappe.get_doc({"doctype": "Irrigation Pump Profile", "farm": FARM, "irrigation_section": sec,
		                "pump_name": "_FL Windowless Pump"}).insert(ignore_permissions=True)
		s = frappe.get_cached_doc("Irrigation Settings")
		hhmm = lambda t: frappe.utils.get_time(str(t)).strftime("%H:%M")  # noqa: E731
		want = [[hhmm(s.default_window_start), hhmm(s.default_window_end)]]
		self.assertEqual(self.section(self.data(), sec)["pump"]["windows_today"], want)

	def test_latest_balance_is_one_row_per_block(self):
		frappe.get_doc({"doctype": "Irrigation Block Balance", "block": self.b[0], "farm": FARM,
		                "date": frappe.utils.add_days(frappe.utils.today(), -30), "depletion_mm": 5, "raw_mm": 38}).insert(ignore_permissions=True)
		rows = flow._latest_balance([self.b[0], self.b[1]])
		self.assertEqual(list(rows), [self.b[0]])
		self.assertEqual(rows[self.b[0]].depletion_mm, 21)

	def test_balance_has_block_date_index(self):
		# the newest-row-per-block query runs on every 30 s poll over an ever-growing table
		self.assertTrue(frappe.db.has_index("tabIrrigation Block Balance", "block_date_index"))

	def test_tension_rows_are_limited_in_sql(self):
		rows = flow._recent_tension([self.b[0]])
		self.assertEqual(len(rows[self.b[0]]), 7)
		self.assertEqual(rows[self.b[0]][0].irrometer_1ft_reading, 17)

	def test_can_control_false_for_agriculture_user(self):
		frappe.set_user(make_user("_fl_viewer@example.com", ["Agriculture User"]))
		self.assertFalse(flow.fetch(FARM)["can_control"])
