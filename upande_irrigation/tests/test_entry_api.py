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


def _intake():
	"""The farm's one reservoir intake (meter factor 10), shared by the tests that log transfers."""
	return frappe.db.get_value("Irrigation Pump Profile", {"farm": FARM, "pump_role": "Reservoir intake"}) or \
		frappe.get_doc({"doctype": "Irrigation Pump Profile", "farm": FARM, "pump_role": "Reservoir intake",
		                "pump_name": "_Entry Main", "water_meter_multiplier": 10,
		                "electricity_meter_multiplier": 1}).insert(ignore_permissions=True).name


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

	def nobody(self):
		if not frappe.db.exists("User", NOBODY):
			frappe.get_doc({"doctype": "User", "email": NOBODY, "first_name": "Entry", "send_welcome_email": 0,
			                "user_type": "System User"}).insert(ignore_permissions=True)
		return NOBODY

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

	def test_a_stage_still_in_force_shows_in_a_later_period(self):
		# A season stage is a setting: one that began before the period is still the
		# one in force, so it must be listed; one that starts after the period is not.
		for day in ("2026-01-01", "2026-04-01"):
			doc = frappe.get_doc({"doctype": "Irrigation Season Stage", "section": self.section,
			                      "stage": "Maintenance", "from_date": day}).insert(ignore_permissions=True)
			self.addCleanup(frappe.delete_doc, "Irrigation Season Stage", doc.name, force=True)
		out = E.list_rows("stages", farm=FARM, from_date="2026-03-01", to_date="2026-03-10",
		                  filters={"section": self.section})
		self.assertEqual([str(r["from_date"]) for r in out["rows"]], ["2026-01-01"])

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
		frappe.set_user(self.nobody())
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
		_intake()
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

	def _isolate(self):
		"""These tests add shift rows to the Single; undo them so other tests listing
		the farm's shifts do not see them."""
		frappe.db.savepoint("te_shift")
		self.addCleanup(lambda: (frappe.db.rollback(save_point="te_shift"),
		                         frappe.clear_document_cache("Irrigation Scheduler", "Irrigation Scheduler")))

	def _shift_rows(self, shift):
		return [r for r in frappe.get_doc("Irrigation Scheduler").shift_blocks if r.shift == shift]

	def test_a_shift_level_edit_applies_to_every_block_of_the_shift(self):
		self._isolate()
		self.assertIn("every block", next(t for t in E.types() if t["tab"] == "shifts")["note"])
		two = make_warehouse("_Test Entry Block 2", parent=self.section, farm=FARM)
		base = {"shift": "_TE - SHIFT 5", "farm": FARM, "section": self.section, "is_active": 1,
		        "application_rate_mm_hr": 2.34, "irrigation_coverage": 59}
		first = E.save("shifts", {**base, "block": self.block})
		E.save("shifts", {**base, "block": two})
		E.save("shifts", {"name": first["name"], "is_active": 0, "irrigation_coverage": 62})
		rows = self._shift_rows("_TE - SHIFT 5")
		self.assertEqual(len(rows), 2)
		self.assertEqual({(r.is_active, r.irrigation_coverage) for r in rows}, {(0, 62)})

	def test_a_new_block_row_inherits_the_shift_values(self):
		self._isolate()
		two = make_warehouse("_Test Entry Block 2", parent=self.section, farm=FARM)
		E.save("shifts", {"shift": "_TE - SHIFT 6", "block": self.block, "farm": FARM, "section": self.section,
		                  "is_active": 1, "application_rate_mm_hr": 2.98, "irrigation_coverage": 59})
		# what the panel sends for a new row with those fields left blank (Check unticked)
		E.save("shifts", {"shift": "_TE - SHIFT 6", "block": two, "farm": None, "section": None, "is_active": 0,
		                  "application_rate_mm_hr": None, "irrigation_coverage": None})
		rows = self._shift_rows("_TE - SHIFT 6")
		self.assertEqual({(r.farm, r.section, r.is_active, r.application_rate_mm_hr, r.irrigation_coverage) for r in rows},
		                 {(FARM, self.section, 1, 2.98, 59)})
		# a value set on the new row wins for the whole shift
		three = make_warehouse("_Test Entry Block 3", parent=self.section, farm=FARM)
		E.save("shifts", {"shift": "_TE - SHIFT 6", "block": three, "application_rate_mm_hr": 3.1})
		self.assertEqual({r.application_rate_mm_hr for r in self._shift_rows("_TE - SHIFT 6")}, {3.1})

	def test_a_stale_save_is_refused(self):
		w = _weather(FARM, "2026-06-01")
		loaded = str(w.modified)
		saved = E.save("weather", {"name": w.name, "rainfall_mm": 3, "modified": loaded})
		self.assertNotEqual(str(saved["modified"]), loaded)
		# someone else saved since this copy was loaded
		with self.assertRaises(frappe.TimestampMismatchError):
			E.save("weather", {"name": w.name, "rainfall_mm": 9, "modified": loaded})
		self.assertEqual(frappe.db.get_value("Weather Reading", w.name, "rainfall_mm"), 3)
		E.save("weather", {"name": w.name, "rainfall_mm": 4, "modified": str(saved["modified"])})

	def test_run_sheet_rows_are_edited_never_added_or_dropped(self):
		self.assertTrue(E.TYPES["run_sheets"]["edit_rows_only"])
		self.assertTrue(next(t for t in E.types() if t["tab"] == "run_sheets")["edit_rows_only"])
		sheet = frappe.get_doc({"doctype": "Irrigation Run Sheet", "farm": FARM, "date": "2026-06-02", "status": "Issued",
		                        "runs": [{"shift": "_TE - SHIFT 1", "status": "Planned", "planned_hours": 2},
		                                 {"shift": "_TE - SHIFT 2", "status": "Planned", "planned_hours": 3}]}
		                       ).insert(ignore_permissions=True)
		one, two = sheet.runs
		# a stale copy that knows only SHIFT 1: SHIFT 2 is kept, not deleted
		E.save("run_sheets", {"name": sheet.name, "modified": str(sheet.modified),
		                      "runs": [{"name": two.name}, {"name": one.name, "status": "Done", "actual_hours": 2}]})
		self.assertEqual([r.name for r in frappe.get_doc("Irrigation Run Sheet", sheet.name).runs], [one.name, two.name])
		E.save("run_sheets", {"name": sheet.name, "runs": [{"name": one.name, "status": "Done", "actual_hours": 2}]})
		got = {r.name: r for r in frappe.get_doc("Irrigation Run Sheet", sheet.name).runs}
		self.assertEqual(set(got), {one.name, two.name})
		self.assertEqual((got[one.name].status, got[one.name].actual_hours), ("Done", 2))
		self.assertEqual(got[two.name].status, "Planned")
		with self.assertRaises(frappe.ValidationError):
			E.save("run_sheets", {"name": sheet.name, "runs": [{"shift": "_TE - SHIFT 9", "status": "Planned"}]})
		self.assertEqual(frappe.db.count("Irrigation Run", {"parent": sheet.name}), 2)

	def test_expected_rain_rows_live_on_settings(self):
		saved = E.save("expected_rain", {"farm": FARM, "jan": 40, "feb": 30})
		rows = E.list_rows("expected_rain", farm=FARM)["rows"]
		self.assertEqual([(r["name"], r["jan"]) for r in rows], [(saved["name"], 40)])

	def test_valve_events_are_append_only(self):
		self.assertTrue(E.TYPES["valves"]["append_only"])
		self.assertNotIn("source", E.TYPES["valves"]["form"])
		valve = frappe.get_doc({"doctype": "Tank And Valve", "asset_type": "Valve", "asset_label": "_TE Valve 1",
		                        "farm": FARM, "block": self.block}).insert(ignore_permissions=True).name
		saved = E.save("valves", {"valve": valve, "block": self.block, "at": "2026-05-04 08:00:00",
		                          "from_state": "Closed", "to_state": "Open", "source": "Hardware", "user": "x@y.z"})
		self.assertEqual(saved["source"], "Operator")
		self.assertEqual(saved["user"], "Administrator")
		with self.assertRaises(frappe.ValidationError):
			E.save("valves", {"name": saved["name"], "to_state": "Closed"})
		self.assertEqual(frappe.db.get_value("Valve Event", saved["name"], "to_state"), "Open")
		with self.assertRaises(frappe.ValidationError):
			E.save("valves", {"name": ["x"], "to_state": "Closed"})

	def test_manual_irrometer_rows_are_marked_manual(self):
		saved = E.save("weather", {"farm": FARM, "date": "2026-05-05", "rainfall_mm": 0, "pan_cups": 10,
		                           "minimum_temperature": 11, "maximum_temperature": 27,
		                           "irrometer_reading": [{"irrigation_block": self.block, "irrometer_1ft_reading": 20,
		                                                  "source": "Sensor"}]})
		row = frappe.get_doc("Weather Reading", saved["name"]).irrometer_reading[0]
		self.assertEqual(row.source, "Manual")
		# a manual row cannot be relabelled as a device's
		E.save("weather", {"name": saved["name"], "irrometer_reading": [{"name": row.name, "source": "Sensor"}]})
		self.assertEqual(frappe.db.get_value("Irrometer Reading", row.name, "source"), "Manual")
		with self.assertRaises(frappe.ValidationError):
			E.save("weather", {"name": saved["name"], "irrometer_reading": [{"name": {"x": 1}}]})

	def test_sensor_irrometer_rows_cannot_be_edited(self):
		w = _weather(FARM, "2026-05-06", irrometer_reading=[
			{"irrigation_block": self.block, "irrometer_1ft_reading": 18, "source": "Sensor", "sensor": "LOGGER-1"}])
		row = w.irrometer_reading[0]
		# sent back unchanged (as the form does) is fine, alongside a new manual row
		E.save("weather", {"name": w.name, "irrometer_reading": [
			{"name": row.name, "irrigation_block": self.block, "irrometer_1ft_reading": 18.0, "source": "Sensor"},
			{"irrigation_block": self.block, "irrometer_2ft_reading": 30}]})
		self.assertEqual(frappe.db.count("Irrometer Reading", {"parent": w.name}), 2)
		for change in ({"irrometer_1ft_reading": 25}, {"source": "Manual"}):
			with self.assertRaises(frappe.ValidationError):
				E.save("weather", {"name": w.name, "irrometer_reading": [{"name": row.name, **change}]})
		# left out of the list: kept, not deleted
		E.save("weather", {"name": w.name, "irrometer_reading": []})
		kept = frappe.get_all("Irrometer Reading", filters={"parent": w.name},
		                      fields=["name", "source", "irrometer_1ft_reading", "sensor"])
		self.assertEqual([(k.name, k.source, k.irrometer_1ft_reading, k.sensor) for k in kept],
		                 [(row.name, "Sensor", 18, "LOGGER-1")])

	def test_page_length_is_clamped(self):
		with patch.object(E.frappe, "get_list", wraps=frappe.get_list) as gl:
			E.list_rows("stages", page_length=100000)
		self.assertEqual(gl.call_args_list[0].kwargs["limit_page_length"], E.MAX_PAGE)
		self.assertEqual(E.MAX_PAGE, 500)
		with patch.object(E, "today", return_value="2026-12-31"):
			days = E._missing_days(OTHER, "2020-01-01", "2026-12-31")  # OTHER has no readings
		self.assertEqual(len(days), 366)
		self.assertEqual(days[-1], "2026-12-31")

	def test_act_refused_without_submit_right(self):
		_intake()
		name = E.save("transfers", {"farm": FARM, "date": "2026-05-07", "start_time": 7, "stop_time": 8})["name"]
		frappe.set_user(self.nobody())
		with self.assertRaises(frappe.PermissionError):
			E.act("transfers", name, "submit")
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("Water Transfer", name, "docstatus"), 0)
		self.assertEqual(E.TYPES["transfers"]["actions"], ["submit", "cancel"])
		with patch.dict(E.TYPES, {"transfers": dict(E.TYPES["transfers"], actions=["submit"])}):
			E.act("transfers", name, "submit")
			with self.assertRaises(frappe.ValidationError):
				E.act("transfers", name, "cancel")

	def test_types_report_cancel_right_apart_from_submit(self):
		tabs = {t["tab"]: t for t in E.types()}
		self.assertTrue(tabs["transfers"]["can_cancel"])  # Administrator
		self.assertFalse(tabs["weather"]["can_cancel"])  # not submittable
		# a role that may submit but not cancel: can_cancel follows the cancel right only
		with patch.object(E.frappe, "has_permission", side_effect=lambda dt, ptype="read", *a, **k: ptype != "cancel"):
			tabs = {t["tab"]: t for t in E.types()}
		self.assertTrue(tabs["transfers"]["can_submit"])
		self.assertFalse(tabs["transfers"]["can_cancel"])

	def test_link_options_names_matching_typed_text(self):
		got = E.link_options("Farm", "Entry Farm")
		self.assertIn(FARM, got)
		self.assertLessEqual(len(E.link_options("Warehouse", "")), 20)
		# `_` is literal, not a one-character wildcard
		self.assertEqual(E.link_options("Farm", "_Test_Entry"), [])
		self.assertIn(FARM, E.link_options("Farm", "_Test Entry"))

	def test_link_options_empty_without_read_or_select(self):
		frappe.set_user(self.nobody())
		self.assertEqual(E.link_options("Farm", ""), [])
		self.assertEqual(E.link_options("Warehouse", "Entry"), [])

	def test_link_options_refuses_doctypes_no_tab_links_to(self):
		for dt in ("User", "Salary Slip", "DocType", ""):
			with self.assertRaises(frappe.ValidationError):
				E.link_options(dt, "")
