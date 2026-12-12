"""The week plan service: Saturday draft per section, edits, approve, preview.

Locks out: a plan computed from a different week than the sheet's Sat–Fri; a short
week planned as if complete; a refresh wiping the manager's edits; a refresh
touching an approved plan; a skipped cycle's hours lost instead of rolling over.
"""

import datetime
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from upande_irrigation.api import weekplan as WP
from upande_irrigation.tests.helpers import NoCommit, make_farm, make_warehouse

FARM = "_Test WP Farm"
WEEK = "2026-12-07"
# Week 49 on the Lokitela sheet: daily ET crop 28 Nov – 4 Dec, Σ 30.4 mm.
ET = (4.275, 3.8, 5.225, 4.75, 3.325, 4.275, 4.75)
SATURDAY = datetime.date(2026, 12, 5)
D = datetime.datetime


def _hours(deficit=19.76):
	return deficit / (2.34 * 0.59)


class TestWeekPlanApi(NoCommit, FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for k, v in (("et_crop_coefficient", 0.65), ("min_weather_days", 7), ("default_open_shifts", 2),
		             ("auto_cycle_threshold_hrs", 5), ("cycles_when_below_threshold", 1),
		             ("cycles_when_above_threshold", 2), ("cycle_rest_hours", 2),
		             ("default_window_start", "06:00:00"), ("default_window_end", "18:00:00")):
			frappe.db.set_single_value("Irrigation Settings", k, v)
		frappe.clear_document_cache("Irrigation Settings", "Irrigation Settings")
		make_farm(FARM)
		cls.section = make_warehouse("_TWP_SECTION", is_group=1, farm=FARM)
		cls.empty_section = make_warehouse("_TWQ_SECTION", is_group=1, farm=FARM)
		cls.blocks = [make_warehouse(f"_TWP Block {i}", parent=cls.section, farm=FARM) for i in (1, 2, 3)]
		frappe.db.delete("Irrigation Shift Block", {"shift": ["like", "\\_TW_ - SHIFT %"]})
		for i, b in enumerate(cls.blocks):
			frappe.get_doc({"doctype": "Irrigation Shift Block", "parent": "Irrigation Scheduler", "parenttype": "Irrigation Scheduler",
			                "parentfield": "shift_blocks", "shift": f"_TWP - SHIFT {i + 1}", "block": b, "farm": FARM,
			                "section": cls.section, "is_active": 1, "application_rate_mm_hr": 2.34,
			                "irrigation_coverage": 59}).db_insert()
		# an inactive shift does not give its section a plan
		frappe.get_doc({"doctype": "Irrigation Shift Block", "parent": "Irrigation Scheduler", "parenttype": "Irrigation Scheduler",
		                "parentfield": "shift_blocks", "shift": "_TWQ - SHIFT 1", "block": cls.blocks[0], "farm": FARM,
		                "section": cls.empty_section, "is_active": 0}).db_insert()
		frappe.db.delete("Weather Reading", {"farm": FARM})
		cls.readings = []
		for i, et in enumerate(ET):
			r = frappe.get_doc({"doctype": "Weather Reading", "farm": FARM, "date": datetime.date(2026, 11, 28) + datetime.timedelta(days=i),
			                    "rainfall_mm": 0, "pan_cups": 8, "minimum_temperature": 12, "maximum_temperature": 29}).insert(ignore_permissions=True)
			frappe.db.set_value("Weather Reading", r.name, "et_crop", et)
			cls.readings.append(r.name)
		frappe.db.delete("Irrigation Season Stage", {"section": cls.section})
		frappe.get_doc({"doctype": "Irrigation Season Stage", "farm": FARM, "section": cls.section,
		                "stage": "Flowering → fruit expansion", "stage_pct": 100, "from_date": "2026-01-01"}).insert(ignore_permissions=True)

	def setUp(self):
		# each test's plans, edits and weather changes are undone after it
		frappe.db.savepoint("twp")
		self._today = patch.object(WP, "_today", return_value=SATURDAY)
		self._today.start()

	def tearDown(self):
		self._today.stop()
		frappe.db.rollback(save_point="twp")
		frappe.clear_document_cache("Irrigation Settings", "Irrigation Settings")

	def plan(self):
		return frappe.get_doc("Irrigation Week Plan", frappe.db.get_value("Irrigation Week Plan", {"section": self.section, "week_start": WEEK}))

	def test_generate_creates_draft_from_sheet_formula(self):
		out = WP.generate(FARM, WEEK)
		self.assertEqual([o["section"] for o in out], [self.section])
		p = self.plan()
		self.assertEqual(p.status, "Draft")
		self.assertEqual(str(p.measured_from), "2026-11-28")
		self.assertEqual(str(p.measured_to), "2026-12-04")
		self.assertAlmostEqual(p.et_crop_mm, 30.4, places=3)
		self.assertAlmostEqual(p.deficit_mm, 19.76, places=3)
		self.assertEqual(p.weather_days, 7)
		self.assertEqual(p.stage_pct, 100)
		self.assertEqual(p.lanes, 2)
		self.assertEqual(p.capacity_hours, 2 * 7 * 12)
		self.assertEqual([r.shift for r in p.rows], ["_TWP - SHIFT 1", "_TWP - SHIFT 2", "_TWP - SHIFT 3"])
		for r in p.rows:
			self.assertAlmostEqual(r.computed_hours, _hours(), places=2)
			self.assertAlmostEqual(r.hours, r.computed_hours, places=4)
			self.assertEqual(r.cycles, 3)
			self.assertFalse(r.edited)
		self.assertAlmostEqual(p.planned_hours, 3 * _hours(), places=2)
		placed = [c for c in p.cycles if c.status == "Planned"]
		self.assertEqual(len(placed), 9)
		for c in placed:
			start = frappe.utils.get_datetime(c.planned_start)
			self.assertGreaterEqual(start, D(2026, 12, 7, 6))
			self.assertLessEqual(frappe.utils.get_datetime(c.planned_end), D(2026, 12, 13, 18))
			self.assertIn(c.lane, (1, 2))
		run = frappe.get_all("Irrigation Scheduler Run", filters={"from_date": WEEK}, fields=["name", "status"],
		                     order_by="creation desc", limit=1)
		self.assertTrue(run)

	def test_generate_reads_the_scheduler_once(self):
		real = frappe.get_single
		with patch("frappe.get_single", side_effect=real) as got:
			WP.generate(FARM, WEEK)
		reads = [c for c in got.call_args_list if c.args and c.args[0] == "Irrigation Scheduler"]
		self.assertEqual(len(reads), 1)

	def test_generate_week_counts_failed_sections(self):
		out, failed = WP.generate_week(FARM, WEEK)
		self.assertEqual(([o["section"] for o in out], failed), ([self.section], 0))
		with patch.object(WP, "_generate_section", side_effect=RuntimeError("section broke")), \
		     patch.object(frappe, "log_error"):
			out, failed = WP.generate_week(FARM, WEEK)
		self.assertEqual((out, failed), ([], 1))

	def test_a_run_with_no_shift_rows_says_so(self):
		empty = make_farm("_Test WP Empty Farm")
		WP.generate(empty, WEEK)
		run = frappe.get_last_doc("Irrigation Scheduler Run")
		self.assertEqual((run.status, run.planners_failed, run.shifts_attempted), ("Success", 0, 0))
		self.assertEqual(run.summary, f"Week plans for {WEEK}: no farm has active shift rows — nothing to plan")

	def test_user_permissions_on_farm_apply(self):
		WP.generate(FARM, WEEK)
		name = self.plan().name
		other = make_farm("_Test WP Other Farm")
		user = "_test_wp_other_farm_mgr@example.com"
		if not frappe.db.exists("User", user):
			frappe.get_doc({"doctype": "User", "email": user, "first_name": "WP", "send_welcome_email": 0,
			                "user_type": "System User", "roles": [{"role": "Agriculture Manager"}]}).insert(ignore_permissions=True)
		frappe.get_doc({"doctype": "User Permission", "user": user, "allow": "Farm", "for_value": other,
		                "apply_to_all_doctypes": 1}).insert(ignore_permissions=True)
		frappe.set_user(user)
		try:
			self.assertEqual(WP.get(FARM, WEEK)["plans"], [])
			with self.assertRaises(frappe.PermissionError):
				WP.save_rows(name, [{"shift": "_TWP - SHIFT 1", "hours": 1, "cycles": 1, "hours_per_cycle": 1}])
			with self.assertRaises(frappe.PermissionError):
				WP.approve(name)
		finally:
			frappe.set_user("Administrator")
		self.assertEqual(self.plan().status, "Draft")

	def test_short_weather_gives_zero_with_note(self):
		frappe.db.delete("Weather Reading", {"name": ["in", self.readings[:2]]})
		WP.generate(FARM, WEEK)
		p = self.plan()
		self.assertEqual(p.weather_days, 5)
		self.assertIn("5 of 7", p.weather_note)
		self.assertEqual(p.deficit_mm, 0)
		for r in p.rows:
			self.assertEqual((r.computed_hours, r.hours, r.cycles), (0, 0, 0))
		self.assertFalse(p.cycles)

	def test_no_season_stage_assumes_full_and_says_so(self):
		frappe.db.delete("Irrigation Season Stage", {"section": self.section})
		WP.generate(FARM, WEEK)
		p = self.plan()
		self.assertEqual(p.stage_pct, 100)
		self.assertIn("no season stage", p.weather_note)

	def test_refresh_keeps_edited_rows(self):
		WP.generate(FARM, WEEK)
		WP.save_rows(self.plan().name, [{"shift": "_TWP - SHIFT 1", "hours": 10, "cycles": 2, "hours_per_cycle": 5}])
		frappe.db.set_value("Weather Reading", self.readings[0], "et_crop", 4.275 + 4)  # Σ 34.4
		WP.generate(FARM, WEEK)
		p = self.plan()
		new = _hours(34.4 * 0.65)
		one, two = p.rows[0], p.rows[1]
		self.assertEqual((one.hours, one.cycles, one.hours_per_cycle, one.edited), (10, 2, 5, 1))
		self.assertAlmostEqual(one.computed_hours, new, places=2)
		self.assertAlmostEqual(two.hours, new, places=2)
		self.assertFalse(two.edited)
		self.assertEqual(len([c for c in p.cycles if c.shift == one.shift]), 2)

	def test_force_resets_edited_rows(self):
		WP.generate(FARM, WEEK)
		WP.save_rows(self.plan().name, [{"shift": "_TWP - SHIFT 1", "hours": 10, "cycles": 2, "hours_per_cycle": 5}])
		WP.generate(FARM, WEEK, force=True)
		one = self.plan().rows[0]
		self.assertAlmostEqual(one.hours, _hours(), places=2)
		self.assertFalse(one.edited)

	def test_approved_plan_is_not_refreshed(self):
		WP.generate(FARM, WEEK)
		WP.approve(self.plan().name)
		before = [(r.shift, r.hours) for r in self.plan().rows]
		frappe.db.set_value("Weather Reading", self.readings[0], "et_crop", 20)
		out = WP.generate(FARM, WEEK)
		self.assertEqual(out[0]["skipped"], "approved")
		p = self.plan()
		self.assertEqual(p.status, "Approved")
		self.assertEqual(p.approved_by, frappe.session.user)
		self.assertEqual([(r.shift, r.hours) for r in p.rows], before)

	def test_save_rows_marks_edited_and_relays(self):
		WP.generate(FARM, WEEK)
		name = self.plan().name
		WP.save_rows(name, [{"shift": "_TWP - SHIFT 2", "hours": 4, "cycles": 1, "hours_per_cycle": 4},
		                    {"shift": "_TWP - SHIFT 3", "hours": _hours(), "cycles": 3, "hours_per_cycle": round(_hours() / 3, 4)}])
		p = self.plan()
		self.assertEqual([r.edited for r in p.rows], [0, 1, 0])
		mine = [c for c in p.cycles if c.shift == "_TWP - SHIFT 2"]
		self.assertEqual([(c.cycle_no, c.planned_hours) for c in mine], [(1, 4)])
		self.assertAlmostEqual(p.planned_hours, 2 * _hours() + 4, places=2)
		with self.assertRaises(frappe.ValidationError):
			WP.save_rows(name, [{"shift": "_TWP - SHIFT 9", "hours": 1, "cycles": 1, "hours_per_cycle": 1}])

	def test_stage_override_recomputes_rows(self):
		WP.generate(FARM, WEEK)
		name = self.plan().name
		WP.save_rows(name, [{"shift": "_TWP - SHIFT 1", "hours": 10, "cycles": 2, "hours_per_cycle": 5}], stage_pct=50)
		p = self.plan()
		self.assertEqual((p.stage_pct, p.stage_overridden), (50, 1))
		half = _hours(30.4 * 0.65 * 0.5)
		one = p.rows[0]
		self.assertEqual((one.hours, one.cycles, one.hours_per_cycle, one.edited), (10, 2, 5, 1))
		for r in p.rows[1:]:
			self.assertAlmostEqual(r.computed_hours, half, places=2)
			self.assertAlmostEqual(r.hours, half, places=2)
			self.assertEqual(r.cycles, 2)
			self.assertAlmostEqual(r.hours_per_cycle, half / 2, places=3)
			self.assertFalse(r.edited)
			self.assertEqual(len([c for c in p.cycles if c.shift == r.shift]), 2)
		self.assertAlmostEqual(p.deficit_mm, 30.4 * 0.65 * 0.5, places=3)
		self.assertAlmostEqual(p.planned_hours, 10 + 2 * half, places=2)

	def test_refresh_keeps_stage_override(self):
		WP.generate(FARM, WEEK)
		WP.save_rows(self.plan().name, [], stage_pct=50)
		WP.generate(FARM, WEEK)
		p = self.plan()
		self.assertEqual((p.stage_pct, p.stage_overridden), (50, 1))
		for r in p.rows:
			self.assertAlmostEqual(r.computed_hours, _hours(30.4 * 0.65 * 0.5), places=2)
		self.assertNotIn("no season stage", p.weather_note or "")

	def test_irrigation_user_cannot_write_plans(self):
		perms = {p.role: p for p in frappe.get_meta("Irrigation Week Plan").permissions}
		self.assertEqual((perms["Irrigation User"].read, perms["Irrigation User"].write), (1, 0))
		for role in ("System Manager", "Agriculture Manager"):
			self.assertEqual(perms[role].write, 1)

	def test_a_week_already_over_says_so_not_windows_full(self):
		# Drafting a past week: nothing can be laid, but the windows are not "full".
		with patch.object(WP, "_today", return_value=datetime.date(2026, 12, 20)):
			WP.generate(FARM, WEEK)
		unplaced = [c for c in self.plan().cycles if c.status == "Not placed"]
		self.assertTrue(unplaced)
		self.assertEqual({c.reason for c in unplaced}, {"this week has already passed"})

	def test_mid_week_edit_keeps_past_preview(self):
		WP.generate(FARM, WEEK)
		WP.approve(self.plan().name)
		past = {(c.shift, c.cycle_no, str(c.planned_start)) for c in self.plan().cycles
		        if frappe.utils.get_datetime(c.planned_start).date() < datetime.date(2026, 12, 9)}
		self.assertTrue(past)
		with patch.object(WP, "_today", return_value=datetime.date(2026, 12, 9)):
			WP.save_rows(self.plan().name, [{"shift": "_TWP - SHIFT 1", "hours": 20, "cycles": 4, "hours_per_cycle": 5}])
		p = self.plan()
		self.assertEqual(p.status, "Approved")
		self.assertTrue(past <= {(c.shift, c.cycle_no, str(c.planned_start)) for c in p.cycles})
		for c in p.cycles:
			if (c.shift, c.cycle_no, str(c.planned_start)) not in past and c.planned_start:
				self.assertGreaterEqual(frappe.utils.get_datetime(c.planned_start), D(2026, 12, 9))
		self.assertEqual(sorted(c.cycle_no for c in p.cycles if c.shift == "_TWP - SHIFT 1"), [1, 2, 3, 4])

	def test_today_requests_rolls_over_skipped_hours(self):
		WP.generate(FARM, WEEK)
		p = self.plan()
		WP.save_rows(p.name, [{"shift": "_TWP - SHIFT 1", "hours": 8, "cycles": 2, "hours_per_cycle": 4}])
		WP.approve(p.name)
		p = self.plan()
		p.set("cycles", [c for c in p.cycles if c.shift != "_TWP - SHIFT 1"])
		for no, day in ((1, 7), (2, 10)):  # Monday and Thursday
			p.append("cycles", {"shift": "_TWP - SHIFT 1", "cycle_no": no, "lane": 1, "planned_hours": 4, "status": "Planned",
			                    "planned_start": D(2026, 12, day, 6), "planned_end": D(2026, 12, day, 10)})
		p.save(ignore_permissions=True)
		self.assertEqual(WP.plan_for(self.section, datetime.date(2026, 12, 8)).name, p.name)
		self.assertIsNone(WP.plan_for(self.section, datetime.date(2026, 12, 14)))
		got = {r["shift"]: r for r in WP.today_requests(p, datetime.date(2026, 12, 8), {})}
		one = got["_TWP - SHIFT 1"]
		self.assertEqual((one["cycles"], one["hours_per_cycle"]), (1, 4))
		self.assertAlmostEqual(sum(one["cycle_hours"]), 4)
		# 5 h left in 4 h cycles: two cycles, 4 + 1
		got = {r["shift"]: r for r in WP.today_requests(p, datetime.date(2026, 12, 8), {"_TWP - SHIFT 1": -1})}
		self.assertEqual(got["_TWP - SHIFT 1"]["cycle_hours"], [4, 1])
		# already done: nothing requested
		got = {r["shift"] for r in WP.today_requests(p, datetime.date(2026, 12, 8), {"_TWP - SHIFT 1": 4})}
		self.assertNotIn("_TWP - SHIFT 1", got)

	def test_section_without_shifts_gets_no_plan(self):
		WP.generate(FARM, WEEK)
		self.assertFalse(frappe.db.exists("Irrigation Week Plan", {"section": self.empty_section}))

	def test_lanes_for_falls_back_to_settings(self):
		self.assertEqual(WP.lanes_for(FARM, self.section), 2)
		frappe.db.set_single_value("Irrigation Settings", "default_open_shifts", 3)
		frappe.clear_document_cache("Irrigation Settings", "Irrigation Settings")
		try:
			self.assertEqual(WP.lanes_for(FARM, self.section), 3)
			prof = frappe.get_doc({"doctype": "Irrigation Pump Profile", "farm": FARM, "irrigation_section": self.section,
			                       "pump_name": "_TWP Pump", "max_open_shifts": 4}).insert(ignore_permissions=True)
			self.assertEqual(WP.lanes_for(FARM, self.section), 4)
			prof.delete(ignore_permissions=True)
		finally:
			frappe.db.set_single_value("Irrigation Settings", "default_open_shifts", 2)
			frappe.clear_document_cache("Irrigation Settings", "Irrigation Settings")

	def test_get_returns_plans_with_capacity(self):
		WP.generate(FARM, WEEK)
		out = WP.get(FARM, WEEK)
		self.assertEqual(out["week_start"], WEEK)
		(p,) = out["plans"]
		self.assertEqual((p["lanes"], p["window_hours"], p["capacity_hours"]), (2, 84, 168))
		self.assertEqual(len(p["rows"]), 3)

	def test_default_week_start_is_next_monday(self):
		self.assertEqual(WP.default_week_start(datetime.date(2026, 12, 5)), datetime.date(2026, 12, 7))
		self.assertEqual(WP.default_week_start(datetime.date(2026, 12, 7)), datetime.date(2026, 12, 7))
		with self.assertRaises(frappe.ValidationError):
			WP.generate(FARM, "2026-12-08")
