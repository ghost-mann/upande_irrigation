"""The week's hours (Sat-Fri measured, stage-scaled) and lane placement."""

import datetime
from datetime import date

from frappe.tests.utils import FrappeTestCase

from upande_irrigation.engine import demand as D
from upande_irrigation.engine import weekly as W

SETTINGS = {"et_crop_coefficient": 0.65, "auto_cycle_threshold_hrs": 5,
            "cycles_when_below_threshold": 1, "cycles_when_above_threshold": 2,
            "min_weather_days": 7}
DAY = date(2026, 12, 7)


def at(h, d=0):
	return datetime.datetime.combine(DAY + datetime.timedelta(days=d), datetime.time(h))


def win(d=0, a=6, b=18):
	return (at(a, d), at(b, d))


def sh(name, cycles, hrs):
	return {"shift": name, "cycles": cycles, "hours_per_cycle": hrs}


class TestMeasuredWeek(FrappeTestCase):
	def test_measured_week_is_sat_to_fri(self):
		self.assertEqual(W.measured_week(date(2026, 12, 7)), (date(2026, 11, 28), date(2026, 12, 4)))

	def test_week_49_et_crop_matches_sheet(self):
		agg = D.aggregate([{"et_crop": v, "rainfall_mm": 0} for v in (4.275, 3.8, 5.225, 4.75, 3.325, 4.275, 4.75)])
		self.assertAlmostEqual(agg["et_crop_mm"], 30.4, places=3)

	def test_stage_for_picks_latest_started(self):
		rows = [{"from_date": date(2026, 1, 1), "n": "a"}, {"from_date": date(2026, 11, 1), "n": "b"},
		        {"from_date": date(2027, 1, 1), "n": "c"}]
		self.assertEqual(W.stage_for(rows, date(2026, 12, 7))["n"], "b")
		self.assertIsNone(W.stage_for(rows, date(2025, 1, 1)))
		self.assertIsNone(W.stage_for([], date(2026, 12, 7)))


class TestShiftPlan(FrappeTestCase):
	AGG = {"days": 7, "et_crop_mm": 25.7, "rainfall_mm": 4.6}

	def test_week_50_hours_match_sheet_70_65_54_tab(self):
		# '70,65& 54 HA- 2026 SEASON' row 62 (7 Dec): G 12.105 mm, N 3.0521 h
		p = W.shift_plan(self.AGG, 2.34, 59, 100, SETTINGS)
		self.assertAlmostEqual(p["deficit_mm"], 12.105, places=3)
		self.assertAlmostEqual(p["computed_hours"], 3.0521, places=3)
		self.assertEqual(p["cycles"], 1)

	def test_week_50_hours_match_sheet_23ha_tab(self):
		# '23HA-2026 SEASON' row 62 (7 Dec): rain 5, G 11.705 mm, N 3.9279 h, no coverage
		p = W.shift_plan({**self.AGG, "rainfall_mm": 5.0}, 2.98, 100, 100, SETTINGS)
		self.assertAlmostEqual(p["computed_hours"], 3.9279, places=3)

	def test_stage_pct_scales_demand(self):
		p = W.shift_plan(self.AGG, 2.34, 59, 50, SETTINGS)
		self.assertAlmostEqual(p["deficit_mm"], 3.7525, places=4)

	def test_settings_not_mutated(self):
		W.shift_plan(self.AGG, 2.34, 59, 50, SETTINGS)
		self.assertNotIn("stage_pct", SETTINGS)


class TestPlace(FrappeTestCase):
	def test_two_lanes_run_two_shifts_together(self):
		rows = W.place([sh("A", 1, 4), sh("B", 1, 4)], [win()], 2, 2)
		self.assertEqual([(r["shift"], r["lane"], r["planned_start"]) for r in rows],
		                 [("A", 1, at(6)), ("B", 2, at(6))])
		self.assertTrue(all(r["status"] == "Planned" and r["planned_hours"] == 4 for r in rows))

	def test_rest_between_a_shifts_cycles(self):
		rows = W.place([sh("A", 2, 3)], [win()], 1, 2)
		self.assertEqual([r["planned_start"] for r in rows], [at(6), at(11)])
		self.assertEqual([r["cycle_no"] for r in rows], [1, 2])

	def test_cycle_never_straddles_window_end(self):
		rows = W.place([sh("A", 1, 5)], [win(0), win(1)], 1, 2, busy=[(at(6), at(14), 1)])
		self.assertEqual(rows[0]["planned_start"], at(6, 1))
		self.assertEqual(rows[0]["planned_end"], at(11, 1))

	def test_overflow_is_not_placed(self):
		rows = W.place([sh("A", 1, 10), sh("B", 1, 10), sh("C", 1, 10)], [win(a=6, b=18)], 1, 2)
		self.assertEqual([r["status"] for r in rows], ["Planned", "Not placed", "Not placed"])
		self.assertEqual(rows[1]["reason"], "run windows full this week")
		self.assertIsNone(rows[1]["lane"])

	def test_busy_lane_time_is_respected(self):
		rows = W.place([sh("A", 1, 4)], [win()], 2, 2, busy=[(at(6), at(10), 1)])
		self.assertEqual((rows[0]["lane"], rows[0]["planned_start"]), (2, at(6)))
		rows = W.place([sh("A", 1, 4)], [win()], 1, 2, busy=[(at(6), at(10), 1)])
		self.assertEqual(rows[0]["planned_start"], at(10))

	def test_not_before_skips_past_time(self):
		rows = W.place([sh("A", 1, 4)], [win()], 1, 2, not_before=at(9, 0))
		self.assertEqual(rows[0]["planned_start"], at(9))
		rows = W.place([sh("A", 1, 4)], [win()], 1, 2, not_before=at(15))
		self.assertEqual(rows[0]["status"], "Not placed")

	def test_cycle_hours_list_is_honoured(self):
		rows = W.place([{"shift": "A", "cycles": 9, "hours_per_cycle": 9, "cycle_hours": [3, 1.5]}], [win()], 1, 2)
		self.assertEqual([(r["cycle_no"], r["planned_hours"], r["planned_start"], r["planned_end"]) for r in rows],
		                 [(1, 3, at(6), at(9)), (2, 1.5, at(11), at(12, 0) + datetime.timedelta(minutes=30))])
