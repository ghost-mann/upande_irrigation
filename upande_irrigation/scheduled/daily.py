"""Morning run sheet — the hourly cron generates today's sheet once, at the
Irrigation Scheduler's run hour.

Hourly rather than a fixed daily cron so the hour stays a setting (run_hour on
Irrigation Scheduler) instead of a code change. Replaces the Friday weekly job.
"""

import frappe

GUARD_KEY = "upande_irrigation:runsheet_generated"
WEEKLY_GUARD_KEY = "upande_irrigation:weekplan_generated"
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _weekly_window(now, day, hour):
	"""(start, end) of the weekly-plan window containing `now`: from `day` at `hour`
	to the following Monday at `hour`. None when `now` is outside it."""
	import datetime

	at = datetime.datetime.combine(now.date(), datetime.time(hour))
	start = at - datetime.timedelta(days=(now.weekday() - day) % 7)
	if start > now:
		start -= datetime.timedelta(days=7)
	end = start + datetime.timedelta(days=(7 - start.weekday()) % 7 or 7)
	return (start, end) if start <= now < end else None


def maybe_weekly(now=None):
	"""Saturday draft of next week's plans, then an hourly refresh of the Drafts whose
	weather is still short, until Monday's run hour. Returns generated/retry/refreshed/idle
	(retry: some section failed, the guard stays unset so the next tick runs again)."""
	previous_user = frappe.session.user
	try:
		cfg = frappe.get_cached_doc("Irrigation Scheduler")
		if not cfg.enabled or not cfg.auto_run_enabled:
			return "idle"
		now = now or frappe.utils.now_datetime()
		hour = int(cfg.run_hour if cfg.run_hour not in (None, "") else 5)
		day = DAYS.index(cfg.run_day_of_week) if cfg.run_day_of_week in DAYS else 5
		window = _weekly_window(now, day, hour)
		if not window:
			return "idle"
		week_start = str(window[1].date())
		from upande_irrigation.api import weekplan

		frappe.set_user("Administrator")
		if frappe.cache.get_value(WEEKLY_GUARD_KEY) != week_start:
			_plans, failed = weekplan.generate_week(week_start=week_start)
			# generate_week logs and counts a section's error instead of raising, so
			# the guard is set only when no section failed: otherwise the next hourly
			# tick runs the whole week again (Approved plans are left alone).
			if failed:
				return "retry"
			frappe.cache.set_value(WEEKLY_GUARD_KEY, week_start, expires_in_sec=7 * 86400)
			return "generated"
		minimum = frappe.utils.cint(frappe.db.get_single_value("Irrigation Settings", "min_weather_days") or 7)
		farms = set()
		for p in frappe.get_all("Irrigation Week Plan", filters={"week_start": week_start, "status": "Draft",
		                        "weather_days": ["<", minimum]}, fields=["name", "farm"]):
			if not frappe.db.exists("Irrigation Week Plan Shift", {"parent": p.name, "edited": 1}):
				farms.add(p.farm)
		done = 0
		for farm in sorted(farms):
			try:
				_plans, failed = weekplan.generate_week(farm=farm, week_start=week_start, force=False)
				done += 0 if failed else 1
			except Exception:
				frappe.log_error(title="Upande Irrigation — weekly plan failed")
		return "refreshed" if done else "idle"
	except Exception:
		frappe.log_error(title="Upande Irrigation — weekly plan failed")
		return "idle"
	finally:
		frappe.set_user(previous_user)


def maybe_run():
	maybe_weekly()
	cfg = frappe.get_cached_doc("Irrigation Scheduler")
	if not cfg.enabled or not cfg.auto_run_enabled:
		return
	now = frappe.utils.now_datetime()
	# At or after the run hour (not only during it), so a delayed hourly job or a
	# failed attempt still produces the day's sheet.
	if now.hour < int(cfg.run_hour if cfg.run_hour not in (None, "") else 5):
		return
	today = str(now.date())
	if frappe.cache.get_value(GUARD_KEY) == today:
		return
	# The cache guard alone is not enough: a full cache clear during the day
	# (saving a Server Script, System Settings, a DocType) drops it, and the next
	# tick rebuilt the morning sheet after the run window had closed, turning
	# every cycle into "Not placed". A sheet already made today stands.
	if frappe.db.exists("Irrigation Run Sheet", {"date": today}):
		frappe.cache.set_value(GUARD_KEY, today, expires_in_sec=86400)
		return
	try:
		from upande_irrigation.api.runsheet import generate

		frappe.set_user("Administrator")
		generate()
		# Marked done only on success, so a failed run is retried next hour.
		frappe.cache.set_value(GUARD_KEY, today, expires_in_sec=86400)
	except Exception:
		frappe.log_error(title="Upande Irrigation — morning run sheet failed")
