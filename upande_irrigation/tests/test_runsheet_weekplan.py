"""The daily run sheet takes its hours from the section's week plan.

Locks out: a sheet sized by the water balance instead of the plan; a Draft plan
used without saying so; regenerating over a cycle the operator ran; sections
without a Pump Profile sharing one queue; the balance check changing hours.
"""

import datetime
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from upande_irrigation import setup
from upande_irrigation.api import runsheet as RS
from upande_irrigation.api import weekplan as WP
from upande_irrigation.tests.helpers import NoCommit, make_farm, make_warehouse

FARM = "_Test RSW Farm"
EMPTY_FARM = "_Test RSW Empty Farm"
WEEK = "2026-12-07"
MONDAY = datetime.date(2026, 12, 7)
SATURDAY = datetime.date(2026, 12, 5)
ET = (4.275, 3.8, 5.225, 4.75, 3.325, 4.275, 4.75)
D = datetime.datetime


def _shift_row(shift, block, section, active=1):
	frappe.get_doc({"doctype": "Irrigation Shift Block", "parent": "Irrigation Scheduler", "parenttype": "Irrigation Scheduler",
	                "parentfield": "shift_blocks", "shift": shift, "block": block, "farm": FARM, "section": section,
	                "is_active": active, "application_rate_mm_hr": 2.34, "irrigation_coverage": 59}).db_insert()


