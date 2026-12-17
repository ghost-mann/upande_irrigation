"""Weekly scheduling: Saturday draft at the run hour, hourly refresh while the
weather is short, quiet from Monday's run hour."""

import datetime
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from upande_irrigation.api import weekplan as WP
from upande_irrigation.scheduled import daily
from upande_irrigation.tests.helpers import NoCommit

D = datetime.datetime
WEEK = "2026-12-07"
SECTION = "_TWS_SECTION"


class TestWeeklySchedule(NoCommit, FrappeTestCase):
	def setUp(self):
		frappe.db.savepoint("tws")
		frappe.cache.delete_value(daily.WEEKLY_GUARD_KEY)
		for k, v in (("enabled", 1), ("auto_run_enabled", 1), ("run_hour", 5), ("run_day_of_week", "Saturday")):
			frappe.db.set_single_value("Irrigation Scheduler", k, v)
		frappe.clear_document_cache("Irrigation Scheduler", "Irrigation Scheduler")
		frappe.db.set_single_value("Irrigation Settings", "min_weather_days", 7)
		frappe.clear_document_cache("Irrigation Settings", "Irrigation Settings")
		self.calls = []
		self.failed = 0
		self._gen = patch.object(WP, "generate_week", side_effect=lambda *a, **k: self.calls.append((a, k)) or ([], self.failed))
		self._gen.start()

	def tearDown(self):
		self._gen.stop()
		frappe.cache.delete_value(daily.WEEKLY_GUARD_KEY)
		frappe.db.rollback(save_point="tws")
		frappe.clear_document_cache("Irrigation Scheduler", "Irrigation Scheduler")

	def draft(self, weather_days, edited=0, status="Draft", section=SECTION):
		doc = frappe.new_doc("Irrigation Week Plan")
		doc.update({"farm": "_Test WS Farm", "section": section, "week_start": WEEK, "status": status,
		            "weather_days": weather_days})
		doc.flags.ignore_mandatory = doc.flags.ignore_links = doc.flags.ignore_validate = True
		doc.insert(ignore_permissions=True)
		if edited:
			doc.append("rows", {"shift": "x", "edited": 1})
			doc.flags.ignore_mandatory = doc.flags.ignore_links = doc.flags.ignore_validate = True
			doc.save(ignore_permissions=True)
		return doc.name

	def test_saturday_after_run_hour_generates(self):
		self.assertEqual(daily.maybe_weekly(D(2026, 12, 5, 6)), "generated")
		self.assertEqual(self.calls[0][1]["week_start"], WEEK)

	def test_before_run_hour_is_idle(self):
		self.assertEqual(daily.maybe_weekly(D(2026, 12, 5, 4)), "idle")
		self.assertEqual(self.calls, [])

	def test_sunday_refreshes_short_weather_draft(self):
		daily.maybe_weekly(D(2026, 12, 5, 6))
		self.draft(6)
		self.calls.clear()
		self.assertEqual(daily.maybe_weekly(D(2026, 12, 6, 9)), "refreshed")
		self.assertEqual(len(self.calls), 1)

	def test_refresh_skips_complete_edited_and_approved(self):
		daily.maybe_weekly(D(2026, 12, 5, 6))
		self.draft(7, section="_TWS_A")
		self.draft(5, edited=1, section="_TWS_B")
		self.draft(5, status="Approved", section="_TWS_C")
		self.calls.clear()
		self.assertEqual(daily.maybe_weekly(D(2026, 12, 6, 9)), "idle")

	def test_monday_after_sheet_is_idle(self):
		daily.maybe_weekly(D(2026, 12, 5, 6))
		self.draft(3)
		self.calls.clear()
		self.assertEqual(daily.maybe_weekly(D(2026, 12, 7, 5)), "idle")
		self.assertEqual(self.calls, [])

	def test_disabled_scheduler_is_idle(self):
		frappe.db.set_single_value("Irrigation Scheduler", "enabled", 0)
		frappe.clear_document_cache("Irrigation Scheduler", "Irrigation Scheduler")
		self.assertEqual(daily.maybe_weekly(D(2026, 12, 5, 6)), "idle")
		self.assertEqual(self.calls, [])

	def test_failure_does_not_set_guard(self):
		self._gen.stop()
		with patch.object(WP, "generate_week", side_effect=RuntimeError("boom")), patch.object(frappe, "log_error") as le:
			self.assertEqual(daily.maybe_weekly(D(2026, 12, 5, 6)), "idle")
		self.assertTrue(le.called)
		self._gen.start()
		self.assertEqual(daily.maybe_weekly(D(2026, 12, 5, 7)), "generated")

	def test_failed_sections_do_not_set_guard(self):
		"""generate catches a section's error and carries on: the run returns, but with
		failures. The guard must stay unset so the next hourly tick retries."""
		self.failed = 1
		self.assertEqual(daily.maybe_weekly(D(2026, 12, 5, 6)), "retry")
		self.assertIsNone(frappe.cache.get_value(daily.WEEKLY_GUARD_KEY))
		self.failed = 0
		self.calls.clear()
		self.assertEqual(daily.maybe_weekly(D(2026, 12, 5, 7)), "generated")
		self.assertEqual(len(self.calls), 1)
		self.assertEqual(frappe.cache.get_value(daily.WEEKLY_GUARD_KEY), WEEK)

	def test_bad_run_hour_does_not_break_morning_sheet(self):
		# run_hour 24 would make the morning run never fire either, so break the
		# weekly window itself and check the morning sheet is still generated.
		now = D(2026, 12, 4, 6)
		with patch.object(daily, "_weekly_window", side_effect=ValueError("bad hour")), \
		     patch.object(frappe.utils, "now_datetime", return_value=now), \
		     patch.object(frappe, "log_error") as le, \
		     patch("upande_irrigation.api.runsheet.generate") as morning:
			daily.maybe_run()
		self.assertTrue(le.called)
		self.assertTrue(morning.called)

	def test_run_hour_24_is_idle_not_raise(self):
		frappe.db.set_single_value("Irrigation Scheduler", "run_hour", 24)
		frappe.clear_document_cache("Irrigation Scheduler", "Irrigation Scheduler")
		with patch.object(frappe, "log_error") as le:
			self.assertEqual(daily.maybe_weekly(D(2026, 12, 5, 6)), "idle")
		self.assertTrue(le.called)


