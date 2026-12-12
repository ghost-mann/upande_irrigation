import { test } from "node:test";
import assert from "node:assert/strict";
import { rowTotals, capacityState, defaultWeekStart, cyclesByDay, reconcile, savedLine, netMmText } from "../../public/js/dashboard/weekplan.js";

test("rowTotals sums hours and cycles, tolerating blanks and strings", () => {
	assert.deepEqual(rowTotals([]), { hours: 0, cycles: 0 });
	assert.deepEqual(rowTotals(null), { hours: 0, cycles: 0 });
	const t = rowTotals([
		{ hours: 4.5, cycles: 2 },
		{ hours: "3.25", cycles: "1" },
		{ hours: null, cycles: undefined },
	]);
	assert.equal(t.hours, 7.75);
	assert.equal(t.cycles, 3);
});

test("rowTotals does not leak float noise", () => {
	assert.equal(rowTotals([{ hours: 0.1, cycles: 1 }, { hours: 0.2, cycles: 1 }]).hours, 0.3);
});

test("capacityState: ok under 90 %, tight from 90 %, over past capacity", () => {
	assert.equal(capacityState(100, 168), "ok");
	assert.equal(capacityState(151, 168), "tight");
	assert.equal(capacityState(151.2, 168), "tight"); /* exactly 90 % */
	assert.equal(capacityState(168, 168), "tight");
	assert.equal(capacityState(170, 168), "over");
	assert.equal(capacityState(0, 168), "ok");
});

test("capacityState with no capacity: any planned hours are over", () => {
	assert.equal(capacityState(0, 0), "ok");
	assert.equal(capacityState(5, 0), "over");
	assert.equal(capacityState(5, null), "over");
});

test("defaultWeekStart: this Monday Mon–Wed, next Monday Thu–Sun", () => {
	assert.equal(defaultWeekStart(new Date(2026, 11, 7)), "2026-12-07"); /* Mon */
	assert.equal(defaultWeekStart(new Date(2026, 11, 9)), "2026-12-07"); /* Wed */
	assert.equal(defaultWeekStart(new Date(2026, 11, 10)), "2026-12-14"); /* Thu */
	assert.equal(defaultWeekStart(new Date(2026, 11, 12)), "2026-12-14"); /* Sat */
	assert.equal(defaultWeekStart(new Date(2026, 11, 13)), "2026-12-14"); /* Sun */
	assert.equal(defaultWeekStart(new Date(2026, 11, 31)), "2027-01-04"); /* Thu, across the year */
});

test("cyclesByDay groups placed cycles by date in time order, not-placed last", () => {
	const days = cyclesByDay([
		{ shift: "B", lane: 1, planned_start: "2026-12-15 08:00:00", planned_end: "2026-12-15 10:00:00", status: "Planned" },
		{ shift: "A", lane: 2, planned_start: "2026-12-14 09:00:00", planned_end: "2026-12-14 11:00:00", status: "Planned" },
		{ shift: "A", lane: 1, planned_start: "2026-12-14 06:00:00", planned_end: "2026-12-14 08:00:00", status: "Planned" },
		{ shift: "C", status: "Not placed", reason: "no window left" },
	]);
	assert.deepEqual(days.map((d) => d.date), ["2026-12-14", "2026-12-15", ""]);
	assert.deepEqual(days[0].cycles.map((c) => c.planned_start), ["2026-12-14 06:00:00", "2026-12-14 09:00:00"]);
	assert.equal(days[2].cycles[0].shift, "C");
	assert.deepEqual(cyclesByDay(null), []);
});

const laid = (r) => r.cycles * r.hours_per_cycle;

test("reconcile: h/cycle edited sets hours = cycles × h/cycle (the 3 × 3.33 case)", () => {
	const r = reconcile({ hours: 10, cycles: 3, hours_per_cycle: 3.33 }, "hours_per_cycle");
	assert.deepEqual(r, { hours: 9.99, cycles: 3, hours_per_cycle: 3.33 });
	assert.equal(r.hours, Math.round(laid(r) * 1e4) / 1e4);
});

