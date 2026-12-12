"""Schema for the weekly planner: sections as Warehouse links, season stages, week plans."""

import frappe
from frappe.tests.utils import FrappeTestCase

from upande_irrigation import shifts
from upande_irrigation.patches.v1_0 import weekly_planner_schema
from upande_irrigation.tests.helpers import NoCommit, make_farm, make_warehouse

FARM = "_Test WP Farm"


def _add_row(shift, section=None, active=1, block=None):
	frappe.get_doc({"doctype": "Irrigation Shift Block", "parent": "Irrigation Scheduler", "parenttype": "Irrigation Scheduler",
	                "parentfield": "shift_blocks", "shift": shift, "block": block or "x", "section": section,
	                "farm": FARM, "is_active": active}).db_insert()


class TestWeekPlanSchema(NoCommit, FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_farm(FARM)
		cls.section = make_warehouse("_TWP_SECTION", is_group=1, farm=FARM)

	def setUp(self):
		frappe.db.delete("Irrigation Shift Block", {"shift": ["like", "\\_TWP - SHIFT %"]})

	def test_section_fields_are_warehouse_links(self):
		for dt in ("Irrigation Shift Block", "Irrigation Run", "Irrigation Scheduler Run Shift", "Irrigation Week Plan"):
			f = frappe.get_meta(dt).get_field("section")
			self.assertEqual((f.fieldtype, f.options), ("Link", "Warehouse"), dt)

	def test_season_stage_defaults_pct(self):
		d = frappe.get_doc({"doctype": "Irrigation Season Stage", "section": self.section, "stage": "Maintenance",
		                    "from_date": "2026-12-01"}).insert(ignore_permissions=True)
		self.assertEqual(d.stage_pct, 75)
		self.assertEqual(d.farm, FARM)

	def test_week_plan_name_is_unique_per_section_week(self):
		def mk():
			return frappe.get_doc({"doctype": "Irrigation Week Plan", "farm": FARM, "section": self.section,
			                       "week_start": "2026-12-14"}).insert(ignore_permissions=True)
		mk()
		with self.assertRaises(frappe.DuplicateEntryError):
			mk()

	def test_section_backfill_from_prefix(self):
		_add_row("_TWP - SHIFT 1", section=None)
		weekly_planner_schema.execute()
		got = frappe.db.get_value("Irrigation Shift Block", {"shift": "_TWP - SHIFT 1"}, "section")
		self.assertEqual(got, self.section)

	def test_shifts_of_section_orders_by_number(self):
		_add_row("_TWP - SHIFT 10", section=self.section)
		_add_row("_TWP - SHIFT 2", section=None)
		got = shifts.shifts_of_section(self.section)
		self.assertEqual(got, ["_TWP - SHIFT 2", "_TWP - SHIFT 10"])
		self.assertEqual(shifts.section_of("_TWP - SHIFT 2"), self.section)
