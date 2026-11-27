"""engine.usage: the bucketing behind the Water & Energy charts.

Locks out: a 10-day reading drawn as one spike after nine fake gaps; a meter's
first reading spread back to the epoch; empty periods drawn as zero.
"""

import datetime as dt
import unittest

from upande_irrigation.engine import usage as U

D = dt.date


class TestUsage(unittest.TestCase):
	def test_granularity(self):
		self.assertEqual(U.granularity(30), "day")
		self.assertEqual(U.granularity(62), "day")
		self.assertEqual(U.granularity(90), "week")
		self.assertEqual(U.granularity(400), "month")

	def test_week_slots_start_on_monday(self):
		s = U.slots(D(2026, 11, 25), D(2026, 12, 3), "week")
		self.assertEqual([k for k, _, _ in s], ["2026-11-23", "2026-11-30"])
		self.assertEqual([n for _, _, n in s], [5, 4])

	def test_a_reading_spreads_over_the_days_since_the_previous(self):
		got = U.spread([{"date": D(2026, 11, 1), "units": 5}, {"date": D(2026, 11, 4), "units": 30}], D(2026, 11, 1), D(2026, 11, 5))
		self.assertEqual(got["2026-11-01"], (5, 1))
		for d in ("2026-11-02", "2026-11-03", "2026-11-04"):
			self.assertEqual(got[d], (10, 3))
		self.assertNotIn("2026-11-05", got)

	def test_first_reading_books_to_its_own_day(self):
		got = U.spread([{"date": D(2026, 11, 3), "units": 7}], D(2026, 11, 1), D(2026, 11, 5))
		self.assertEqual(got, {"2026-11-03": (7, 1)})

	def test_a_reading_before_the_range_only_sets_the_span(self):
		got = U.spread([{"date": D(2026, 10, 30), "units": 99}, {"date": D(2026, 11, 2), "units": 9}], D(2026, 11, 1), D(2026, 11, 5))
		self.assertEqual(got, {"2026-11-01": (3, 3), "2026-11-02": (3, 3)})

	def test_gaps_are_none_and_spread_is_marked(self):
		s = U.slots(D(2026, 11, 1), D(2026, 11, 5), "day")
		vals, flags = U.bucket({"2026-11-02": (3, 3), "2026-11-04": (4, 1)}, s, "day")
		self.assertEqual(vals, [None, 3, None, 4, None])
		self.assertEqual(flags, [False, True, False, False, False])

	def test_month_buckets_add_up(self):
		s = U.slots(D(2026, 10, 30), D(2026, 11, 2), "month")
		vals, _ = U.bucket({"2026-10-30": (1, 1), "2026-10-31": (2, 1), "2026-11-02": (5, 1)}, s, "month")
		self.assertEqual(vals, [3, 5])

	def test_efficiency_is_none_without_kwh(self):
		self.assertEqual(U.ratio([10, 10, None], [5, 0, 2]), [2.0, None, None])

	def test_add_keeps_gaps(self):
		self.assertEqual(U.add([1, None, None], [2, 3, None]), [3, 3, None])

	def test_targets_scale_to_slot_length(self):
		s = U.slots(D(2026, 11, 1), D(2026, 11, 2), "day")
		self.assertEqual(U.targets(700, s), [100, 100])
		self.assertIsNone(U.targets(0, s))
