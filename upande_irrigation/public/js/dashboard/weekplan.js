/* Pure helpers for the Week plan view (view_weekplan.js).
 *
 * Imports nothing and touches no browser global, so node --test can load it
 * (tests/js/weekplan.test.mjs).
 */

const num = (v) => {
	const n = Number(v);
	return Number.isFinite(n) ? n : 0;
};

/* Sum of the rows' hours and cycles: what the plan asks of the week. */
export function rowTotals(rows) {
	let hours = 0;
	let cycles = 0;
	(rows || []).forEach((r) => {
		hours += num(r && r.hours);
		cycles += Math.round(num(r && r.cycles));
	});
	return { hours: Math.round(hours * 1e4) / 1e4, cycles };
}

/* Planned as a whole percentage of capacity, as the capacity bar shows it. */
export function capacityPct(planned, capacity) {
	const c = num(capacity);
	return c > 0 ? Math.round((100 * num(planned)) / c) : null;
}

/* Planned hours against lanes × window hours: "ok" under 90 %, "tight" from
 * 90 % up to capacity, "over" past it. The 90 % is the rounded figure the bar
 * prints (151 of 168 h shows "90 %" and so reads tight). No capacity at all
 * with hours planned is "over" — nothing can be placed. */
export function capacityState(planned, capacity) {
	const p = num(planned);
	const c = num(capacity);
	if (p > c + 1e-9) return "over";
	if (c > 0 && capacityPct(p, c) >= 90) return "tight";
	return "ok";
}

function ymd(d) {
	return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/* The week the manager most likely wants: Mon–Wed is still reviewing this
 * week; from Thursday the coming week is the one to approve. */
export function defaultWeekStart(today = new Date()) {
	const d = new Date(today.getFullYear(), today.getMonth(), today.getDate());
	const dow = (d.getDay() + 6) % 7; /* Mon 0 … Sun 6 */
	d.setDate(d.getDate() - dow + (dow >= 3 ? 7 : 0));
	return ymd(d);
}

/* Any date → the Monday of its week, as YYYY-MM-DD (local). */
export function mondayOf(value) {
	const d = new Date(`${String(value).slice(0, 10)}T00:00:00`);
	if (isNaN(d)) return "";
	d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
	return ymd(d);
}

/* Preview cycles grouped by day, in time order; cycles with no start (Not
 * placed) form a last group with date "". */
export function cyclesByDay(cycles) {
	const groups = new Map();
	[...(cycles || [])]
		.sort((a, b) => {
			/* no start sorts last; plain code-unit order, not locale collation */
			const x = a.planned_start ? String(a.planned_start) : "\uffff";
			const y = b.planned_start ? String(b.planned_start) : "\uffff";
			return x < y ? -1 : x > y ? 1 : num(a.lane) - num(b.lane);
		})
		.forEach((c) => {
			const date = c.planned_start ? String(c.planned_start).slice(0, 10) : "";
			if (!groups.has(date)) groups.set(date, []);
			groups.get(date).push(c);
		});
	return [...groups.entries()].map(([date, list]) => ({ date, cycles: list }));
}
