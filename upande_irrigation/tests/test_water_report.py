"""The weekly water-requirements email.

Locks out: hours that differ from the scheduling sheet; a block in two shifts
counted twice in the water figure; the report going out while switched off; the
stop-gap Server Script still running after the app takes over.
"""

import datetime
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from upande_irrigation import setup
from upande_irrigation.api import water_report as WR
from upande_irrigation.patches.v1_0 import water_report_from_server_script as P
from upande_irrigation.tests.helpers import NoCommit, make_farm, make_warehouse

FARM = "_Test WR Farm"
MONDAY = datetime.date(2026, 12, 14)
# wk 50 (Sat 5 – Fri 11 Dec) as on live: ET crop 25.745, rain 4.57
ET = (3.325, 2.375, 4.845, 3.325, 2.375, 4.75, 4.75)
RAIN = (0, 0, 4.57, 0, 0, 0, 0)


def _row(shift, block, section, rate, cov):
	frappe.get_doc(
		{
			"doctype": "Irrigation Shift Block",
			"parent": "Irrigation Scheduler",
			"parenttype": "Irrigation Scheduler",
			"parentfield": "shift_blocks",
			"shift": shift,
			"block": block,
			"farm": FARM,
			"section": section,
			"is_active": 1,
			"application_rate_mm_hr": rate,
			"irrigation_coverage": cov,
		}
	).db_insert()