class TestMorningSheetGuard(NoCommit, FrappeTestCase):
	"""A cleared cache must not rebuild the day's sheet after the window closed."""

	NOW = D(2026, 12, 17, 20)

	def setUp(self):
		frappe.db.savepoint("tmg")
		frappe.cache.delete_value(daily.GUARD_KEY)
		for k, v in (("enabled", 1), ("auto_run_enabled", 1), ("run_hour", 6), ("run_day_of_week", "Saturday")):
			frappe.db.set_single_value("Irrigation Scheduler", k, v)
		frappe.clear_document_cache("Irrigation Scheduler", "Irrigation Scheduler")
		frappe.db.delete("Irrigation Run Sheet", {"date": self.NOW.date()})

	def tearDown(self):
		frappe.cache.delete_value(daily.GUARD_KEY)
		frappe.db.rollback(save_point="tmg")
		frappe.clear_document_cache("Irrigation Scheduler", "Irrigation Scheduler")

	def tick(self):
		with patch.object(daily, "maybe_weekly"), \
		     patch.object(frappe.utils, "now_datetime", return_value=self.NOW), \
		     patch("upande_irrigation.api.runsheet.generate") as morning:
			daily.maybe_run()
		return morning

	def test_existing_sheet_is_not_rebuilt_when_cache_was_cleared(self):
		doc = frappe.new_doc("Irrigation Run Sheet")
		doc.update({"farm": "_Test MG Farm", "date": self.NOW.date(), "status": "Issued"})
		doc.flags.ignore_mandatory = doc.flags.ignore_links = doc.flags.ignore_validate = True
		doc.insert(ignore_permissions=True)
		self.assertFalse(self.tick().called)
		self.assertEqual(frappe.cache.get_value(daily.GUARD_KEY), str(self.NOW.date()))

	def test_no_sheet_yet_is_generated(self):
		self.assertTrue(self.tick().called)