class TestRunSheetFromWeekPlan(NoCommit, FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		setup.ensure_agronomy_defaults()
		for k, v in (("et_crop_coefficient", 0.65), ("min_weather_days", 7), ("default_open_shifts", 2),
		             ("auto_cycle_threshold_hrs", 5), ("cycles_when_below_threshold", 1),
		             ("cycles_when_above_threshold", 2), ("cycle_rest_hours", 2),
		             ("default_window_start", "06:00:00"), ("default_window_end", "18:00:00"),
		             ("balance_start_date", "2026-11-01")):
			frappe.db.set_single_value("Irrigation Settings", k, v)
		frappe.clear_document_cache("Irrigation Settings", "Irrigation Settings")
		frappe.local._irr_agronomy = None
		make_farm(FARM)
		make_farm(EMPTY_FARM)
		cls.section = make_warehouse("_TRW_SECTION", is_group=1, farm=FARM)
		cls.other = make_warehouse("_TRX_SECTION", is_group=1, farm=FARM)
		cls.blocks = [make_warehouse(f"_TRW Block {i}", parent=cls.section, farm=FARM) for i in (1, 2, 3)]
		cls.other_block = make_warehouse("_TRX Block 1", parent=cls.other, farm=FARM)
		for b in [*cls.blocks, cls.other_block]:
			if not frappe.db.exists("Irrigation Block Profile", {"block": b}):
				frappe.get_doc({"doctype": "Irrigation Block Profile", "block": b, "area_ha": 2, "tree_count": 500}).insert(ignore_permissions=True)
		frappe.db.delete("Irrigation Shift Block", {"shift": ["like", "\\_TR_ - SHIFT %"]})
		for i, b in enumerate(cls.blocks):
			_shift_row(f"_TRW - SHIFT {i + 1}", b, cls.section)
		_shift_row("_TRX - SHIFT 1", cls.other_block, cls.other)
		frappe.db.delete("Weather Reading", {"farm": FARM})
		day = datetime.date(2026, 11, 1)
		while day < MONDAY:  # a dry spell: by Monday the balance says every block is due
			r = frappe.get_doc({"doctype": "Weather Reading", "farm": FARM, "date": day, "rainfall_mm": 0, "pan_cups": 14,
			                    "minimum_temperature": 12, "maximum_temperature": 29}).insert(ignore_permissions=True)
			k = (day - datetime.date(2026, 11, 28)).days
			if 0 <= k < 7:
				frappe.db.set_value("Weather Reading", r.name, "et_crop", ET[k])
			day += datetime.timedelta(days=1)
		for s in (cls.section, cls.other):
			frappe.db.delete("Irrigation Season Stage", {"section": s})
			frappe.get_doc({"doctype": "Irrigation Season Stage", "farm": FARM, "section": s, "stage": "Flowering → fruit expansion",
			                "stage_pct": 100, "from_date": "2026-01-01"}).insert(ignore_permissions=True)

	def setUp(self):
		frappe.db.savepoint("rsw")
		self._today = patch.object(WP, "_today", return_value=SATURDAY)
		self._today.start()
		WP.generate(FARM, WEEK)

	def tearDown(self):
		self._today.stop()
		frappe.db.rollback(save_point="rsw")
		frappe.clear_document_cache("Irrigation Settings", "Irrigation Settings")

	def plan(self, section=None):
		return frappe.get_doc("Irrigation Week Plan", frappe.db.get_value(
			"Irrigation Week Plan", {"section": section or self.section, "week_start": WEEK}))

	def sheet(self, farm=FARM, day=MONDAY):
		return frappe.get_doc("Irrigation Run Sheet", frappe.db.get_value("Irrigation Run Sheet", {"farm": farm, "date": day}))

	def approve_all(self):
		for s in (self.section, self.other):
			WP.approve(self.plan(s).name)

	def test_today_rows_come_from_approved_plan(self):
		self.approve_all()
		plan = self.plan()
		RS.generate(FARM, MONDAY)
		runs = [r for r in self.sheet().runs if r.section == self.section]
		# to the minute: the preview's hours are rounded to 4 places, today's last
		# piece is the exact remainder, so starts drift by under a second (and two
		# equally free lanes may swap)
		minute = lambda v: frappe.utils.get_datetime(v).replace(second=0, microsecond=0)  # noqa: E731
		preview = sorted((c.shift, minute(c.planned_start), round(c.planned_hours, 2))
		                 for c in plan.cycles if c.status == "Planned" and frappe.utils.get_datetime(c.planned_start).date() == MONDAY)
		self.assertTrue(preview)
		got = sorted((r.shift, minute(r.planned_start), round(r.planned_hours, 2)) for r in runs if r.status == "Planned")
		self.assertEqual(got, preview)
		self.assertEqual({r.lane for r in runs}, {1, 2})
		for r in runs:
			self.assertEqual(r.week_plan, plan.name)
			self.assertEqual(r.kind, "Due")
			self.assertEqual(r.pump, f"{self.section} pump")
		self.assertNotIn("not approved", self.sheet().summary)
		self.assertFalse(frappe.db.get_value("Irrigation Week Plan", plan.name, "not_approved_used"))

	def test_unapproved_plan_used_and_flagged_on_monday(self):
		plan = self.plan()
		self.assertEqual(plan.status, "Draft")
		RS.generate(FARM, MONDAY)
		sheet = self.sheet()
		self.assertTrue([r for r in sheet.runs if r.week_plan == plan.name and r.status == "Planned"])
		self.assertEqual(frappe.db.get_value("Irrigation Week Plan", plan.name, "not_approved_used"), 1)
		self.assertIn("plan not approved", sheet.summary)

	def test_regenerate_keeps_acted_rows(self):
		self.approve_all()
		RS.generate(FARM, MONDAY)
		sheet = self.sheet()
		first = next(r for r in sheet.runs if r.section == self.section and r.status == "Planned")
		RS.set_status(first.name, "Done")
		RS.generate(FARM, MONDAY)
		runs = self.sheet().runs
		kept = next(r for r in runs if r.name == first.name)
		self.assertEqual((kept.status, kept.lane), ("Done", first.lane))
		a0, a1 = frappe.utils.get_datetime(kept.planned_start), frappe.utils.get_datetime(kept.planned_end)
		for r in runs:
			if r.name == kept.name or r.section != self.section or r.lane != kept.lane or not r.planned_start:
				continue
			b0, b1 = frappe.utils.get_datetime(r.planned_start), frappe.utils.get_datetime(r.planned_end)
			self.assertTrue(b1 <= a0 or b0 >= a1, (r.shift, b0, b1, a0, a1))
		# the Done shift is not re-planned: its rows are exactly the ones it had
		self.assertEqual({r.name for r in runs if r.shift == first.shift}, {r.name for r in sheet.runs if r.shift == first.shift})

	def test_done_hours_earlier_in_the_week_are_counted(self):
		self.approve_all()
		RS.generate(FARM, MONDAY)
		for r in self.sheet().runs:
			if r.status == "Planned":
				RS.set_status(r.name, "Done")
		tuesday = MONDAY + datetime.timedelta(days=1)
		plan = self.plan()
		expected = {(c.shift, round(c.planned_hours, 2)) for c in plan.cycles
		            if c.status == "Planned" and frappe.utils.get_datetime(c.planned_start).date() == tuesday}
		RS.generate(FARM, tuesday)
		got = {(r.shift, round(r.planned_hours, 2)) for r in self.sheet(day=tuesday).runs
		       if r.section == self.section and r.status == "Planned"}
		self.assertEqual(got, expected)

	def test_farm_without_shifts_says_so(self):
		RS.generate(EMPTY_FARM, MONDAY)
		sheet = self.sheet(EMPTY_FARM)
		self.assertFalse(sheet.runs)
		self.assertIn("no shifts set up", sheet.summary)

	def test_section_without_plan_gets_no_rows(self):
		frappe.delete_doc("Irrigation Week Plan", self.plan(self.other).name, force=True, ignore_permissions=True)
		RS.generate(FARM, MONDAY)
		sheet = self.sheet()
		self.assertFalse([r for r in sheet.runs if r.section == self.other])
		self.assertTrue([r for r in sheet.runs if r.section == self.section])
		self.assertIn(f"no week plan for {self.other}", sheet.summary)

	def test_balance_flag_written_to_plan_row(self):
		plan = self.plan()
		WP.save_rows(plan.name, [{"shift": "_TRW - SHIFT 2", "hours": 0, "cycles": 0, "hours_per_cycle": 0}])
		WP.approve(plan.name)
		before = {r.shift: (r.hours, r.cycles) for r in self.plan().rows}
		RS.generate(FARM, MONDAY)
		rows = {r.shift: r for r in self.plan().rows}
		self.assertEqual(rows["_TRW - SHIFT 2"].balance_flag, "blocks are due by the water balance but the plan gives no hours")
		self.assertFalse(rows["_TRW - SHIFT 1"].balance_flag)
		self.assertEqual({s: (r.hours, r.cycles) for s, r in rows.items()}, before)
		self.assertFalse([r for r in self.sheet().runs if r.shift == "_TRW - SHIFT 2"])

	def test_wet_blocks_flagged_when_plan_waters_them(self):
		st = {b: {"depletion_mm": 1, "raw_mm": 10, "taw_mm": 20, "mean_etc_mm": 0, "trigger_day": 9, "rate_mm_hr": 2,
		          "application_efficiency": 0.9, "label": b} for b in self.blocks}
		with patch.object(RS.BA, "state", return_value=st):
			flags = RS.balance_flags(FARM, MONDAY, [{"shift": "_TRW - SHIFT 1", "hours": 5, "today_hours": 2},
			                                        {"shift": "_TRW - SHIFT 2", "hours": 5, "today_hours": 0}])
		self.assertEqual(flags, {"_TRW - SHIFT 1": "blocks are wet by the water balance (<50 % of RAW)"})

	def test_a_balance_failure_does_not_stop_the_sheet(self):
		self.approve_all()
		with patch.object(RS, "balance_flags", side_effect=RuntimeError("balance broke")):
			RS.generate(FARM, MONDAY)
		self.assertTrue([r for r in self.sheet().runs if r.status == "Planned"])

	def test_sections_without_pump_profile_are_separate_queues(self):
		self.approve_all()
		RS.generate(FARM, MONDAY)
		runs = [r for r in self.sheet().runs if r.status == "Planned"]
		six = D(2026, 12, 7, 6)
		for section in (self.section, self.other):
			mine = [r for r in runs if r.section == section]
			self.assertTrue(mine, section)
			self.assertEqual({r.pump for r in mine}, {f"{section} pump"})
			self.assertIn(six, [frappe.utils.get_datetime(r.planned_start) for r in mine])

	def _windowless_pump(self):
		"""A section pump saved with no Run Window rows: the default window applies,
		as for a section with no Pump Profile, not "never runs"."""
		frappe.db.delete("Irrigation Pump Profile", {"irrigation_section": self.section})
		frappe.get_doc({"doctype": "Irrigation Pump Profile", "farm": FARM, "pump_role": "Section pump",
		                "irrigation_section": self.section, "pump_name": "_TRW Windowless Pump", "is_active": 1,
		                "water_meter_multiplier": 1, "electricity_meter_multiplier": 1}).insert(ignore_permissions=True)

	def test_pump_without_run_windows_plans_the_week_in_the_default_window(self):
		self._windowless_pump()
		WP.generate(FARM, WEEK, force=1)
		plan = self.plan()
		self.assertEqual(plan.capacity_hours, plan.lanes * 7 * 12)
		placed = [c for c in plan.cycles if c.status == "Planned"]
		self.assertTrue(placed)
		self.assertEqual(frappe.utils.get_datetime(placed[0].planned_start), D(2026, 12, 7, 6))

	def test_pump_without_run_windows_runs_today_in_the_default_window(self):
		self._windowless_pump()
		WP.generate(FARM, WEEK, force=1)
		self.approve_all()
		RS.generate(FARM, MONDAY)
		runs = [r for r in self.sheet().runs if r.section == self.section]
		planned = [r for r in runs if r.status == "Planned"]
		self.assertTrue(planned)
		self.assertEqual({r.pump for r in planned}, {"_TRW Windowless Pump"})
		self.assertIn(D(2026, 12, 7, 6), [frappe.utils.get_datetime(r.planned_start) for r in planned])
		self.assertIn("no run window on the pump — default run window", planned[0].reason)

	def test_a_commit_inside_the_balance_rebuild_cannot_break_the_cron(self):
		"""BA.rebuild ends with a COMMIT, which releases every savepoint. A real
		COMMIT here would persist this class's fixtures to the site, so the
		rebuild stand-in does what a COMMIT does to our savepoint: releases it.
		balance_flags then loses its savepoint the same way and raises; the
		rollback must not raise, and the next farm in the same call still gets
		its sheet."""

		def release():
			try:
				frappe.db.sql("RELEASE SAVEPOINT irr_balance_check")
			except Exception:
				pass  # no savepoint open: a COMMIT would release nothing either

		def flags_fail(*_a, **_k):
			release()
			raise RuntimeError("balance broke after a commit")

		self.approve_all()
		with patch.object(RS, "_ensure_balance", side_effect=lambda *_a: release()), \
		     patch.object(RS, "balance_flags", side_effect=flags_fail), \
		     patch.object(RS, "_sheet_farms", return_value=[FARM, EMPTY_FARM]):
			out = RS.generate(date=MONDAY)
		self.assertEqual([o["farm"] for o in out], [FARM, EMPTY_FARM])
		self.assertTrue([r for r in self.sheet().runs if r.status == "Planned"])
		self.assertIn("no shifts set up", self.sheet(EMPTY_FARM).summary)

	def test_a_rebuild_failure_does_not_stop_the_sheet(self):
		self.approve_all()
		with patch.object(RS, "_ensure_balance", side_effect=RuntimeError("rebuild broke")):
			RS.generate(FARM, MONDAY)
		self.assertTrue([r for r in self.sheet().runs if r.status == "Planned"])

	def test_cycles_after_todays_window_say_it_has_passed(self):
		self.approve_all()
		with patch("frappe.utils.now_datetime", return_value=D(2026, 12, 7, 17)):
			RS.generate(FARM, MONDAY)
		runs = [r for r in self.sheet().runs if r.section == self.section]
		self.assertTrue(runs)
		for r in runs:
			self.assertEqual(r.status, "Not placed")
			self.assertIn("today's run window has already passed", r.reason)
			self.assertNotIn("full", r.reason)

	def test_short_weather_note_reaches_the_sheet(self):
		frappe.db.delete("Weather Reading", {"farm": FARM, "date": ["in", ["2026-11-28", "2026-11-29"]]})
		WP.generate(FARM, WEEK)
		note = self.plan().weather_note
		self.assertIn("5 of 7", note)
		RS.generate(FARM, MONDAY)
		sheet = self.sheet()
		self.assertFalse([r for r in sheet.runs if r.section == self.section])
		self.assertIn(f"{self.section}: {note}", sheet.summary)

	def test_approve_mid_week_rebuilds_todays_sheet(self):
		RS.generate(FARM, MONDAY)
		self.assertIn(f"{self.section}: {RS.NOT_APPROVED}", self.sheet().summary)
		with patch.object(WP, "_today", return_value=MONDAY):
			out = WP.save_rows(self.plan().name, [{"shift": "_TRW - SHIFT 1", "hours": 3, "cycles": 1, "hours_per_cycle": 3}])
			self.assertTrue(out["today_updated"])
			out = WP.approve(self.plan().name)
		self.assertTrue(out["today_updated"])
		self.assertTrue(out["today_note"])
		sheet = self.sheet()
		self.assertNotIn(f"{self.section}: {RS.NOT_APPROVED}", sheet.summary)
		one = [r for r in sheet.runs if r.shift == "_TRW - SHIFT 1"]
		self.assertEqual([(r.status, round(r.planned_hours, 4)) for r in one], [("Planned", 3)])
		for r in sheet.runs:
			if r.section == self.section:
				self.assertNotIn(RS.NOT_APPROVED, r.reason or "")

	def test_approve_outside_its_week_leaves_todays_sheet(self):
		with patch.object(RS, "build_sheet") as build:
			out = WP.approve(self.plan().name)  # today is the Saturday before
		build.assert_not_called()
		self.assertFalse(out["today_updated"])

	def test_a_run_sheet_failure_does_not_undo_the_approve(self):
		with patch.object(WP, "_today", return_value=MONDAY), \
		     patch.object(RS, "build_sheet", side_effect=RuntimeError("sheet broke")):
			out = WP.approve(self.plan().name)
		self.assertEqual(self.plan().status, "Approved")
		self.assertFalse(out["today_updated"])
		self.assertIn("could not", out["today_note"])

	# runsheet.week shows what will be dispatched, not the balance forecast

	def _cells(self, out, shift):
		f = next(x for x in out["farms"] if x["farm"] == FARM)
		return {c["date"]: c for c in next(s for s in f["shifts"] if s["shift"] == shift)["cells"]}

	def test_today_from_sheet_then_plan_then_no_plan(self):
		self.approve_all()
		RS.generate(FARM, MONDAY)
		shift = "_TRW - SHIFT 1"
		sheet = {r.shift: 0.0 for r in self.sheet().runs}
		for r in self.sheet().runs:
			if r.status == "Planned":
				sheet[r.shift] = sheet.get(r.shift, 0.0) + float(r.planned_hours)
		out = RS.week(FARM, MONDAY)
		cells = self._cells(out, shift)
		self.assertAlmostEqual(cells[str(MONDAY)]["hours"], round(sheet.get(shift, 0.0), 2), places=2)
		self.assertEqual(cells[str(MONDAY)]["source"], "plan")
		plan = self.plan()
		tue = str(MONDAY + datetime.timedelta(days=1))
		want = sum(float(c.planned_hours) for c in plan.cycles if c.shift == shift and c.status == "Planned"
		           and str(frappe.utils.get_datetime(c.planned_start).date()) == tue)
		self.assertAlmostEqual(cells[tue]["hours"], round(want, 2), places=2)
		total = sum(c["hours"] for c in cells.values())
		self.assertLessEqual(total, float(next(r.hours for r in plan.rows if r.shift == shift)) + 0.01)

	def test_days_in_an_undrafted_week_say_no_plan(self):
		out = RS.week(FARM, MONDAY + datetime.timedelta(days=4))
		cells = self._cells(out, "_TRW - SHIFT 1")
		nxt = str(MONDAY + datetime.timedelta(days=7))
		self.assertEqual((cells[nxt]["source"], cells[nxt]["hours"], cells[nxt]["due"]), ("no plan", 0.0, False))