class TestWaterReport(NoCommit, FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		setup.ensure_agronomy_defaults()
		for k, v in (
			("et_crop_coefficient", 0.65),
			("min_weather_days", 7),
			("auto_cycle_threshold_hrs", 5),
			("cycles_when_below_threshold", 1),
			("cycles_when_above_threshold", 2),
		):
			frappe.db.set_single_value("Irrigation Settings", k, v)
		frappe.clear_document_cache("Irrigation Settings", "Irrigation Settings")
		make_farm(FARM)
		cls.big = make_warehouse("_TWR70HA_SECTION", is_group=1, farm=FARM)
		cls.small = make_warehouse("_TWR23HA_SECTION", is_group=1, farm=FARM)
		cls.b = [make_warehouse(f"_TWR Block {i}", parent=cls.big, farm=FARM) for i in (1, 2)]
		cls.s = make_warehouse("_TWR Block 9", parent=cls.small, farm=FARM)
		for blk, ha in ((cls.b[0], 3.0), (cls.b[1], 4.0), (cls.s, 5.0)):
			if not frappe.db.exists("Irrigation Block Profile", {"block": blk}):
				frappe.get_doc(
					{"doctype": "Irrigation Block Profile", "block": blk, "area_ha": ha, "tree_count": 500}
				).insert(ignore_permissions=True)
		frappe.db.delete("Irrigation Shift Block", {"shift": ["like", "\\_TWR%"]})
		_row("_TWR70HA - SHIFT 1", cls.b[0], cls.big, 2.34, 59)
		_row("_TWR70HA - SHIFT 2", cls.b[1], cls.big, 2.34, 59)
		_row("_TWR70HA - SHIFT 3", cls.b[1], cls.big, 2.34, 59)  # block 2 in two shifts
		_row("_TWR23HA - SHIFT 1", cls.s, cls.small, 2.98, 100)
		frappe.db.delete("Weather Reading", {"farm": FARM})
		for i in range(7 * 9):
			day = datetime.date(2026, 10, 17) + datetime.timedelta(days=i)
			k = (day - datetime.date(2026, 12, 5)).days
			r = frappe.get_doc(
				{
					"doctype": "Weather Reading",
					"farm": FARM,
					"date": day,
					"rainfall_mm": RAIN[k] if 0 <= k < 7 else 0,
					"pan_cups": 8,
					"minimum_temperature": 12,
					"maximum_temperature": 28,
				}
			).insert(ignore_permissions=True)
			if 0 <= k < 7:
				frappe.db.set_value("Weather Reading", r.name, "et_crop", ET[k])
		for sec in (cls.big, cls.small):
			frappe.db.delete("Irrigation Season Stage", {"section": sec})
			frappe.get_doc(
				{
					"doctype": "Irrigation Season Stage",
					"farm": FARM,
					"section": sec,
					"stage": "Flowering → fruit expansion",
					"stage_pct": 100,
					"from_date": "2026-01-01",
				}
			).insert(ignore_permissions=True)

	def sec(self, d, section):
		return next(o for o in d["sections"] if o["section"] == section)

	def test_hours_match_the_sheet(self):
		d = WR.build(FARM, MONDAY)
		self.assertTrue(d["ok"])
		self.assertAlmostEqual(d["deficit"], 12.1643, places=3)
		big, small = self.sec(d, self.big), self.sec(d, self.small)
		self.assertAlmostEqual(big["per"], 12.1643 / 2.34 * 0.59, places=3)  # 3.07 h
		self.assertAlmostEqual(small["per"], 12.1643 / 2.98, places=3)  # 4.08 h, no coverage
		self.assertEqual(big["cycles"], 1)
		self.assertAlmostEqual(big["total"], 3 * big["per"], places=3)

	def test_water_counts_a_shared_block_once(self):
		d = WR.build(FARM, MONDAY)
		big = self.sec(d, self.big)
		self.assertAlmostEqual(big["ha"], 7.0)
		self.assertAlmostEqual(big["m3"], 12.1643 * 0.59 * 7.0 * 10, places=1)
		self.assertIn(self.b[1], d["twice"])

	def test_mid_week_any_day_reports_that_weeks_monday(self):
		self.assertEqual(WR.build(FARM, "2026-12-17")["monday"], MONDAY)

	def test_short_weather_gives_no_hours(self):
		frappe.db.savepoint("wr")
		try:
			frappe.db.delete("Weather Reading", {"farm": FARM, "date": "2026-12-09"})
			d = WR.build(FARM, MONDAY)
			self.assertFalse(d["ok"])
			self.assertEqual(d["tot_hours"], 0)
			self.assertIn("Not enough weather", WR.render(d))
		finally:
			frappe.db.rollback(save_point="wr")

	def test_render_and_csv(self):
		d = WR.build(FARM, MONDAY)
		html = WR.render(d)
		self.assertIn("Week 51 water requirements", html)
		self.assertLess(len(html.encode()), 100_000)  # Gmail clips at ~100 KB
		lines = WR.to_csv(d).splitlines()
		self.assertEqual(len(lines), 1 + 4)
		self.assertIn("Week 51", WR.subject(d))

	def test_off_sends_nothing(self):
		frappe.db.set_single_value("Irrigation Settings", "send_water_report", 0)
		frappe.clear_document_cache("Irrigation Settings", "Irrigation Settings")
		with patch.object(frappe, "sendmail") as sm:
			self.assertEqual(WR.send_weekly(), [])
			sm.assert_not_called()

	def test_on_sends_one_per_farm_to_recipients(self):
		frappe.db.set_single_value("Irrigation Settings", "send_water_report", 1)
		frappe.db.set_single_value(
			"Irrigation Settings", "water_report_recipients", "a@example.com\nb@example.com"
		)
		frappe.clear_document_cache("Irrigation Settings", "Irrigation Settings")
		with patch.object(frappe, "sendmail") as sm, patch.object(WR.WP, "_shift_farms", return_value=[FARM]):
			out = WR.send_weekly()
		self.assertEqual(len(out), 1)
		self.assertEqual(sm.call_args.kwargs["recipients"], ["a@example.com", "b@example.com"])


class TestTakeOverPatch(NoCommit, FrappeTestCase):
	SRC = 'RECIPIENTS = [\n    "austin@upande.com",   # x\n    "c@example.com",\n]\nSENDER = "notifications@karenroses.com"\n'

	def test_parses_the_script(self):
		self.assertEqual(P._list(self.SRC, "RECIPIENTS"), ["austin@upande.com", "c@example.com"])
		self.assertEqual(P._value(self.SRC, "SENDER"), "notifications@karenroses.com")

	def test_without_the_script_nothing_changes(self):
		with patch.object(frappe.db, "exists", return_value=False):
			self.assertEqual(P.execute(), {"moved": False})
