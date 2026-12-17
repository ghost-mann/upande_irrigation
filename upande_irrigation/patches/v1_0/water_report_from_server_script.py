"""Take over the weekly water report from the stop-gap Server Script.

Kaitet live ran the report as Server Script "Lokitela Water Requirements Weekly"
(Monday 06:00) before it shipped in the app. Where that script exists, copy its
recipients and sender into Irrigation Settings, switch the app's report on, and
disable the script so the email goes out once. Sites without the script keep the
report off (a new Check on a saved Single reads 0) until someone turns it on.
"""

import re

import frappe

SCRIPT = "Lokitela Water Requirements Weekly"
EMAIL = re.compile(r'"([^"\s@]+@[^"\s@]+)"')


def _list(source, name):
	m = re.search(name + r"\s*=\s*\[(.*?)\]", source, re.S)
	return EMAIL.findall(m.group(1)) if m else []


def _value(source, name):
	m = re.search(name + r'\s*=\s*"([^"]*)"', source)
	return m.group(1) if m else ""


def execute():
	if not frappe.db.exists("Server Script", SCRIPT):
		return {"moved": False}
	source = frappe.db.get_value("Server Script", SCRIPT, "script") or ""
	enabled = not frappe.db.get_value("Server Script", SCRIPT, "disabled")
	recipients = _list(source, "RECIPIENTS")
	sender = _value(source, "SENDER")

	if recipients and not frappe.db.get_single_value("Irrigation Settings", "water_report_recipients"):
		frappe.db.set_single_value("Irrigation Settings", "water_report_recipients", "\n".join(recipients))
	if sender and not frappe.db.get_single_value("Irrigation Settings", "water_report_sender"):
		frappe.db.set_single_value("Irrigation Settings", "water_report_sender", sender)
	if enabled and recipients:
		frappe.db.set_single_value("Irrigation Settings", "send_water_report", 1)
	try:
		# a real save drops the script's Scheduled Job Type with it
		doc = frappe.get_doc("Server Script", SCRIPT)
		doc.disabled = 1
		doc.save(ignore_permissions=True)
	except Exception:
		frappe.db.set_value("Server Script", SCRIPT, "disabled", 1)
	frappe.clear_document_cache("Irrigation Settings", "Irrigation Settings")
	return {"moved": True, "recipients": recipients, "sender": sender, "enabled": enabled}
