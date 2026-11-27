"""Water Flow writes: pump override and tensiometer log, gated like valve overrides.

Locks out: a read-only user switching a pump or logging a reading; a pump
override that rewrites the profile's flow; Water Transfer losing its farm.
"""

import frappe
from frappe.tests.utils import FrappeTestCase

from upande_irrigation.api import flow
from upande_irrigation.tests.helpers import NoCommit, make_farm, make_warehouse

FARM = "_Test Flow Farm"


def make_user(email, roles):
	if not frappe.db.exists("User", email):
		frappe.get_doc({"doctype": "User", "email": email, "first_name": email.split("@")[0],
		                "send_welcome_email": 0, "user_type": "System User"}).insert(ignore_permissions=True)
	user = frappe.get_doc("User", email)
	user.set("roles", [])
	user.add_roles(*roles)
	return email


class TestFlowActions(NoCommit, FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_farm(FARM)
		cls.section = make_warehouse("_Test FA Section", is_group=1, farm=FARM)
		cls.block = make_warehouse("_Test FA Block 1", parent=cls.section, farm=FARM)
		cls.pump = frappe.get_doc({"doctype": "Irrigation Pump Profile", "farm": FARM, "irrigation_section": cls.section,
		                           "pump_name": "_FA Pump", "pump_flow_rate_m3_per_hr": 40}).insert(ignore_permissions=True).name
		cls.viewer = make_user("_fa_viewer@example.com", ["Agriculture User"])
		cls.manager = make_user("_fa_manager@example.com", ["Agriculture Manager"])
		frappe.get_doc({"doctype": "Weather Reading", "farm": FARM, "date": "2026-11-12", "rainfall_mm": 0, "pan_cups": 10,
		                "minimum_temperature": 12, "maximum_temperature": 28}).insert(ignore_permissions=True)

	def tearDown(self):
		frappe.set_user("Administrator")

	def test_pump_override_sets_state(self):
		flow.set_pump_override(self.pump, "Forced Off")
		doc = frappe.get_doc("Irrigation Pump Profile", self.pump)
		self.assertEqual(doc.manual_state, "Forced Off")
		self.assertEqual(doc.manual_state_set_by, "Administrator")
		self.assertTrue(doc.manual_state_set_at)
		self.assertEqual(doc.pump_flow_rate_m3_per_hr, 40)

	def test_pump_override_rejects_bad_state(self):
		with self.assertRaises(frappe.ValidationError):
			flow.set_pump_override(self.pump, "On")

	def test_pump_override_needs_valve_write(self):
		frappe.set_user(self.viewer)
		with self.assertRaises(frappe.PermissionError):
			flow.set_pump_override(self.pump, "Forced On")

	def test_pump_override_allowed_for_agriculture_manager(self):
		frappe.set_user(self.manager)
		self.assertFalse(frappe.has_permission("Irrigation Pump Profile", "write"))
		flow.set_pump_override(self.pump, "Forced On")
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("Irrigation Pump Profile", self.pump, "manual_state"), "Forced On")

	def test_log_irrometer_creates_row(self):
		out = flow.log_irrometer(self.block, 45, 30, "2026-11-12")
		row = frappe.get_doc("Irrometer Reading", out["name"])
		self.assertEqual((row.irrometer_1ft_reading, row.irrometer_2ft_reading, row.status), (45, 30, "Dry"))
		out = flow.log_irrometer(self.block, 35, None, "2026-11-12")
		self.assertEqual(frappe.db.get_value("Irrometer Reading", out["name"], "status"), "Wet")

	def test_log_irrometer_needs_a_weather_reading(self):
		with self.assertRaises(frappe.ValidationError):
			flow.log_irrometer(self.block, 30, None, "2026-11-11")
		self.assertFalse(frappe.db.exists("Weather Reading", {"farm": FARM, "date": "2026-11-11"}))

	def test_log_irrometer_needs_valve_write(self):
		frappe.set_user(self.viewer)
		with self.assertRaises(frappe.PermissionError):
			flow.log_irrometer(self.block, 30, None, "2026-11-12")

	def test_water_transfer_has_farm_field(self):
		field = frappe.get_meta("Water Transfer").get_field("farm")
		self.assertEqual(field.options, "Farm")
		self.assertEqual(field.allow_on_submit, 1)  # submitted rows from before the field must still be assignable


class TestFlowLogging(NoCommit, FrappeTestCase):
	"""Meter readings and transfers logged from the pump popups."""

	FARM = "_Test FL Farm"

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_farm(cls.FARM)
		cls.section = make_warehouse("_Test FL Section", is_group=1, farm=cls.FARM)
		frappe.db.delete("Irrigation Pump Profile", {"farm": cls.FARM})
		cls.pump = frappe.get_doc({"doctype": "Irrigation Pump Profile", "farm": cls.FARM, "irrigation_section": cls.section,
		                           "pump_name": "_FL Pump"}).insert(ignore_permissions=True).name
		cls.intake = frappe.get_doc({"doctype": "Irrigation Pump Profile", "farm": cls.FARM, "pump_role": "Reservoir intake",
		                             "pump_name": "_FL Main", "water_meter_multiplier": 10}).insert(ignore_permissions=True).name
		cls.viewer = make_user("_fa_viewer@example.com", ["Agriculture User"])

	def tearDown(self):
		frappe.set_user("Administrator")

	def test_log_meter_saves_both_readings_on_the_pump(self):
		out = flow.log_meter(self.pump, water=120, electricity=40, date="2026-11-20 07:00:00")
		w = frappe.get_doc("Water Meter Reading", out["Water Meter Reading"]["name"])
		e = frappe.get_doc("Electricity Meter Reading", out["Electricity Meter Reading"]["name"])
		self.assertEqual((w.pump, w.docstatus, w.irrigation_section), (self.pump, 1, self.section))
		self.assertEqual((e.pump, e.docstatus), (self.pump, 1))

	def test_log_meter_needs_a_value(self):
		with self.assertRaises(frappe.ValidationError):
			flow.log_meter(self.pump)

	def test_log_transfer_on_the_main_pump(self):
		out = flow.log_transfer(self.intake, "07:00", "13:30", water_start=100, water_stop=160, date="2026-11-20")
		t = frappe.get_doc("Water Transfer", out["name"])
		self.assertEqual((t.docstatus, t.water_used, str(t.total_hours), t.farm), (1, 600, "6:30:00", self.FARM))

	def test_log_transfer_rejects_a_section_pump(self):
		with self.assertRaises(frappe.ValidationError):
			flow.log_transfer(self.pump, "07:00", "08:00", water_start=1, water_stop=2)

	def test_a_viewer_cannot_log(self):
		frappe.set_user(self.viewer)
		with self.assertRaises(frappe.PermissionError):
			flow.log_meter(self.pump, water=1)
