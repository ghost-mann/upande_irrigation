"""Server-side context for /upande-irrigation.

The single operator dashboard for the app: weather, IoT telemetry, water and
energy, year-on-year comparison, the 3D field map, live shift status and valve
control — one sidebar, one theme (the Upande house style).

Replaces the former /meniscus, /irrigation-now and /irrigation-control pages,
which now 301 here (see website_redirects in hooks.py).

The page shell is static HTML; every view fetches its own data from
upande_irrigation.api.* through public/js/dashboard/api.js.
"""

import os

import frappe

no_cache = 1  # data is live; don't cache the shell

# The product is the same everywhere; only the organisation under it changes per
# deployment, and that comes from Irrigation Settings.
PRODUCT_NAME = "Upande Irrigation"

# The dashboard's CSS and JS are served straight from public/ (symlinked into
# sites/assets), and Frappe sends those with Cache-Control: max-age=43200.
# Without a version token in the URL, a deploy would not reach an operator's
# browser for another twelve hours. These are the files to fingerprint.
_ASSET_DIRS = (("css",), ("js", "dashboard"))


def get_context(context):
    # AJAX calls require an authenticated session — redirect Guests so we never
    # render a page that's going to 403 its own data fetches.
    if frappe.session.user == "Guest":
        frappe.local.flags.redirect_location = "/login?redirect-to=/upande-irrigation"
        raise frappe.Redirect

    context.title = "Upande Irrigation"
    context.full_width = True
    # frappe.local.session.get("csrf_token") — what the old pages used — reads the
    # session dict, where the token is not stored, and so always came back None.
    # Those pages happened to work because their JS fell back to the csrf_token
    # cookie. Ask the sessions module for the real token instead, so writes
    # (valve overrides, logging a Weather Reading) don't depend on that fallback.
    context.csrf_token = frappe.sessions.get_csrf_token()
    context.current_user = frappe.session.user
    context.today = frappe.utils.nowdate()
    context.product_name = PRODUCT_NAME
    context.organisation = _organisation()
    context.farms = _irrigation_farms()
    context.asset_version = _asset_version()
    context.user_label = _user_label()
    context.user_initials = _initials(context.user_label)
    # Views hide manager-only actions (Week plan: save / approve / generate) for
    # readers. The server still enforces the roles; this only spares a click.
    context.roles = frappe.get_roles()

    return context


def _user_label():
    """Full name for the sidebar's user block, falling back to the login."""
    name = frappe.db.get_value("User", frappe.session.user, "full_name")
    return name or frappe.session.user


def _initials(label):
    """"Teddy Waweru" → "TW"; a bare login → its first two letters."""
    parts = [p for p in str(label or "").replace(".", " ").split() if p]
    if len(parts) >= 2:
        return (parts[0][0] + parts[1][0]).upper()
    if parts:
        return parts[0][:2].upper()
    return "??"


def _asset_version():
    """Fingerprint the dashboard's assets so a deploy busts the browser cache.

    Newest mtime across the CSS and view modules, hex-encoded. It changes when
    and only when one of those files changes, which is the behaviour a cache
    token needs — a build timestamp would churn on every unrelated build, and a
    static version string would go stale the moment someone forgot to bump it.
    """
    newest = 0
    base = frappe.get_app_path("upande_irrigation", "public")
    for parts in _ASSET_DIRS:
        d = os.path.join(base, *parts)
        try:
            for name in os.listdir(d):
                if name.endswith((".css", ".js")):
                    newest = max(newest, int(os.path.getmtime(os.path.join(d, name))))
        except OSError:
            continue
    return format(newest, "x") if newest else "0"


def _organisation():
    """The estate or group this deployment serves, from Irrigation Settings.

    Deliberately not Global Defaults' default_company: this app ships to several
    farms, and the header must not carry one customer's accounting company. A
    blank value is valid — the header then shows the product name alone.
    """
    try:
        return (frappe.db.get_single_value("Irrigation Settings", "organisation_name") or "").strip()
    except Exception:
        return ""


def _irrigation_farms():
    """Farms the dashboard should offer in its filter.

    Farms flagged is_irrigation_farm, falling back to every farm so a site that
    hasn't set the flag yet still gets a usable picker.

    The flag lived on upande_kaitet's Farm (v15). upande_core's Farm, which v16
    sites run, does not have it, and filtering on a missing column raised --
    which landed in the except below and left the picker with no farms at all,
    so nobody could log a reading. Filter on it only where the field exists.
    """
    try:
        farms = []
        if frappe.get_meta("Farm").has_field("is_irrigation_farm"):
            farms = frappe.get_all(
                "Farm",
                filters={"is_irrigation_farm": 1},
                fields=["name"],
                order_by="name asc",
            )
        if not farms:
            farms = frappe.get_all("Farm", fields=["name"], order_by="name asc")
        return [f["name"] for f in farms]
    except Exception:
        # Farm lives in upande_kaitet; don't take the whole page down if the
        # doctype is missing on this site.
        frappe.log_error(title="Upande Irrigation dashboard — farm lookup failed")
        return []
