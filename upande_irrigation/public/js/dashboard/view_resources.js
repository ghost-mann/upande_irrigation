/* Water & Energy — usage per pump on graph paper.
 *
 * Every figure comes from api.resources.fetch, already bucketed per day, week or
 * month. The main pump (river → reservoir) is read from Water Transfer; section
 * pumps from their water and electricity meter readings, whose units are spread
 * over the days since the previous reading (drawn faded). An empty period is a
 * gap, never zero, and the note under each chart names how many there are.
 *
 * Bars are amounts (m³, kWh); lines are rates (m³ per kWh). Two units never
 * share a y-axis: they get two charts on the same dates, one under the other.
 */

import { pagehead, kpi, statusStrip, icon } from "./shell.js";

const SECTION_COLORS = ["var(--ui-teal)", "var(--ui-clay)", "var(--ui-violet)", "var(--ui-ok)", "var(--ui-warn)", "var(--ui-cool)"];
const T = { water: "var(--ui-water)", elec: "var(--ui-elec)", pump: "var(--ui-pump)", ok: "var(--ui-ok)", hot: "var(--ui-hot)", ink: "var(--ink-3)" };
const UNIT_X = { day: "Date", week: "Week starting (Mon)", month: "Month" };
const PER = { day: "per day", week: "per week", month: "per month" };

