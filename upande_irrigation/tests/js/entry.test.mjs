import { test } from "node:test";
import assert from "node:assert/strict";
import {
	filterQuery,
	formValue,
	inputValue,
	collectForm,
	isLockedRow,
	cellText,
	panelMode,
	rowControls,
	staleGuard,
	panelNote,
} from "../../public/js/dashboard/entry.js";

const WEATHER = { tab: "weather", date_field: "date", farm_field: "farm" };
const SHIFTS = { tab: "shifts", date_field: null, farm_field: "farm" };
const SENSORS = { tab: "sensors", date_field: "timestamp", farm_field: null };

test("filterQuery sends the sidebar farm and period and only the non-blank tab filters", () => {
	const q = filterQuery(WEATHER, { farm: "Lokitela", from: "2026-12-01", to: "2026-12-12" }, { pump: "P1", flag: "", x: null });
	assert.deepEqual(q, {
		tab: "weather",
		farm: "Lokitela",
		from_date: "2026-12-01",
		to_date: "2026-12-12",
		filters: JSON.stringify({ pump: "P1" }),
	});
});

test("filterQuery leaves out what the tab cannot filter on", () => {
	/* no date field: no period; no farm field: no farm */
	assert.deepEqual(filterQuery(SHIFTS, { farm: "F", from: "2026-01-01", to: "2026-01-31" }, {}), { tab: "shifts", farm: "F" });
	assert.deepEqual(filterQuery(SENSORS, { farm: "F", from: "2026-01-01", to: "2026-01-31" }, {}), {
		tab: "sensors",
		from_date: "2026-01-01",
		to_date: "2026-01-31",
	});
	/* All farms is the empty string: not sent */
	assert.deepEqual(filterQuery(WEATHER, { farm: "", from: "", to: "" }, undefined), { tab: "weather" });
});

test("filterQuery keeps a Check filter's 0", () => {
	assert.deepEqual(filterQuery(SHIFTS, {}, { is_active: 0 }), { tab: "shifts", filters: JSON.stringify({ is_active: 0 }) });
});

test("formValue parses numbers strictly", () => {
	assert.equal(formValue("Float", "2,5"), null);
	assert.equal(formValue("Float", "2.5"), 2.5);
	assert.equal(formValue("Float", " 12 "), 12);
	assert.equal(formValue("Float", "abc"), null);
	assert.equal(formValue("Percent", "40"), 40);
	assert.equal(formValue("Int", "3"), 3);
	assert.equal(formValue("Int", "3.5"), null);
	assert.equal(formValue("Float", 0), 0);
	assert.equal(formValue("Float", "0"), 0);
});

test("formValue: Check to 0/1, blanks to null, dates passed through", () => {
	assert.equal(formValue("Check", true), 1);
	assert.equal(formValue("Check", false), 0);
	assert.equal(formValue("Check", "1"), 1);
	assert.equal(formValue("Check", "0"), 0);
	assert.equal(formValue("Check", ""), 0);
	assert.equal(formValue("Float", ""), null);
	assert.equal(formValue("Data", "  "), null);
	assert.equal(formValue("Link", undefined), null);
	assert.equal(formValue("Date", "2026-12-12"), "2026-12-12");
	assert.equal(formValue("Data", " Pump 1 "), "Pump 1");
	assert.equal(formValue("Small Text", "two\nlines"), "two\nlines");
});

test("formValue turns a datetime-local input into Frappe's Datetime", () => {
	assert.equal(formValue("Datetime", "2026-12-12T08:30"), "2026-12-12 08:30:00");
	assert.equal(formValue("Datetime", "2026-12-12T08:30:15"), "2026-12-12 08:30:15");
	assert.equal(formValue("Time", "08:30"), "08:30:00");
});

test("inputValue shapes stored values for the browser's inputs", () => {
	assert.equal(inputValue("Datetime", "2026-12-12 08:30:00"), "2026-12-12T08:30");
	assert.equal(inputValue("Datetime", "2026-12-12 08:30:00.123456"), "2026-12-12T08:30");
	assert.equal(inputValue("Time", "8:05:00"), "08:05");
	assert.equal(inputValue("Float", 2.5), "2.5");
	assert.equal(inputValue("Float", null), "");
	assert.equal(inputValue("Date", "2026-12-12"), "2026-12-12");
});

