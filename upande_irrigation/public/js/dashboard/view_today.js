/* Today — the home screen. What needs a decision, and what still needs recording.
 *
 * Plain tables, every row actionable. Data: api.today.fetch (one call). Entering
 * data always opens the existing doctype form (pre-filled) or the view that owns
 * the entry, so nothing here duplicates a form.
 */

import { pagehead, kpi, statusStrip, icon } from "./shell.js";

const SHOW_FIRST = 20;
const STATE_TONE = { Due: "hi", Soon: "mo", OK: "lo" };

export function newDocUrl(doctype, values) {
	const slug = doctype.toLowerCase().replace(/ /g, "-");
	const qs = new URLSearchParams(values || {}).toString();
	return `/app/${slug}/new${qs ? `?${qs}` : ""}`;
}

export function sectionLabel(name) {
	const base = String(name || "").replace(/ - [A-Z]{2}$/, "").replace("_SECTION", "").trim();
	return base.endsWith("HA") ? `${base.slice(0, -2)} ha` : base || "—";
}

export default {
	id: "today",
	label: "Today",
	pollMs: 120000,

	mount(el, ctx) {
		this.ctx = ctx;
		this.el = el;
		this.show = "all";
		this.expanded = false;
		el.innerHTML = `
${pagehead("Today", "Upande Irrigation", '<span id="td-sub">Loading…</span>',
	`<button class="btn ghost" id="td-refresh" type="button">${icon("refresh")}Refresh</button>`)}
<div class="status" id="td-status"></div>
<div class="kpi-grid" id="td-kpis"></div>

<div class="card">
	<div class="card__head">
		<h3>${icon("planner")}Blocks by water deficit</h3>
		<span class="meta">deficit = water the crop has used since it was last wetted · allowance = how much it may use before irrigating (RAW)</span>
	</div>
	<div class="pillgroup" id="td-filter" style="margin-bottom:10px">
		<button type="button" data-show="all" class="on">All</button>
		<button type="button" data-show="Due">Due now</button>
		<button type="button" data-show="Soon">Due soon</button>
	</div>
	<div id="td-due"><div class="skel skel-card" style="height:200px"></div></div>
</div>

<div class="row-2-eq">
	<div class="card">
		<div class="card__head"><h3>${icon("alert")}Needs recording</h3><span class="meta">not recorded today, or silent for more than a day</span></div>
		<div id="td-rec"></div>
	</div>
	<div class="card">
		<div class="card__head"><h3>${icon("weather")}Today's weather</h3><a class="meta" href="#weather">Weather →</a></div>
		<div id="td-weather"></div>
		<div class="card__head" style="margin-top:14px"><h3>${icon("drop")}Water in vs used</h3><a class="meta" href="#water">Water in vs used →</a></div>
		<div id="td-water"></div>
	</div>
</div>`;
		el.querySelector("#td-refresh").addEventListener("click", () => this.refresh());
		el.querySelector("#td-filter").addEventListener("click", (e) => {
			const b = e.target.closest("button[data-show]");
			if (!b) return;
			this.show = b.dataset.show;
			this.expanded = false;
			el.querySelectorAll("#td-filter button").forEach((x) => x.classList.toggle("on", x === b));
			this.renderDue();
		});
	},

	async refresh() {
		const { api, charts, filters } = this.ctx;
		const status = this.el.querySelector("#td-status");
		statusStrip(status, "");
		let data;
		try {
			({ data } = await api.get("upande_irrigation.api.today.fetch", { farm: filters.farm }));
		} catch (err) {
			statusStrip(status, `Could not load today: ${err.message}`);
			return;
		}
		if (!data) return;
		this.data = data;
		const n = data.numbers;
		const fmt = charts.fmtNum;

		this.el.querySelector("#td-sub").textContent =
			`${charts.fmtDate(data.date)} · ${data.farms.join(", ") || "no irrigation farms"} · ${n.blocks} blocks`;

		const w = data.water;
		const rec = data.weather.filter((x) => x.recorded);
		const et = rec.length ? rec.map((x) => `${fmt(x.et_pan)} mm`).join(" / ") : null;
		const rain = rec.length ? rec.map((x) => `${fmt(x.rainfall_mm)} mm`).join(" / ") : "";
		this.el.querySelector("#td-kpis").innerHTML = [
			kpi("var(--ui-hot)", "Due to irrigate", String(n.due_now), "blocks", `${n.due_soon} more due soon`),
			kpi("var(--ui-rain)", "Pan evaporation today", et, "", et ? `rain ${rain}` : "today's weather not recorded"),
			kpi("var(--ui-ok)", "Used ÷ intake, 7 days", w && w.ratio != null ? `${Math.round(w.ratio * 100)}%` : null, "",
				w ? `${fmt(w.used_m3)} m³ used of ${fmt(w.intake_m3)} m³ in` : "no meter data"),
			kpi("var(--ui-clay)", "Blocks with a soil reading", `${n.soil_fresh}`, `of ${n.blocks}`, "read in the last 3 days"),
		].join("");

		this.renderDue();
		this.renderRecording();
		this.renderSide();
	},

	renderDue() {
		const { charts } = this.ctx;
		const host = this.el.querySelector("#td-due");
		if (!this.data) return;
		const all = this.data.due.filter((d) => this.show === "all" || d.state === this.show);
		if (!all.length) {
			host.innerHTML = `<div class="empty">${this.show === "all" ? "No blocks have a water balance yet — check Block Profiles and today's weather." : "No blocks in this group."}</div>`;
			return;
		}
		const rows = this.expanded ? all : all.slice(0, SHOW_FIRST);
		const n = (v) => (v == null ? "—" : charts.fmtNum(v));
		const soil = (d) =>
			d.soil_30 == null
				? '<span class="list__meta">blank</span>'
				: `${n(d.soil_30)} cb <span class="list__meta">${charts.esc(charts.fmtDate(d.soil_date))} · ${charts.esc(d.soil_source)}</span>`;
		const dueIn = (d) =>
			d.state === "Due" ? "now" : d.days_to_due == null ? "> 7 days" : d.days_to_due === 0 ? "today" : `${d.days_to_due} d`;
		host.innerHTML = `<div class="tablewrap"><table class="table">
	<thead><tr><th>Block</th><th>Section</th><th>Status</th><th class="num">Deficit mm</th><th class="num">Allowance mm</th><th class="num">% used</th><th>Due in</th><th>Soil 30 cm</th><th>Last irrigated</th><th>Today's run sheet</th><th></th></tr></thead>
	<tbody>${rows
		.map(
			(d) => `<tr>
	<td><b>${charts.esc(d.label)}</b>${d.weather_estimated ? ' <span class="list__meta" title="Weather missing; the balance estimated it">est.</span>' : ""}</td>
	<td>${charts.esc(sectionLabel(d.section))}</td>
	<td><span class="sev ${STATE_TONE[d.state]}">${d.state}</span></td>
	<td class="num">${n(d.deficit_mm)}</td>
	<td class="num">${n(d.raw_mm)}</td>
	<td class="num">${d.pct_of_raw}%</td>
	<td>${dueIn(d)}</td>
	<td>${soil(d)}</td>
	<td>${d.last_irrigated ? charts.esc(charts.fmtDate(d.last_irrigated)) : '<span class="list__meta">none recorded</span>'}</td>
	<td>${d.run_today ? charts.esc(d.run_today) : '<span class="list__meta">not on today\'s sheet</span>'}</td>
	<td style="white-space:nowrap"><a class="btn ghost small" href="#planner">Plan</a> <a class="btn ghost small" href="#soil?block=${encodeURIComponent(d.block)}">Soil</a></td>
</tr>`
		)
		.join("")}</tbody></table></div>
${all.length > SHOW_FIRST ? `<button class="btn ghost small" type="button" id="td-more" style="margin-top:8px">${this.expanded ? "Show first " + SHOW_FIRST : `Show all ${all.length}`}</button>` : ""}`;
		const more = host.querySelector("#td-more");
		if (more)
			more.addEventListener("click", () => {
				this.expanded = !this.expanded;
				this.renderDue();
			});
	},

	renderRecording() {
		const { charts } = this.ctx;
		const host = this.el.querySelector("#td-rec");
		const rows = this.data.recording;
		if (!rows.length) {
			host.innerHTML = '<div class="empty">Everything is recorded.</div>';
			return;
		}
		const action = (r) => {
			if (r.doctype === "Weather Reading") return '<a class="btn small" href="#weather">Enter</a>';
			if (r.block) return `<a class="btn ghost small" href="#soil?block=${encodeURIComponent(r.block)}">Check</a>`;
			if (r.doctype) return `<a class="btn small" href="${newDocUrl(r.doctype, r.new)}" target="_blank" rel="noopener">Enter</a>`;
			return "";
		};
		host.innerHTML = `<div class="tablewrap"><table class="table">
	<thead><tr><th>What</th><th>Last recorded</th><th class="num">Days</th><th></th></tr></thead>
	<tbody>${rows
		.map(
			(r) => `<tr><td>${charts.esc(r.what)}</td><td>${r.last ? charts.esc(charts.fmtDate(r.last)) : '<span class="list__meta">never</span>'}</td><td class="num">${r.days_since == null ? "—" : r.days_since}</td><td>${action(r)}</td></tr>`
		)
		.join("")}</tbody></table></div>`;
	},

	renderSide() {
		const { charts } = this.ctx;
		const n = (v) => (v == null ? "—" : charts.fmtNum(v));
		this.el.querySelector("#td-weather").innerHTML = `<div class="tablewrap"><table class="table">
	<thead><tr><th>Farm</th><th class="num">Rain mm</th><th class="num">Pan ET mm</th><th class="num">Crop ET mm</th><th class="num">Min / max °C</th></tr></thead>
	<tbody>${this.data.weather
		.map((w) =>
			w.recorded
				? `<tr><td>${charts.esc(w.farm)}</td><td class="num">${n(w.rainfall_mm)}</td><td class="num">${n(w.et_pan)}</td><td class="num">${n(w.et_crop)}</td><td class="num">${n(w.minimum_temperature)} / ${n(w.maximum_temperature)}</td></tr>`
				: `<tr><td>${charts.esc(w.farm)}</td><td colspan="3"><span class="list__meta">not recorded</span></td><td class="num"><a class="btn small" href="#weather">Enter</a></td></tr>`
		)
		.join("")}</tbody></table></div>`;
		const w = this.data.water;
		this.el.querySelector("#td-water").innerHTML = w
			? `<div class="tablewrap"><table class="table"><tbody>
	<tr><td>Intake (Water Transfer), ${charts.esc(charts.fmtDate(w.from))} – ${charts.esc(charts.fmtDate(w.to))}</td><td class="num">${n(w.intake_m3)} m³</td></tr>
	<tr><td>Used (section water meters)</td><td class="num">${n(w.used_m3)} m³</td></tr>
	<tr><td><b>Used ÷ intake</b></td><td class="num"><b>${w.ratio == null ? "—" : Math.round(w.ratio * 100) + "%"}</b></td></tr>
</tbody></table></div>`
			: '<div class="empty">No meter data.</div>';
	},

	unmount() {},
};
