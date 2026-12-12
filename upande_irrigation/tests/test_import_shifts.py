"""Tests for the one-off v15 shift importer.

Fixture warehouses are built here: the test site does not carry the live KL blocks.
Bugs locked out: a dry run that leaves rows behind, v15's zero rates reaching the
planner instead of the sheet's, inactive shifts being reactivated, a shift spanning
two sections being imported, and a re-run piling up duplicate Season Stages.
"""

import frappe
from frappe.tests.utils import FrappeTestCase

from upande_irrigation.migration import import_shifts
from upande_irrigation.migration.shift_loader import SCHEDULER
from upande_irrigation.tests.helpers import NoCommit, make_warehouse

STAGE = "Irrigation Season Stage"


def _row(shift, block, active=1):
	return {"shift": shift, "block": block, "farm": "", "is_active": active,
			"application_rate_mm_hr": 0, "irrigation_coverage": 0}


class TestImportShifts(NoCommit, FrappeTestCase):
	def setUp(self):
		self.s70 = make_warehouse("70HA_SECTION", is_group=1)
		self.s56 = make_warehouse("56HA_SECTION", is_group=1)
		self.b70a = make_warehouse("ZZIMP BLK 70A", parent=self.s70)
		self.b70b = make_warehouse("ZZIMP BLK 70B", parent=self.s70)
		self.b56 = make_warehouse("ZZIMP BLK 56A", parent=self.s56)

	def _mapping(self):
		return [
			_row("70HA - SHIFT 1", self.b70a),
			_row("70HA - SHIFT 4", self.b70b, active=0),
			_row("56HA - SHIFT 1", self.b56),
		]

	def _stages(self, section):
		return frappe.db.count(STAGE, {"section": section})

	def test_dry_run_changes_nothing(self):
		before_rows = len(frappe.get_single(SCHEDULER).shift_blocks)
		before_stages = frappe.db.count(STAGE)
		settings = frappe.db.get_value(SCHEDULER, SCHEDULER, ["enabled", "auto_run_enabled", "run_day_of_week"])
		report = import_shifts.run(dry_run=True, rows=self._mapping())
		self.assertEqual(report["rows"], 3)
		self.assertEqual(report["shifts"], 3)
		frappe.clear_document_cache(SCHEDULER, SCHEDULER)
		self.assertEqual(len(frappe.get_single(SCHEDULER).shift_blocks), before_rows)
		self.assertEqual(frappe.db.count(STAGE), before_stages)
		self.assertEqual(
			frappe.db.get_value(SCHEDULER, SCHEDULER, ["enabled", "auto_run_enabled", "run_day_of_week"]),
			settings,
		)

	def test_rates_come_from_sheet_not_v15_zeros(self):
		import_shifts.run(dry_run=False, rows=self._mapping())
		by_shift = {r.shift: r for r in frappe.get_single(SCHEDULER).shift_blocks}
		self.assertEqual(by_shift["70HA - SHIFT 1"].application_rate_mm_hr, 2.34)
		self.assertEqual(by_shift["70HA - SHIFT 1"].irrigation_coverage, 59)
		self.assertEqual(by_shift["56HA - SHIFT 1"].application_rate_mm_hr, 2.34)
		self.assertEqual(by_shift["70HA - SHIFT 1"].section, self.s70)

	def test_inactive_shifts_stay_inactive(self):
		import_shifts.run(dry_run=False, rows=self._mapping())
		by_shift = {r.shift: r for r in frappe.get_single(SCHEDULER).shift_blocks}
		self.assertEqual(by_shift["70HA - SHIFT 4"].is_active, 0)
		self.assertEqual(by_shift["70HA - SHIFT 1"].is_active, 1)

	def test_import_refuses_mixed_sections(self):
		rows = [_row("70HA - SHIFT 1", self.b70a), _row("70HA - SHIFT 1", self.b56)]
		with self.assertRaises(frappe.ValidationError) as ctx:
			import_shifts.run(dry_run=False, rows=rows)
		self.assertIn("70HA - SHIFT 1", str(ctx.exception))
		self.assertIn(self.b56, str(ctx.exception))

	def test_dry_run_reports_mixed_sections_instead_of_throwing(self):
		rows = self._mapping() + [_row("70HA - SHIFT 1", self.b56)]
		report = import_shifts.run(dry_run=True, rows=rows)
		(problem,) = report["mixed_sections"]
		self.assertIn("70HA - SHIFT 1", problem)
		self.assertIn(self.b56, problem)
		self.assertEqual(import_shifts.run(dry_run=True, rows=self._mapping())["mixed_sections"], [])

	def test_stage_created_once(self):
		import_shifts.run(dry_run=False, rows=self._mapping())
		first = self._stages(self.s70)
		self.assertGreaterEqual(first, 1)
		report = import_shifts.run(dry_run=False, rows=self._mapping())
		self.assertEqual(self._stages(self.s70), first)
		self.assertEqual(report["stages_created"], [])

	def test_settings_switched_on(self):
		import_shifts.run(dry_run=False, rows=self._mapping())
		s = frappe.get_single(SCHEDULER)
		self.assertEqual((s.enabled, s.auto_run_enabled, s.run_day_of_week), (1, 1, "Saturday"))

	def test_missing_warehouse_excluded_in_dry_run_but_refused_live(self):
		rows = self._mapping() + [_row("70HA - SHIFT 2", "NO SUCH BLOCK - KL")]
		report = import_shifts.run(dry_run=True, rows=rows)
		self.assertEqual(len(report["excluded"]), 1)
		self.assertEqual(report["excluded"][0]["block"], "NO SUCH BLOCK - KL")
		with self.assertRaises(frappe.ValidationError):
			import_shifts.run(dry_run=False, rows=rows)
