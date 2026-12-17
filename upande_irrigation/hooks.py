app_name = "upande_irrigation"
app_title = "Upande Irrigation"
app_publisher = "Upande"
app_description = "Smart Irrigation System"
app_email = "dev@upnade.com"
app_license = "mit"

# Apps
# ------------------

required_apps = ["erpnext", "upande_core"]

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "upande_irrigation",
# 		"logo": "/assets/upande_irrigation/logo.png",
# 		"title": "Upande Irrigation",
# 		"route": "/upande_irrigation",
# 		"has_permission": "upande_irrigation.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/upande_irrigation/css/upande_irrigation.css"
# app_include_js = "/assets/upande_irrigation/js/upande_irrigation.js"
# Desk-side redirect for the renamed v15 workspace -- see the file.
app_include_js = [
	"/assets/upande_irrigation/js/desk_routes.js",
	# Animated logos play only on hover -- see the file.
	"/assets/upande_irrigation/js/hover_logos.js",
]

# include js, css files in header of web template
# web_include_css = "/assets/upande_irrigation/css/upande_irrigation.css"
# web_include_js = "/assets/upande_irrigation/js/upande_irrigation.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "upande_irrigation/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "upande_irrigation/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "upande_irrigation.utils.jinja_methods",
# 	"filters": "upande_irrigation.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "upande_irrigation.install.before_install"
# The app's DocPerms name Roles that no app in a clean site's inventory
# creates (ERPNext v16 dropped the Agriculture roles). Without this the
# DocTypes are unreachable for every non-Administrator -- see install.py.
after_install = "upande_irrigation.setup.after_install"
# The desk shell (navigation block, Desktop Icon, legacy cleanup) must be
# re-asserted on every migrate -- see setup.py.
after_migrate = "upande_irrigation.setup.after_migrate"

# Uninstallation
# ------------

# before_uninstall = "upande_irrigation.uninstall.before_uninstall"
# after_uninstall = "upande_irrigation.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "upande_irrigation.utils.before_app_install"
# after_app_install = "upande_irrigation.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "upande_irrigation.utils.before_app_uninstall"
# after_app_uninstall = "upande_irrigation.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "upande_irrigation.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

doc_events = {
	"Weather Reading": {
		"before_save": "upande_irrigation.events.weather_reading.compute_derived",
	},
	"Irrigation Scheduler": {
		"validate": "upande_irrigation.upande_irrigation.doctype.irrigation_shift_block.irrigation_shift_block.validate_shift_blocks",
	},
}

# Client-side form scripts (DB Client Scripts moved into app source)
doctype_js = {
	"Irrigation Scheduler":      "public/js/irrigation_scheduler.js",
	"Reservoir Pumping Record":  "public/js/reservoir_pumping_record.js",
}

# Website
# -------
# /meniscus, /irrigation-now and /irrigation-control were consolidated into the
# single /upande-irrigation dashboard. The old page files are gone; these
# redirects are the compatibility layer, and they deep-link to the equivalent
# view so an existing bookmark still lands where the operator expects.
website_redirects = [
    {"source": "/meniscus", "target": "/upande-irrigation"},
    {"source": "/irrigation-now", "target": "/upande-irrigation#now"},
    {"source": "/irrigation-control", "target": "/upande-irrigation#control"},
]

# The /apps launcher tile. The logo is copied into this app rather than read from
# /assets/upande_core/ so the tile does not break on a site that has irrigation
# without upande_core — the destination has both today, but the app should not
# depend on that.
add_to_apps_screen = [
	{
		"name": "upande_irrigation",
		"logo": "/assets/upande_irrigation/images/upande-logo.png",
		"title": "Upande Irrigation",
		"route": "/desk/upande-irrigation",
	}
]

# Scheduled Tasks
# ---------------
scheduler_events = {
	# The morning run sheet: hourly, acting once at Irrigation Scheduler.run_hour.
	# Replaced the Friday 06:00 weekly planner generation on 2026-09-28.
	"hourly": [
		"upande_irrigation.scheduled.daily.maybe_run",
	],
	"cron": {
		# Weekly water-requirements email (Irrigation Settings → Weekly water report).
		"0 6 * * 1": ["upande_irrigation.api.water_report.send_weekly"],
	},
}

# Fixtures consolidated below near end of file.

# Testing
# -------

# before_tests = "upande_irrigation.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "upande_irrigation.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "upande_irrigation.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["upande_irrigation.utils.before_request"]
# after_request = ["upande_irrigation.utils.after_request"]

# Job Events
# ----------
# before_job = ["upande_irrigation.utils.before_job"]
# after_job = ["upande_irrigation.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"upande_irrigation.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []

fixtures = [
    {"doctype": "Property Setter", "filters": [["module", "=", "Upande Irrigation"]]},
    # The workspace's Custom HTML Block is upserted by setup.py from
    # custom_html_block/, not shipped as a fixture.
]