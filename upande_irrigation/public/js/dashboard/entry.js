/* Pure helpers for the Data entry views (view_entry.js).
 *
 * Imports nothing and touches no browser global, so node --test can load it
 * (tests/js/entry.test.mjs). A "tab" here is one descriptor from
 * upande_irrigation.api.entry.types().
 */

const NUMERIC = new Set(["Float", "Currency", "Percent"]);
const INTEGER = new Set(["Int"]);
/* A row whose source is blank or this value was typed by hand; any other value
 * (a logger's) makes it read-only here (api/entry.py CHILD_SOURCE). */
export const MANUAL_SOURCE = "Manual";

const blank = (v) => v === undefined || v === null || (typeof v === "string" && v.trim() === "");

/* list_rows arguments: the sidebar's farm and period, when the tab can filter
 * on them, plus the tab's own filters that have a value. */
export function filterQuery(tab, sidebar, tabFilters) {
	const s = sidebar || {};
	const q = { tab: tab.tab };
	if (tab.farm_field && s.farm) q.farm = s.farm;
	if (tab.date_field) {
		if (s.from) q.from_date = s.from;
		if (s.to) q.to_date = s.to;
	}
	const f = {};
	Object.entries(tabFilters || {}).forEach(([k, v]) => {
		if (!blank(v)) f[k] = v;
	});
	if (Object.keys(f).length) q.filters = JSON.stringify(f);
	return q;
}

/* One input's raw value as the server should get it. Blank → null; a number
 * that does not parse (e.g. "2,5") → null too: collectForm reports it rather
 * than sending a wrong figure. */
export function formValue(fieldtype, raw) {
	if (fieldtype === "Check") return raw === true || raw === 1 || raw === "1" || raw === "on" ? 1 : 0;
	if (blank(raw)) return null;
	const s = String(raw).trim();
	if (NUMERIC.has(fieldtype) || INTEGER.has(fieldtype)) {
		if (!/^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$/.test(s)) return null;
		const n = Number(s);
		if (!Number.isFinite(n)) return null;
		if (INTEGER.has(fieldtype) && !Number.isInteger(n)) return null;
		return n;
	}
	if (fieldtype === "Datetime") {
		const t = s.replace("T", " ");
		return /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/.test(t) ? `${t}:00` : t;
	}
	if (fieldtype === "Time") return /^\d{1,2}:\d{2}$/.test(s) ? `${s.padStart(5, "0")}:00` : s;
	if (fieldtype === "Small Text" || fieldtype === "Text" || fieldtype === "Long Text") return String(raw);
	return s;
}

/* A stored value shaped for the browser's input (datetime-local, time). */
export function inputValue(fieldtype, v) {
	if (v === undefined || v === null) return "";
	const s = String(v);
	if (fieldtype === "Datetime") {
		const m = s.match(/^(\d{4}-\d{2}-\d{2})[ T](\d{1,2}:\d{2})/);
		return m ? `${m[1]}T${m[2].padStart(5, "0")}` : s;
	}
	if (fieldtype === "Time") {
		const m = s.match(/^(\d{1,2}):(\d{2})/);
		return m ? `${m[1].padStart(2, "0")}:${m[2]}` : s;
	}
	return s;
}

/* The form's values from {fieldname: raw}, and what is wrong with them.
 * Read-only fields are neither sent nor checked. */
export function collectForm(fields, raw) {
	const values = {};
	const errors = [];
	(fields || []).forEach((f) => {
		if (f.read_only) return;
		const r = raw ? raw[f.fieldname] : undefined;
		const v = formValue(f.fieldtype, r);
		values[f.fieldname] = v;
		if (v === null && !blank(r)) errors.push({ fieldname: f.fieldname, message: "is not a number" });
		else if (v === null && f.reqd) errors.push({ fieldname: f.fieldname, message: "is required" });
	});
	return { values, errors };
}

/* A child row that came from a device: shown, never edited or removed here. */
export function isLockedRow(row, sourceField) {
	if (!sourceField || !row) return false;
	const v = row[sourceField];
	return !blank(v) && v !== MANUAL_SOURCE;
}

/* A table cell's plain text (the caller escapes it). */
export function cellText(fieldtype, v) {
	if (fieldtype === "Check") return Number(v) ? "✓" : "";
	if (v === undefined || v === null || v === "") return "";
	if (NUMERIC.has(fieldtype)) {
		const n = Number(v);
		return Number.isFinite(n) ? String(Math.round(n * 100) / 100) : String(v);
	}
	if (fieldtype === "Datetime") return String(v).replace(/^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}).*$/, "$1 $2");
	return String(v);
}

/* What the side panel offers for `doc` (null = a new record):
 *   editable — inputs and Save;
 *   submit   — a saved draft of a tab that may submit, for a user who may;
 *   cancel   — a submitted record of a tab that may cancel, for a user with
 *              the cancel right (separate from submit). */
export function panelMode(tab, doc) {
	const none = { editable: false, submit: false, cancel: false };
	if (tab.read_only) return none;
	if (!doc || !doc.name) return { ...none, editable: !!tab.can_create };
	if (tab.append_only) return none;
	const ds = Number(doc.docstatus || 0);
	const acts = tab.actions || [];
	return {
		editable: ds === 0 && !!tab.can_write,
		submit: ds === 0 && !!tab.can_submit && acts.includes("submit"),
		cancel: ds === 1 && !!tab.can_cancel && acts.includes("cancel"),
	};
}

/* Which child-row controls the panel shows. An edit_rows_only tab (run sheets:
 * the generator owns which rows exist) edits rows in place, never adds or
 * removes them — the server refuses both (api/entry.py _replace_rows). */
export function rowControls(tab, editable) {
	const free = !!editable && !(tab && tab.edit_rows_only);
	return { add: free, remove: free };
}

/* What save() sends so the server can refuse a stale copy: the `modified` the
 * record was loaded with. Not for a new record, nor a Single's table row. */
export function staleGuard(tab, doc) {
	if (!doc || !doc.name || (tab && tab.single) || !doc.modified) return {};
	return { modified: doc.modified };
}

/* The tab's one-line note (api/entry.py TYPES note), e.g. that a shift row's
 * shift-level fields apply to every block of the shift. Only while editing. */
export function panelNote(tab, editable) {
	return editable && tab && tab.note ? String(tab.note) : "";
}
