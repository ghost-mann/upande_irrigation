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

	def test_shift_split_across_sections_belongs_to_one(self):
		other = make_warehouse("_TWR_SECTION", is_group=1, farm=FARM)
		# rows written straight to the table (as an old import could) disagree on section
		_add_row("_TWP - SHIFT 4", section=self.section)
		_add_row("_TWP - SHIFT 4", section=other)
		mine, theirs = shifts.shifts_of_section(self.section), shifts.shifts_of_section(other)
		self.assertEqual(("_TWP - SHIFT 4" in mine) + ("_TWP - SHIFT 4" in theirs), 1)
		self.assertIn("_TWP - SHIFT 4", shifts.shifts_of_section(shifts.section_of("_TWP - SHIFT 4")))

	def test_scheduler_save_refuses_a_shift_whose_rows_disagree(self):
		other = make_warehouse("_TWR_SECTION", is_group=1, farm=FARM)
		blocks = [make_warehouse(f"_TWP Leaf {i}", parent=self.section, farm=FARM) for i in (1, 2)]
		row = {"shift": "_TWP - SHIFT 5", "farm": FARM, "is_active": 1,
		       "application_rate_mm_hr": 2.34, "irrigation_coverage": 59}
		doc = frappe.get_doc("Irrigation Scheduler")
		doc.set("shift_blocks", [])
		doc.append("shift_blocks", {**row, "block": blocks[0], "section": self.section})
		doc.append("shift_blocks", {**row, "block": blocks[1], "section": other})
		with self.assertRaisesRegex(frappe.ValidationError, "section"):
			doc.save(ignore_permissions=True)
		doc.shift_blocks[1].section = self.section
		doc.shift_blocks[1].irrigation_coverage = 70
		with self.assertRaisesRegex(frappe.ValidationError, "irrigation_coverage"):
			doc.run_method("validate")
		doc.shift_blocks[1].irrigation_coverage = 59
		doc.run_method("validate")  # rows that agree pass

	def test_season_stage_unique_per_section_and_date(self):
		def mk(date, section=None):
			return frappe.get_doc({"doctype": "Irrigation Season Stage", "section": section or self.section,
			                       "stage": "Maintenance", "from_date": date}).insert(ignore_permissions=True)
		first = mk("2026-11-02")
		with self.assertRaises(frappe.UniqueValidationError):
			mk("2026-11-02")
		mk("2026-11-09")  # another date is fine
		mk("2026-11-02", section=make_warehouse("_TWR_SECTION", is_group=1, farm=FARM))  # another section too
		first.notes = "re-saved"
		first.save(ignore_permissions=True)  # a stage does not clash with itself
		# the name only fixes (section, date) at insert: an edit must not make a twin
		moved = frappe.get_doc("Irrigation Season Stage", mk("2026-11-16").name)
		moved.from_date = "2026-11-02"
		with self.assertRaises(frappe.UniqueValidationError):
			moved.save(ignore_permissions=True)


class TestManagersReachSetup(FrappeTestCase):
	"""Managers set shifts, pumps (shifts open at once) and reservoir pumping from Data
	entry; operators read them and add reservoir pumping records."""

	def rights(self, doctype, role):
		got = set()
		for p in frappe.get_meta(doctype).permissions:
			if p.role == role and not p.permlevel:
				got |= {k for k in ("read", "write", "create", "submit", "cancel") if p.get(k)}
		return got

	def test_role_rights(self):
		expect = {
			("Irrigation Scheduler", "Agriculture Manager"): {"read", "write"},
			("Irrigation Scheduler", "Irrigation User"): {"read"},
			("Irrigation Pump Profile", "Agriculture Manager"): {"read", "write", "create"},
			("Irrigation Pump Profile", "Irrigation User"): {"read"},
			("Reservoir Pumping Record", "Agriculture Manager"): {"read", "write", "create", "submit", "cancel"},
			("Reservoir Pumping Record", "Irrigation User"): {"read", "write", "create"},
		}
		for (doctype, role), rights in expect.items():
			self.assertEqual(self.rights(doctype, role), rights, f"{doctype} / {role}")