test("collectForm reports bad numbers and missing required fields, skipping read-only ones", () => {
	const fields = [
		{ fieldname: "farm", fieldtype: "Link", reqd: 1 },
		{ fieldname: "rain", fieldtype: "Float", reqd: 0 },
		{ fieldname: "pan", fieldtype: "Float", reqd: 1 },
		{ fieldname: "calc", fieldtype: "Float", reqd: 1, read_only: 1 },
	];
	const { values, errors } = collectForm(fields, { farm: "", rain: "2,5", pan: "4", calc: "" });
	assert.deepEqual(values, { farm: null, rain: null, pan: 4 });
	assert.deepEqual(errors.map((e) => e.fieldname).sort(), ["farm", "rain"]);
	const ok = collectForm(fields, { farm: "F", rain: "", pan: "4" });
	assert.deepEqual(ok, { values: { farm: "F", rain: null, pan: 4 }, errors: [] });
});

test("isLockedRow: a row from a device, not one typed by hand", () => {
	assert.equal(isLockedRow({ source: "Sensor" }, "source"), true);
	assert.equal(isLockedRow({ source: "Manual" }, "source"), false);
	assert.equal(isLockedRow({ source: "" }, "source"), false);
	assert.equal(isLockedRow({}, "source"), false);
	assert.equal(isLockedRow({ source: "Sensor" }, null), false);
});

test("cellText formats by fieldtype", () => {
	assert.equal(cellText("Check", 1), "✓");
	assert.equal(cellText("Check", 0), "");
	assert.equal(cellText("Float", 2.5), "2.5");
	assert.equal(cellText("Float", 1 / 3), "0.33");
	assert.equal(cellText("Float", null), "");
	assert.equal(cellText("Datetime", "2026-12-12 08:30:00"), "2026-12-12 08:30");
	assert.equal(cellText("Data", "x"), "x");
});

test("panelMode decides what the panel lets the user do", () => {
	const tab = { read_only: false, append_only: false, can_create: true, can_write: true, can_submit: true, can_cancel: true, actions: ["submit", "cancel"] };
	assert.deepEqual(panelMode(tab, null), { editable: true, submit: false, cancel: false });
	assert.deepEqual(panelMode(tab, { name: "X", docstatus: 0 }), { editable: true, submit: true, cancel: false });
	assert.deepEqual(panelMode(tab, { name: "X", docstatus: 1 }), { editable: false, submit: false, cancel: true });
	assert.deepEqual(panelMode(tab, { name: "X", docstatus: 2 }), { editable: false, submit: false, cancel: false });
	/* submit and cancel are separate rights: Irrigation User may submit, not cancel */
	assert.deepEqual(panelMode({ ...tab, can_cancel: false }, { name: "X", docstatus: 1 }), { editable: false, submit: false, cancel: false });
	assert.deepEqual(panelMode({ ...tab, can_cancel: false }, { name: "X", docstatus: 0 }), { editable: true, submit: true, cancel: false });
	assert.deepEqual(panelMode({ ...tab, can_submit: false }, { name: "X", docstatus: 1 }), { editable: false, submit: false, cancel: true });
	assert.deepEqual(panelMode({ ...tab, can_submit: false }, { name: "X", docstatus: 0 }), { editable: true, submit: false, cancel: false });
	assert.deepEqual(panelMode({ ...tab, can_write: false }, { name: "X", docstatus: 0 }), { editable: false, submit: true, cancel: false });
	assert.deepEqual(panelMode({ ...tab, can_create: false }, null), { editable: false, submit: false, cancel: false });
	const valves = { ...tab, append_only: true, actions: [] };
	assert.deepEqual(panelMode(valves, null), { editable: true, submit: false, cancel: false });
	assert.deepEqual(panelMode(valves, { name: "V", docstatus: 0 }), { editable: false, submit: false, cancel: false });
	assert.deepEqual(panelMode({ ...tab, read_only: true }, { name: "S" }), { editable: false, submit: false, cancel: false });
});

test("rowControls: an edit-rows-only tab (run sheets) neither adds nor removes rows", () => {
	assert.deepEqual(rowControls({ edit_rows_only: true }, true), { add: false, remove: false });
	assert.deepEqual(rowControls({ edit_rows_only: false }, true), { add: true, remove: true });
	assert.deepEqual(rowControls({}, false), { add: false, remove: false });
});

test("staleGuard sends the loaded modified for a saved record, not for a new one or a Single's row", () => {
	assert.deepEqual(staleGuard({ single: false }, { name: "WR-1", modified: "2026-12-12 10:00:00.123456" }), { modified: "2026-12-12 10:00:00.123456" });
	assert.deepEqual(staleGuard({ single: false }, null), {});
	assert.deepEqual(staleGuard({ single: false }, { name: "" }), {});
	assert.deepEqual(staleGuard({ single: true }, { name: "row1", modified: "x" }), {});
});

test("panelNote: the tab's one-line note, shown only while the panel can edit", () => {
	const shifts = { note: "Farm, section, active, rate and coverage apply to every block of this shift." };
	assert.equal(panelNote(shifts, true), shifts.note);
	assert.equal(panelNote(shifts, false), "");
	assert.equal(panelNote({}, true), "");
});
