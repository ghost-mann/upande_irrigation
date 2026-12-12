"""Data entry API: one list / save / submit service behind every manual record tab.

Locks out: a tab offered for a doctype the site does not have; a client filter key
reaching the query unchecked; the farm or period filter ignored; a weather gap
not flagged; a save that skips the user's permissions; child rows lost or
duplicated on re-save; a read-only tab accepting writes; a Single's table row
saved anywhere but on the Single.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from upande_irrigation.api import entry as E
from upande_irrigation.tests.helpers import NoCommit, make_farm, make_warehouse

FARM = "_Test Entry Farm"
OTHER = "_Test Entry Farm 2"
NOBODY = "_test_entry_noroles@example.com"


def _weather(farm, date, **kw):
	return frappe.get_doc({"doctype": "Weather Reading", "farm": farm, "date": date, "rainfall_mm": 0, "pan_cups": 10,
	                       "minimum_temperature": 12, "maximum_temperature": 28, **kw}).insert(ignore_permissions=True)


class TestEntryApi(NoCommit, FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_farm(FARM)
		make_farm(OTHER)
		cls.section = make_warehouse("_Test Entry Section", is_group=1, farm=FARM)
		cls.block = make_warehouse("_Test Entry Block", parent=cls.section, farm=FARM)
		cls.other_section = make_warehouse("_Test Entry Section 2", is_group=1, farm=OTHER)

	def tearDown(self):
		frappe.set_user("Administrator")

	def test_types_hide_missing_doctypes(self):
		fake = dict(E.TYPES["weather"], doctype="_No Such Doctype XYZ")
		with patch.dict(E.TYPES, {"ghost": fake}):
			tabs = {t["tab"]: t for t in E.types()}
		self.assertNotIn("ghost", tabs)
		self.assertIn("weather", tabs)
		w = tabs["weather"]
		self.assertEqual(w["doctype"], "Weather Reading")
		self.assertTrue(w["can_create"])
		rain = next(c for c in w["columns"] if c["fieldname"] == "rainfall_mm")
		self.assertEqual(rain["fieldtype"], "Float")
		self.assertTrue(rain["label"])
		self.assertTrue(tabs["transfers"]["can_submit"])
		self.assertFalse(tabs["weather"]["can_submit"])
		self.assertIn("irrometer_1ft_reading", [f["fieldname"] for f in w["child_fields"]])
		for tab in ("shifts", "expected_rain", "pumps", "blocks", "stages"):
			self.assertIn(tab, tabs)

	def test_list_filters_by_farm_and_dates(self):
		for sec, farm, day in ((self.section, FARM, "2026-03-01"), (self.section, FARM, "2026-03-20"),
		                       (self.other_section, OTHER, "2026-03-02")):
			frappe.get_doc({"doctype": "Irrigation Season Stage", "section": sec, "stage": "Maintenance",
			                "from_date": day}).insert(ignore_permissions=True)
		out = E.list_rows("stages", farm=FARM, from_date="2026-03-01", to_date="2026-03-10",
		                  filters={"section": self.section, "owner": "nobody", "name": ["like", "%"]})
		self.assertEqual(out["total"], 1)
		self.assertEqual([str(r["from_date"]) for r in out["rows"]], ["2026-03-01"])
		self.assertEqual(out["missing_days"], [])
		both = E.list_rows("stages", from_date="2026-03-01", to_date="2026-03-31")
		self.assertGreaterEqual(both["total"], 3)
		paged = E.list_rows("stages", farm=FARM, start=0, page_length=1)
		self.assertEqual(len(paged["rows"]), 1)
		self.assertEqual(paged["total"], 2)

	def test_datetime_date_field_compares_by_day(self):
		pump = frappe.get_doc({"doctype": "Irrigation Pump Profile", "farm": FARM, "irrigation_section": self.section,
		                       "pump_name": "_Entry Sec Pump", "water_meter_multiplier": 1,
		                       "electricity_meter_multiplier": 1}).insert(ignore_permissions=True).name
		frappe.get_doc({"doctype": "Electricity Meter Reading", "pump": pump, "date": "2026-03-05 17:30:00",
		                "new_reading": 100}).insert(ignore_permissions=True)
		out = E.list_rows("electricity", farm=FARM, from_date="2026-03-05", to_date="2026-03-05")
		self.assertEqual(out["total"], 1)

	def test_weather_missing_days(self):
		for d in ("2026-04-01", "2026-04-02", "2026-04-04"):
			_weather(FARM, d)
		out = E.list_rows("weather", farm=FARM, from_date="2026-04-01", to_date="2026-04-04")
		self.assertEqual(out["missing_days"], ["2026-04-03"])
		self.assertEqual(out["total"], 3)
		self.assertEqual(E.list_rows("weather", from_date="2026-04-01", to_date="2026-04-04")["missing_days"], [])

	def test_save_respects_permissions(self):
		if not frappe.db.exists("User", NOBODY):
			frappe.get_doc({"doctype": "User", "email": NOBODY, "first_name": "Entry", "send_welcome_email": 0,
			                "user_type": "System User"}).insert(ignore_permissions=True)
		frappe.set_user(NOBODY)
		with self.assertRaises(frappe.PermissionError):
			E.save("weather", {"farm": FARM, "date": "2026-04-10", "rainfall_mm": 1, "pan_cups": 1,
			                   "minimum_temperature": 10, "maximum_temperature": 20})
		with self.assertRaises(frappe.PermissionError):
			E.save("shifts", {"shift": "_TE - SHIFT 9", "block": self.block, "farm": FARM})

	def test_save_weather_with_irrometer_rows(self):
		saved = E.save("weather", {"farm": FARM, "date": "2026-05-01", "rainfall_mm": 2, "pan_cups": 12,
		                           "minimum_temperature": 11, "maximum_temperature": 27, "z_value": 99, "owner": "x",
		                           "irrometer_reading": [{"date": "2026-05-01", "irrigation_block": self.block,
		                                                  "irrometer_1ft_reading": 20, "sensor": "spoofed"}]})
		doc = frappe.get_doc("Weather Reading", saved["name"])
		self.assertEqual(doc.owner, "Administrator")
		self.assertNotEqual(doc.z_value, 99)
		self.assertEqual(len(doc.irrometer_reading), 1)
		self.assertFalse(doc.irrometer_reading[0].sensor)
		row = doc.irrometer_reading[0]
		saved = E.save("weather", {"name": doc.name, "rainfall_mm": 5, "irrometer_reading": [
			{"name": row.name, "irrometer_1ft_reading": 35},
			{"date": "2026-05-01", "irrigation_block": self.block, "irrometer_2ft_reading": 40}]})
		doc = frappe.get_doc("Weather Reading", doc.name)
		self.assertEqual(doc.rainfall_mm, 5)
		self.assertEqual(sorted((r.irrometer_1ft_reading, r.irrometer_2ft_reading) for r in doc.irrometer_reading),
		                 [(0, 40), (35, 0)])
		self.assertIn(row.name, [r.name for r in doc.irrometer_reading])
		E.save("weather", {"name": doc.name, "irrometer_reading": []})
		self.assertEqual(frappe.db.count("Irrometer Reading", {"parent": doc.name}), 0)

	def test_transfer_submit_and_cancel(self):
		frappe.get_doc({"doctype": "Irrigation Pump Profile", "farm": FARM, "pump_role": "Reservoir intake",
		                "pump_name": "_Entry Main", "water_meter_multiplier": 10,
		                "electricity_meter_multiplier": 1}).insert(ignore_permissions=True)
		saved = E.save("transfers", {"farm": FARM, "date": "2026-05-02", "start_time": 7, "stop_time": 9,
		                             "water_meter_reading_start": 100, "water_meter_reading_stop": 110})
		self.assertEqual(saved["water_used"], 100)  # controller math ran
		self.assertEqual(saved["docstatus"], 0)
		self.assertEqual(E.act("transfers", saved["name"], "submit")["docstatus"], 1)
		self.assertEqual(E.act("transfers", saved["name"], "cancel")["docstatus"], 2)
		with self.assertRaises(frappe.ValidationError):
			E.act("weather", _weather(FARM, "2026-05-03").name, "submit")
		with self.assertRaises(frappe.ValidationError):
			E.act("transfers", saved["name"], "delete")

	def test_read_only_tab_refuses_save(self):
		if "sensors" not in E.TYPES or not frappe.db.exists("DocType", E.TYPES["sensors"]["doctype"]):
			self.skipTest("no Sensor Reading on this site")
		self.assertTrue(E.TYPES["sensors"]["read_only"])
		with self.assertRaises(frappe.ValidationError):
			E.save("sensors", {"sensor_name": "x", "value": 1})
		with self.assertRaises(frappe.ValidationError):
			E.save("nope", {})

	def test_shifts_tab_saves_into_scheduler(self):
		saved = E.save("shifts", {"shift": "_TE - SHIFT 1", "block": self.block, "farm": FARM, "section": self.section,
		                          "is_active": 1, "application_rate_mm_hr": 2.5, "parent": "elsewhere"})
		self.assertTrue(saved["name"])
		sched = frappe.get_doc("Irrigation Scheduler")
		row = next(r for r in sched.shift_blocks if r.name == saved["name"])
		self.assertEqual((row.shift, row.application_rate_mm_hr), ("_TE - SHIFT 1", 2.5))
		listed = E.list_rows("shifts", farm=FARM)
		self.assertEqual([r["shift"] for r in listed["rows"]], ["_TE - SHIFT 1"])
		self.assertEqual(listed["total"], 1)
		self.assertEqual(E.list_rows("shifts", farm=FARM, filters={"is_active": 0})["total"], 0)
		n = len(sched.shift_blocks)
		E.save("shifts", {"name": saved["name"], "is_active": 0})
		sched = frappe.get_doc("Irrigation Scheduler")
		self.assertEqual(len(sched.shift_blocks), n)
		self.assertEqual(next(r for r in sched.shift_blocks if r.name == saved["name"]).is_active, 0)

	def test_expected_rain_rows_live_on_settings(self):
		saved = E.save("expected_rain", {"farm": FARM, "jan": 40, "feb": 30})
		rows = E.list_rows("expected_rain", farm=FARM)["rows"]
		self.assertEqual([(r["name"], r["jan"]) for r in rows], [(saved["name"], 40)])