export default {
	id: "resources",
	label: "Water & Energy",

	mount(el, ctx) {
		this.ctx = ctx;
		this.el = el;
		el.innerHTML = `
${pagehead(
	"Water & Energy",
	"Meters · pumping · efficiency",
	'<span id="r-meta"></span>',
	`<select class="select" id="r-pump" aria-label="Section pump"><option value="">All sections</option></select>
	 <button class="btn ghost" id="r-refresh" type="button">${icon("refresh")}Refresh</button>`
)}
<div class="status" id="r-status"></div>
<div class="kpi-grid stagger" id="r-kpis"></div>

<div class="card">
	<div class="card__head"><h3>${icon("resources")}Reservoir · main pump</h3><span class="meta" id="r-in-meta">river → reservoir · Water Transfer</span></div>
	<h4 class="r-gp-title">Water pumped in <small id="r-u-in-w"></small></h4><div id="r-in-w"></div>
	<h4 class="r-gp-title">Electricity <small id="r-u-in-e"></small></h4><div id="r-in-e"></div>
	<h4 class="r-gp-title">Efficiency <small>m³ per kWh · dashed line = median for the period</small></h4><div id="r-in-eff"></div>
	<p class="r-note" id="r-in-note"></p>
</div>

<div class="card">
	<div class="card__head"><h3>${icon("map")}Sections · section pumps</h3><span class="meta">faded bar = a reading spread over the days it covers · black tick = target</span></div>
	<div class="clegend" id="r-sec-legend"></div>
	<h4 class="r-gp-title">Water applied <small id="r-u-sw"></small></h4><div id="r-sec-w"></div>
	<h4 class="r-gp-title">Electricity <small id="r-u-se"></small></h4><div id="r-sec-e"></div>
	<h4 class="r-gp-title">Efficiency <small>m³ per kWh</small></h4><div id="r-sec-eff"></div>
	<p class="r-note" id="r-sec-note"></p>
</div>

<div class="card">
	<div class="card__head"><h3>${icon("drop")}Reservoir in vs out</h3><span class="meta">bars = pumped in · line = drawn by reservoir-fed sections</span></div>
	<div id="r-bal"></div>
	<p class="r-note" id="r-bal-note"></p>
</div>

<div class="row-2-eq">
	<div class="card">
		<div class="card__head"><h3>Reading coverage</h3><span class="meta">last reading per meter</span></div>
		<div class="tablewrap"><table class="table">
			<thead><tr><th>Meter</th><th>Last reading</th><th class="num">Days since</th><th class="num">In period</th></tr></thead>
			<tbody id="r-cov"></tbody>
		</table></div>
	</div>
	<div class="card">
		<div class="card__head"><h3>Flagged readings</h3><span class="meta">more than the pump's rating allows</span></div>
		<div class="tablewrap scroll"><table class="table">
			<thead><tr><th>Date</th><th>Pump</th><th>Record</th><th class="num">Units</th></tr></thead>
			<tbody id="r-flags"></tbody>
		</table></div>
	</div>
</div>

<div class="card">
	<div class="card__head"><h3>Transfers · main pump</h3><span class="meta" id="r-tr-count"></span></div>
	<div class="tablewrap scroll"><table class="table">
		<thead><tr><th>Date</th><th>Pump</th><th class="num">Start</th><th class="num">Stop</th><th class="num">Hours</th><th class="num">m³</th><th class="num">kWh</th><th class="num">m³/kWh</th><th>Flag</th></tr></thead>
		<tbody id="r-tr"></tbody>
	</table></div>
</div>

<div class="row-2-eq">
	<div class="card">
		<div class="card__head"><h3>Water meter readings</h3><span class="meta" id="r-wm-count"></span></div>
		<div class="tablewrap scroll"><table class="table">
			<thead><tr><th>Date</th><th>Pump</th><th class="num">Prev</th><th class="num">New</th><th class="num">×</th><th class="num">m³</th></tr></thead>
			<tbody id="r-wm"></tbody>
		</table></div>
	</div>
	<div class="card">
		<div class="card__head"><h3>Electricity meter readings</h3><span class="meta" id="r-em-count"></span></div>
		<div class="tablewrap scroll"><table class="table">
			<thead><tr><th>Date</th><th>Pump</th><th class="num">Prev</th><th class="num">New</th><th class="num">×</th><th class="num">kWh</th></tr></thead>
			<tbody id="r-em"></tbody>
		</table></div>
	</div>
</div>`;

		el.querySelector("#r-refresh").addEventListener("click", () => this.refresh());
		el.querySelector("#r-pump").addEventListener("change", () => this.refresh());
		this.unsubscribe = ctx.onFilterChange(() => {});
	},

	async refresh() {
		const { api, filters } = this.ctx;
		const status = this.el.querySelector("#r-status");
		statusStrip(status, "");
		const pump = this.el.querySelector("#r-pump").value;
		let data;
		try {
			({ data } = await api.get("upande_irrigation.api.resources.fetch", { days: filters.days, from_date: filters.from, to_date: filters.to, farm: filters.farm, pump }));
		} catch (err) {
			statusStrip(status, `Could not load water and energy data: ${err.message}`);
			return;
		}
		if (!data) return;
		this.data = data;
		const m = data.meta;
		this.populatePumps(data.pumps || []);
		const eb = this.el.querySelector("[data-eyebrow]");
		if (eb) eb.textContent = m.farm || "All farms";
		this.el.querySelector("#r-meta").textContent = `${m.start_date} → ${m.end_date} · one slot ${PER[m.granularity].replace("per ", "= 1 ")}`;
		this.renderKpis(data);
		this.renderIntake(data);
		this.renderSections(data);
		this.renderBalance(data);
		this.renderTables(data);
	},

	populatePumps(pumps) {
		const { charts } = this.ctx;
		const sel = this.el.querySelector("#r-pump");
		const list = pumps.filter((p) => p.role !== "Reservoir intake" && p.active);
		const key = list.map((p) => p.name).join("|");
		if (sel.dataset.built === key) return;
		sel.dataset.built = key;
		const cur = sel.value;
		sel.innerHTML = '<option value="">All sections</option>' + list.map((p) => `<option value="${charts.esc(p.name)}">${charts.esc(p.short)} — ${charts.esc(p.label)}</option>`).join("");
		if (cur && list.some((p) => p.name === cur)) sel.value = cur;
	},

	/* Plain figures for the period: no sparklines, the charts below carry the shape. */
	renderKpis(data) {
		const t = data.totals || {};
		const n = (v, dec = 0) => (v == null ? null : Number(v).toLocaleString("en-US", { maximumFractionDigits: dec }));
		this.el.querySelector("#r-kpis").innerHTML =
			kpi(T.pump, "Pumped into reservoir", n(t.inflow_m3), "m³", `${n(t.intake_hours, 1) || 0} pump hours`) +
			kpi(T.elec, "Main pump electricity", n(t.intake_kwh), "kWh", "Water Transfer meter") +
			kpi(T.ok, "Main pump efficiency", n(t.intake_eff, 2), "m³/kWh", "water per kWh") +
			kpi(T.water, "Water to sections", n(t.section_m3), "m³", "section water meters") +
			kpi(T.elec, "Section electricity", n(t.section_kwh), "kWh", "section electricity meters") +
			kpi(t.flagged ? T.hot : T.ink, "Flagged readings", String(t.flagged || 0), "", "above pump rating");
	},

	paper(sel, opts) {
		const m = this.data.meta;
		this.ctx.charts.graphPaper(this.el.querySelector(sel), {
			labels: m.labels,
			xTitle: UNIT_X[m.granularity],
			W: 1200,
			H: 250,
			empty: "No records in this period.",
			...opts,
		});
	},

	gapNote(series, what) {
		const m = this.data.meta;
		const slot = { day: "day", week: "week", month: "month" }[m.granularity];
		const gaps = series.filter((v) => v == null).length;
		if (!gaps || gaps === series.length) return "";
		return `${gaps} of ${series.length} ${slot}s have no ${what} — shown as a gap, not zero.`;
	},

	renderIntake(data) {
		const i = data.intake;
		const per = PER[data.meta.granularity];
		this.el.querySelector("#r-u-in-w").textContent = `m³ ${per}`;
		this.el.querySelector("#r-u-in-e").textContent = `kWh ${per}`;
		this.paper("#r-in-w", { bars: { label: "Pumped in", color: T.pump, values: i.water, tips: i.hours.map((h) => (h ? `${h} pump hours` : "")) }, unit: "m³", dec: 0, yTitle: "m³" });
		this.paper("#r-in-e", { bars: { label: "Electricity", color: T.elec, values: i.elec }, unit: "kWh", dec: 0, yTitle: "kWh" });
		this.paper("#r-in-eff", {
			lines: [{ label: "m³ per kWh", color: T.ok, values: i.eff }],
			refs: i.eff_median != null ? [{ value: i.eff_median, label: `median ${i.eff_median}`, color: "var(--ink-4)" }] : [],
			unit: "m³/kWh", dec: 2, yTitle: "m³ per kWh",
		});
		const pumps = i.pumps.length ? i.pumps.join(", ") : "no main pump profile yet";
		this.el.querySelector("#r-in-meta").textContent = pumps;
		this.el.querySelector("#r-in-note").textContent = this.gapNote(i.water, "transfer");
	},

	renderSections(data) {
		const { charts } = this.ctx;
		const per = PER[data.meta.granularity];
		const secs = data.sections || [];
		const color = (s, k) => (s.key === "Unassigned" ? "var(--ink-4)" : SECTION_COLORS[k % SECTION_COLORS.length]);
		this.el.querySelector("#r-u-sw").textContent = `m³ ${per}`;
		this.el.querySelector("#r-u-se").textContent = `kWh ${per}`;
		this.el.querySelector("#r-sec-legend").innerHTML = secs
			.map((s, k) => `<span title="${charts.esc(s.pump || "readings with no pump")}"><i style="background:${color(s, k)}"></i>${charts.esc(s.label)}${s.source === "River direct" ? " · river" : ""}</span>`)
			.join("");
		const groups = (field, spread, target) =>
			secs.map((s, k) => ({ label: s.label, color: color(s, k), values: s[field], faded: s[spread], targets: s[target] || undefined }));
		this.paper("#r-sec-w", { groups: groups("water", "water_spread", "water_target"), unit: "m³", dec: 0, yTitle: "m³", empty: "No water meter readings in this period." });
		this.paper("#r-sec-e", { groups: groups("elec", "elec_spread", "elec_target"), unit: "kWh", dec: 0, yTitle: "kWh", empty: "No electricity meter readings in this period." });
		this.paper("#r-sec-eff", {
			lines: secs.map((s, k) => ({ label: s.label, color: color(s, k), values: s.eff })),
			unit: "m³/kWh", dec: 2, yTitle: "m³ per kWh", empty: "Needs water and electricity readings on the same pump.",
		});
		const unassigned = secs.find((s) => s.key === "Unassigned");
		const notes = [];
		if (!secs.length) notes.push("No section pumps on this farm yet — add them in Irrigation Pump Profile.");
		if (unassigned) notes.push("Unassigned = older readings with no pump and no section pump to match them to.");
		if (secs.length && !secs.some((s) => s.water_target)) notes.push("Target ticks appear once a pump has a weekly water or energy budget.");
		this.el.querySelector("#r-sec-note").textContent = notes.join(" ");
	},

	renderBalance(data) {
		const b = data.balance;
		this.paper("#r-bal", {
			bars: { label: "Pumped in", color: T.pump, values: b.inflow },
			lines: [{ label: "Drawn by sections", color: T.water, values: b.draw }],
			unit: "m³", dec: 0, yTitle: "m³",
		});
		const ex = b.excluded.length ? `${b.excluded.join(", ")} pump${b.excluded.length === 1 ? "s" : ""} straight from the river, so ${b.excluded.length === 1 ? "it is" : "they are"} not counted as drawn from the reservoir. ` : "";
		this.el.querySelector("#r-bal-note").textContent = `${ex}The reservoir level itself is not recorded.`;
	},

	renderTables(data) {
		const { charts } = this.ctx;
		const e = charts.esc;
		const n = (v, dec = 0) => (v == null || v === "" ? "—" : Number(v).toLocaleString("en-US", { maximumFractionDigits: dec }));
		const hh = (h) => {
			if (h == null || h === "") return "—";
			const mins = Math.round(Number(h) * 60);
			return `${String(Math.floor(mins / 60) % 24).padStart(2, "0")}:${String(mins % 60).padStart(2, "0")}`;
		};
		const flag = (f) => (f ? `<span class="sev hot">${e(f)}</span>` : "");
		const link = (dt, name, text) => `<a href="/app/${dt.toLowerCase().replace(/ /g, "-")}/${encodeURIComponent(name)}" target="_blank" rel="noopener">${text}</a>`;

		this.el.querySelector("#r-cov").innerHTML = (data.coverage || []).length
			? data.coverage
					.map((c) => `<tr><td>${e(c.label)}</td><td>${c.last ? charts.fmtDate(c.last) : "never"}</td><td class="num"${c.days_since > 7 ? ' style="color:var(--sev-high)"' : ""}>${c.days_since ?? "—"}</td><td class="num">${c.count}</td></tr>`)
					.join("")
			: '<tr><td colspan="4"><div class="empty small">No pumps on this farm yet — add them in Irrigation Pump Profile.</div></td></tr>';

		this.el.querySelector("#r-flags").innerHTML = (data.flagged || []).length
			? data.flagged
					.map((f) => `<tr><td>${charts.fmtDate(f.date)}</td><td>${e(f.pump || "—")}</td><td>${link(f.doctype, f.name, e(f.doctype))}</td><td class="num"><b>${n(f.units)}</b> ${e(f.unit)}</td></tr>`)
					.join("")
			: '<tr><td colspan="4"><div class="empty small">Nothing flagged in this period.</div></td></tr>';

		const tr = data.tables.transfers || [];
		this.el.querySelector("#r-tr-count").textContent = `${tr.length} in period`;
		this.el.querySelector("#r-tr").innerHTML = tr.length
			? tr
					.map((r) => `<tr><td>${link(r.source, r.name, charts.fmtDate(r.date))}</td><td>${e(r.pump || (r.source === "Water Transfer" ? "—" : r.source))}</td><td class="num">${hh(r.start)}</td><td class="num">${hh(r.stop)}</td><td class="num">${n(r.hours, 2)}</td><td class="num"><b style="color:${T.pump}">${n(r.water)}</b></td><td class="num">${n(r.elec, 1)}</td><td class="num">${r.water && r.elec ? n(r.water / r.elec, 2) : "—"}</td><td>${flag(r.flag)}</td></tr>`)
					.join("")
			: '<tr><td colspan="9"><div class="empty small">No transfers in this period.</div></td></tr>';

		for (const [key, body, count, unitColor, dec] of [
			["water", "#r-wm", "#r-wm-count", T.water, 1],
			["elec", "#r-em", "#r-em-count", T.elec, 1],
		]) {
			const rows = data.tables[key] || [];
			const dt = key === "water" ? "Water Meter Reading" : "Electricity Meter Reading";
			this.el.querySelector(count).textContent = `${rows.length} in period`;
			this.el.querySelector(body).innerHTML = rows.length
				? rows
						.map((r) => `<tr><td>${link(dt, r.name, charts.fmtDate(r.date))}</td><td>${e(r.pump || "—")}</td><td class="num">${n(r.previous, 2)}</td><td class="num">${n(r.new, 2)}</td><td class="num">${n(r.factor || 1, 3)}</td><td class="num"><b style="color:${unitColor}">${n(r.units, dec)}</b> ${flag(r.flag)}</td></tr>`)
						.join("")
				: '<tr><td colspan="6"><div class="empty small">No readings in this period.</div></td></tr>';
		}
	},

	unmount() {
		if (this.unsubscribe) this.unsubscribe();
	},
};