test("reconcile: hours edited keeps cycles, h/cycle at 4 dp, laid within 0.001 h", () => {
	const r = reconcile({ hours: 10, cycles: 3, hours_per_cycle: 2 }, "hours");
	assert.deepEqual(r, { hours: 10, cycles: 3, hours_per_cycle: 3.3333 });
	assert.ok(Math.abs(laid(r) - r.hours) < 0.001);
});

test("reconcile: cycles edited keeps hours and re-cuts h/cycle", () => {
	assert.deepEqual(reconcile({ hours: 9, cycles: 2, hours_per_cycle: 3 }, "cycles"), { hours: 9, cycles: 2, hours_per_cycle: 4.5 });
	assert.deepEqual(reconcile({ hours: 9, cycles: 2.6, hours_per_cycle: 3 }, "cycles"), { hours: 9, cycles: 3, hours_per_cycle: 3 });
});

test("reconcile: hours on no cycles gets one cycle; no cycles or no hours means nothing laid", () => {
	assert.deepEqual(reconcile({ hours: 5, cycles: 0, hours_per_cycle: 0 }, "hours"), { hours: 5, cycles: 1, hours_per_cycle: 5 });
	assert.deepEqual(reconcile({ hours: 5, cycles: 0, hours_per_cycle: 2 }, "cycles"), { hours: 0, cycles: 0, hours_per_cycle: 0 });
	assert.deepEqual(reconcile({ hours: 0, cycles: 2, hours_per_cycle: 3 }, "hours"), { hours: 0, cycles: 0, hours_per_cycle: 0 });
	assert.deepEqual(reconcile({ hours: 6, cycles: 0, hours_per_cycle: 2 }, "hours_per_cycle"), { hours: 2, cycles: 1, hours_per_cycle: 2 });
});

test("reconcile: a blank edited field is not an edit", () => {
	assert.equal(reconcile({ hours: "", cycles: 3, hours_per_cycle: 3 }, "hours"), null);
	assert.equal(reconcile({ hours: 9, cycles: " ", hours_per_cycle: 3 }, "cycles"), null);
	assert.equal(reconcile({ hours: 9, cycles: 3, hours_per_cycle: "" }, "hours_per_cycle"), null);
});

test("savedLine adds the one-line run-sheet note after a save or approve", () => {
	assert.deepEqual(savedLine("WP-1 approved.", { today_updated: false, today_note: "" }), { msg: "WP-1 approved.", kind: "ok" });
	assert.deepEqual(savedLine("WP-1 approved.", null), { msg: "WP-1 approved.", kind: "ok" });
	assert.deepEqual(savedLine("WP-1 approved.", { today_updated: true, today_note: "Today's run sheet (2026-12-09) was rebuilt from this plan." }), {
		msg: "WP-1 approved. Today's run sheet (2026-12-09) was rebuilt from this plan.",
		kind: "ok",
	});
	/* the plan is saved but today's sheet is not: a warning, not an error */
	assert.deepEqual(savedLine("WP-1 saved.", { today_updated: false, today_note: "could not be updated" }), {
		msg: "WP-1 saved. could not be updated",
		kind: "warn",
	});
});

test("netMmText: a row from a week plan has no balance mm (stored 0) — a dash, not 0 mm", () => {
	assert.equal(netMmText({ week_plan: "IWP-1", net_mm: 0 }, (v) => String(v)), "—");
	assert.equal(netMmText({ net_mm: null }, (v) => String(v)), "—");
	assert.equal(netMmText({ net_mm: 12 }, (v) => String(v)), "12 mm");
	assert.equal(netMmText({ week_plan: "", net_mm: 0 }, (v) => String(v)), "0 mm");
});
