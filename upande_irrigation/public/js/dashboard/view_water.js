/* Water in vs used — tables over api.resources.fetch (the same call the charts use).
 *
 * Intake = Water Transfer on each farm's main (reservoir intake) pump. Used = the
 * section pumps' water meters, spread over the days each reading covers. The ratio
 * is used ÷ intake per period. Every meter is a Pump Profile, so a meter added
 * later appears in the meter table with no code change.
 */

import { pagehead, statusStrip, icon } from "./shell.js";
import { newDocUrl } from "./view_today.js";

export default {
	id: "water",
	label: "Water in vs used",
	pollMs: 0,

	mount(el, ctx) {
		this.ctx = ctx;
		this.el = el;
		el.innerHTML = `
${pagehead("Water in vs used", "Meters", '<span id="wa-sub">Loading…</span>',
	`<a class="btn ghost" href="${newDocUrl("Water Transfer")}" target="_blank" rel="noopener">+ Intake transfer</a>
	 <a class="btn ghost" href="${newDocUrl("Water Meter Reading")}" target="_blank" rel="noopener">+ Water meter</a>
	 <a class="btn ghost" href="${newDocUrl("Electricity Meter Reading")}" target="_blank" rel="noopener">+ Electricity meter</a>`)}
<div class="status" id="wa-status"></div>
<div class="card">
	<div class="card__head"><h3>${icon("trend")}Intake vs used</h3><span class="meta">m³ per <span data-gran>period</span> · a gap is a period with no record, not zero</span></div>
	<div id="wa-c-flow"></div>
</div>
<div class="row-2-eq">
	<div class="card">
		<div class="card__head"><h3>${icon("target")}Used ÷ intake</h3><span class="meta">% per <span data-gran>period</span> · above 100 % = sections drew more than was pumped in</span></div>
		<div id="wa-c-ratio"></div>
	</div>
	<div class="card">
		<div class="card__head"><h3>${icon("zap")}Electricity</h3><span class="meta">kWh per <span data-gran>period</span></span></div>
		<div id="wa-c-kwh"></div>
	</div>
</div>
<div class="card">
	<div class="card__head"><h3>${icon("resources")}Water by meter</h3><span class="meta">m³ over the whole period, one bar per pump</span></div>
	<div id="wa-c-meters"></div>
</div>
<div class="card">
	<div class="card__head"><h3>${icon("drop")}Intake vs used by period</h3><span class="meta">period follows the sidebar dates · used ÷ intake over 100 % means sections drew more than was pumped in (stored water, or a missing transfer)</span></div>
	<div id="wa-periods"></div>
</div>
<div class="card">
	<div class="card__head"><h3>${icon("resources")}Meters</h3><span class="meta">one row per pump profile · add a meter by adding an Irrigation Pump Profile with its meter factors</span></div>
	<div id="wa-meters"></div>
</div>
<div class="card">
	<div class="card__head"><h3>${icon("alert")}Readings to check</h3><span class="meta">flagged on save (above pump capacity, meter went backwards…)</span></div>
	<div id="wa-flags"></div>
</div>
<p class="list__meta"><a href="#resources">Charts of the same data →</a></p>`;
	},

	async refresh() {
		const { api, filters, charts } = this.ctx;
		const status = this.el.querySelector("#wa-status");
		statusStrip(status, "");
		let d;
		try {
			({ data: d } = await api.get("upande_irrigation.api.resources.fetch", {
				days: filters.days, from_date: filters.from, to_date: filters.to, farm: filters.farm,
			}));
		} catch (err) {
			statusStrip(status, `Could not load meters: ${err.message}`);
			return;
		}
		const n = (v) => (v == null ? "—" : charts.fmtNum(v));
		/* With no section meter read in the period, "used" is unknown, not zero. */
		const metered = d.sections.some((x) => (x.water || []).some((v) => v != null));
		const pct = (a, b) => (a == null || !b || (!a && !metered) ? "—" : `${Math.round((100 * a) / b)}%`);
		const t = d.totals;
		this.el.querySelector("#wa-sub").textContent =
			`${charts.fmtDate(d.meta.start_date)} – ${charts.fmtDate(d.meta.end_date)} · per ${d.meta.granularity} · in ${n(t.inflow_m3)} m³ · used ${n(t.section_m3)} m³ · used ÷ intake ${pct(t.section_m3, t.inflow_m3)}`;

		/* periods */
		const used = d.meta.labels.map((_, i) => {
			const vals = d.sections.map((s) => s.water[i]).filter((v) => v != null);
			return vals.length ? vals.reduce((a, b) => a + b, 0) : null;
		});
		const sElec = d.meta.labels.map((_, i) => {
			const vals = d.sections.map((s) => s.elec[i]).filter((v) => v != null);
			return vals.length ? vals.reduce((a, b) => a + b, 0) : null;
		});
		const rows = d.meta.labels.map((label, i) => ({
			label, intake: d.intake.water[i], used: used[i], draw: d.balance.draw[i],
			ie: d.intake.elec[i], se: sElec[i], hours: d.intake.hours[i],
		}));
		this.charts(d, rows, pct);
		this.el.querySelector("#wa-periods").innerHTML = `<div class="tablewrap scroll"><table class="table">
	<thead><tr><th>Period</th><th class="num">Intake m³</th><th class="num">Used m³ (all sections)</th><th class="num">Drawn from reservoir m³</th><th class="num">Used ÷ intake</th><th class="num">Intake pump h</th><th class="num">Intake kWh</th><th class="num">Intake m³/kWh</th><th class="num">Section kWh</th></tr></thead>
	<tbody>${rows
		.slice()
		.reverse()
		.map(
			(r) => `<tr><td>${charts.esc(r.label)}</td><td class="num">${n(r.intake)}</td><td class="num">${n(r.used)}</td><td class="num">${n(r.draw)}</td><td class="num"><b>${pct(r.used, r.intake)}</b></td><td class="num">${n(r.hours)}</td><td class="num">${n(r.ie)}</td><td class="num">${r.intake && r.ie ? charts.fmtNum(r.intake / r.ie) : "—"}</td><td class="num">${n(r.se)}</td></tr>`
		)
		.join("")}
	<tr><td><b>Total</b></td><td class="num"><b>${n(t.inflow_m3)}</b></td><td class="num"><b>${n(t.section_m3)}</b></td><td class="num"></td><td class="num"><b>${pct(t.section_m3, t.inflow_m3)}</b></td><td class="num">${n(t.intake_hours)}</td><td class="num">${n(t.intake_kwh)}</td><td class="num">${n(t.intake_eff)}</td><td class="num">${n(t.section_kwh)}</td></tr>
	</tbody></table></div>${d.balance.excluded && d.balance.excluded.length ? `<p class="list__meta">Fed straight from the river, so not in "drawn from reservoir": ${charts.esc(d.balance.excluded.join(", "))}.</p>` : ""}`;

		/* meters */
		/* Keyed by pump profile name: two farms' main pumps can share a label. */
		const cov = {};
		(d.coverage || []).forEach((c) => (cov[`${c.pump}|${c.doctype}`] = c));
		const secByKey = {};
		d.sections.forEach((s) => (secByKey[s.key] = s));
		const tr = d.tables.transfers || [];
		const farms = new Set(d.pumps.map((p) => p.farm));
		const meterRows = d.pumps.map((p) => {
			const intake = p.role === "Reservoir intake";
			const s = secByKey[p.name];
			const mine = tr.filter((x) => x.pump_name === p.name || (!x.pump_name && x.farm === p.farm));
			const m3 = intake ? mine.reduce((a, x) => a + (x.water || 0), 0) : s ? s.water_total : null;
			const kwh = intake ? mine.reduce((a, x) => a + (x.elec || 0), 0) : s ? s.elec_total : null;
			const lastW = cov[`${p.name}|${intake ? "Water Transfer" : "Water Meter Reading"}`];
			const lastE = intake ? null : cov[`${p.name}|Electricity Meter Reading`];
			const enter = intake
				? `<a class="btn small" href="${newDocUrl("Water Transfer", { pump: p.name })}" target="_blank" rel="noopener">Enter transfer</a>`
				: `<a class="btn small" href="${newDocUrl("Water Meter Reading", { pump: p.name, irrigation_section: p.section || "" })}" target="_blank" rel="noopener">Water</a> <a class="btn ghost small" href="${newDocUrl("Electricity Meter Reading", { pump: p.name, irrigation_section: p.section || "" })}" target="_blank" rel="noopener">Electricity</a>`;
			const last = (c) => (!c ? "—" : c.last ? `${charts.esc(charts.fmtDate(c.last))} <span class="list__meta">${c.days_since} d</span>` : '<span class="list__meta">never</span>');
			return `<tr${p.active ? "" : ' style="opacity:.55"'}>
	<td><b>${charts.esc(p.label)}</b>${farms.size > 1 ? ` <span class="list__meta">${charts.esc(p.farm || "")}</span>` : ""}${p.active ? "" : ' <span class="list__meta">inactive</span>'}</td>
	<td>${intake ? "Intake (river → reservoir)" : `Section · ${charts.esc(p.source || "Reservoir")}`}</td>
	<td class="num">×${n(p.water_factor || 1)} / ×${n(p.elec_factor || 1)}</td>
	<td class="num">${n(m3)}</td><td class="num">${n(kwh)}</td>
	<td class="num">${m3 && kwh ? charts.fmtNum(m3 / kwh) : "—"}</td>
	<td>${last(lastW)}</td><td>${intake ? '<span class="list__meta">on the transfer</span>' : last(lastE)}</td>
	<td style="white-space:nowrap">${enter} <a class="btn ghost small" href="/app/irrigation-pump-profile/${encodeURIComponent(p.name)}" target="_blank" rel="noopener">Profile</a></td>
</tr>`;
		});
		this.el.querySelector("#wa-meters").innerHTML = d.pumps.length
			? `<div class="tablewrap"><table class="table">
	<thead><tr><th>Pump</th><th>Role</th><th class="num">Factor water / elec</th><th class="num">m³</th><th class="num">kWh</th><th class="num">m³/kWh</th><th>Last water reading</th><th>Last electricity reading</th><th></th></tr></thead>
	<tbody>${meterRows.join("")}</tbody></table></div>`
			: `<div class="empty">No pump profiles. <a href="${newDocUrl("Irrigation Pump Profile")}" target="_blank" rel="noopener">Add one</a> for each meter.</div>`;

		/* flags */
		const f = d.flagged || [];
		this.el.querySelector("#wa-flags").innerHTML = f.length
			? `<div class="tablewrap"><table class="table"><thead><tr><th>Date</th><th>Record</th><th>Pump</th><th class="num">Units</th><th>Flag</th></tr></thead><tbody>${f
					.map(
						(r) => `<tr><td>${charts.esc(charts.fmtDate(r.date))}</td><td><a href="/app/${r.doctype.toLowerCase().replace(/ /g, "-")}/${encodeURIComponent(r.name)}" target="_blank" rel="noopener">${charts.esc(r.doctype)} ${charts.esc(r.name)}</a></td><td>${charts.esc(r.pump || "")}</td><td class="num">${n(r.units)} ${charts.esc(r.unit)}</td><td>${charts.esc(r.flag)}</td></tr>`
					)
					.join("")}</tbody></table></div>`
			: '<div class="empty">Nothing flagged in this period.</div>';
	},

	charts(d, rows, pct) {
		const { charts } = this.ctx;
		const C = { intake: "#228883", used: "#d9a514", draw: "#7d4a72", ratio: "#228883", ielec: "#7aa23f", selec: "#8a8780" };
		this.el.querySelectorAll("[data-gran]").forEach((x) => (x.textContent = d.meta.granularity));
		const paper = (sel, opts) =>
			charts.graphPaper(this.el.querySelector(sel), { labels: d.meta.labels, W: 1200, H: 250, dec: 0, empty: "No records in this period.", ...opts });
		const reservoirFed = d.sections.some((s) => s.source === "Reservoir");
		paper("#wa-c-flow", {
			groups: [
				{ label: "Intake (river → reservoir)", color: C.intake, values: rows.map((r) => r.intake) },
				{ label: "Used (all section meters)", color: C.used, values: rows.map((r) => r.used) },
				...(reservoirFed ? [{ label: "Drawn from reservoir", color: C.draw, values: rows.map((r) => r.draw) }] : []),
			],
			unit: "m³",
			yTitle: "m³",
		});
		const ratio = rows.map((r) => (r.intake && r.used != null ? Math.round((100 * r.used) / r.intake) : null));
		charts.graphPaper(this.el.querySelector("#wa-c-ratio"), {
			labels: d.meta.labels, W: 600, H: 240, dec: 0,
			lines: [{ label: "Used ÷ intake", color: C.ratio, values: ratio }],
			refs: [{ value: 100, label: "100 %", color: "#c4302b" }],
			unit: "%", yTitle: "%",
			empty: "Needs both intake and section meter readings in the same period.",
		});
		charts.graphPaper(this.el.querySelector("#wa-c-kwh"), {
			labels: d.meta.labels, W: 600, H: 240, dec: 0,
			groups: [
				{ label: "Intake pump", color: C.ielec, values: rows.map((r) => r.ie) },
				{ label: "Section pumps", color: C.selec, values: rows.map((r) => r.se) },
			],
			unit: "kWh", yTitle: "kWh",
			empty: "No electricity recorded in this period.",
		});
		const tr = d.tables.transfers || [];
		const perPump = d.pumps.filter((p) => p.active).map((p) => {
			if (p.role === "Reservoir intake") {
				return tr.filter((x) => x.pump_name === p.name || (!x.pump_name && x.farm === p.farm)).reduce((a, x) => a + (x.water || 0), 0);
			}
			const s = d.sections.find((x) => x.key === p.name);
			return s ? s.water_total : 0;
		});
		const farms = new Set(d.pumps.map((p) => p.farm));
		charts.graphPaper(this.el.querySelector("#wa-c-meters"), {
			labels: d.pumps.filter((p) => p.active).map((p) => (farms.size > 1 ? `${p.short} · ${p.farm}` : p.short)),
			W: 1200, H: 230, dec: 0,
			bars: { label: "m³", color: C.intake, values: perPump.map((v) => v || null) },
			unit: "m³", yTitle: "m³",
			empty: "No meter readings in this period.",
		});
	},

	unmount() {},
};
