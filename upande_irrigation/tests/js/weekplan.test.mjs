import { test } from "node:test";
import assert from "node:assert/strict";
import { rowTotals, capacityState, defaultWeekStart, cyclesByDay } from "../../public/js/dashboard/weekplan.js";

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
