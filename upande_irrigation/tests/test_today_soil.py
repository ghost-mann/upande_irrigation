"""Today + Soil water endpoints: shapes, blank-not-modelled soil, sensor link round trip."""

import frappe
from frappe.tests import IntegrationTestCase

from upande_irrigation.api import soil, today


class TestTodaySoil(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.prof = frappe.get_all("Irrigation Block Profile", filters={"is_active": 1}, fields=["name", "block", "farm"], limit=1)
		if not self.prof:
			self.skipTest("site has no active Irrigation Block Profile")
		self.prof = self.prof[0]

	def test_today_shape(self):
		d = today.fetch(farm=self.prof.farm)
		for key in ("date", "farms", "numbers", "weather", "water", "due", "recording", "run_sheets"):
			self.assertIn(key, d)
		self.assertEqual(d["numbers"]["blocks"], len(d["due"]))
		self.assertTrue(all(x["state"] in ("Due", "Soon", "OK") for x in d["due"]))
		pcts = [x["pct_of_raw"] for x in d["due"]]
		self.assertEqual(pcts, sorted(pcts, reverse=True))

	def test_soil_blank_is_blank(self):
		d = soil.blocks(farm=self.prof.farm)
		blank = [r for r in d["rows"] if not r["date"]]
		for r in blank:
			self.assertIsNone(r["d30"])
			self.assertIsNone(r["status"])
		# readings sort before blanks
		dated = [bool(r["date"]) for r in d["rows"]]
		self.assertEqual(dated, sorted(dated, reverse=True))

	def test_link_sensor_round_trip(self):
		before = frappe.db.get_value("Irrigation Block Profile", self.prof.name,
		                             ["irrometer_sensor", "irrometer_sensor_name", "irrometer_depth_cm"], as_dict=True)
		try:
			soil.link_sensor(self.prof.block, "A840419D00000001", "Test logger", 60)
			row = next(r for r in soil.blocks(farm=self.prof.farm)["rows"] if r["block"] == self.prof.block)
			self.assertEqual(row["sensor"], "a840419d00000001")
			self.assertEqual(row["sensor_depth_cm"], 60)
			self.assertIn("a840419d00000001", [s["dev_eui"] for s in soil.sensors()])
			soil.link_sensor(self.prof.block, "")
			self.assertFalse(frappe.db.get_value("Irrigation Block Profile", self.prof.name, "irrometer_sensor"))
		finally:
			frappe.db.set_value("Irrigation Block Profile", self.prof.name, before)
			frappe.db.commit()
