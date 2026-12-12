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

const r4 = (v) => Math.round(v * 1e4) / 1e4;
const NONE = { hours: 0, cycles: 0, hours_per_cycle: 0 };

/* Keep a shift row's hours, cycles and hours per cycle consistent after the
 * manager edits one of them (`changed`). The server lays cycles × h/cycle, so
 * that product is what "hours" must mean.
 *
 * Rounding: h/cycle is carried at 4 dp, the precision the server stores.
 *   - h/cycle edited: hours = cycles × h/cycle (4 dp), exact — 3 × 3.33 = 9.99.
 *   - hours or cycles edited: the hours typed stay; h/cycle = hours ÷ cycles at
 *     4 dp, so what is laid differs from hours by under 0.00005 h per cycle
 *     (10 h over 3 cycles lays 9.9999 h) — below anything the sheet shows.
 * Cycles are whole; hours on no cycles get one; no hours or no cycles is
 * nothing laid. A blank edited field is not an edit: returns null. */
export function reconcile(row, changed) {
	const raw = row ? row[changed] : "";
	if (raw == null || String(raw).trim() === "") return null;
	const v = Math.max(0, num(raw));
	let hours = Math.max(0, num(row.hours));
	let cycles = Math.max(0, Math.round(num(row.cycles)));
	let each = Math.max(0, num(row.hours_per_cycle));
	if (changed === "hours_per_cycle") {
		if (v <= 0) return { ...NONE };
		cycles = Math.max(1, cycles);
		return { hours: r4(cycles * v), cycles, hours_per_cycle: r4(v) };
	}
	if (changed === "hours") {
		if (v <= 0) return { ...NONE };
		cycles = Math.max(1, cycles);
		return { hours: r4(v), cycles, hours_per_cycle: r4(v / cycles) };
	}
	/* cycles */
	cycles = Math.round(v);
	if (cycles <= 0) return { ...NONE };
	if (hours <= 0) hours = cycles * each;
	if (hours <= 0) return { ...NONE };
	return { hours: r4(hours), cycles, hours_per_cycle: r4(hours / cycles) };
}

/* The status line after save_rows / approve: the action, then the server's
 * one-line note on today's run sheet (set when the plan's week holds today).
 * A note without today_updated means the sheet could not be rebuilt: warn. */
export function savedLine(msg, res) {
	const note = (res && res.today_note) || "";
	if (!note) return { msg, kind: "ok" };
	return { msg: `${msg} ${note}`, kind: res.today_updated ? "ok" : "warn" };
}

/* A run-sheet row's net mm. Rows placed from a week plan carry no balance figure
 * (net_mm is a Float stored as 0), so they show a dash rather than "0 mm". */
export function netMmText(r, fmt) {
	if (!r || r.week_plan || r.net_mm == null) return "—";
	return `${fmt(r.net_mm, 0)} mm`;
}
