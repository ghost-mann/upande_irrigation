/* Irrometer reading — soil tension per block as an x/y graph, with its own filters.
 *
 * Top: farm · section · block · date range · depth, the block's latest reading
 * (the newest there is — a linked logger's last uplink, else the last daily row),
 * and the graph: time across, centibars up, the Dry line at 40 cb. Below: the
 * latest reading for every block, where a blank block can get a reading entered
 * by hand (api.flow.log_irrometer) or a logger linked (api.soil.link_sensor).
 *
 * A block with no reading stays blank — never a modelled number in its place.
 */

import { pagehead, statusStrip, icon } from "./shell.js";
import { sectionLabel } from "./view_today.js";

const LIVE_MS = 5 * 60 * 1000; // the latest reading and the graph re-read this often
const RANGES = [[1, "24 h"], [7, "7 days"], [30, "30 days"], [90, "90 days"]];

function iso(d) {
	return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
function daysAgo(n) {
	const d = new Date();
	d.setDate(d.getDate() - n);
	return iso(d);
}
function hashParam(key) {
	return new URLSearchParams(location.hash.split("?")[1] || "").get(key) || "";
}

export default {
	id: "soil",
	label: "Irrometer reading",
	pollMs: 0, // the table is not polled: it would wipe a reading being typed. The graph has its own timer.

	mount(el, ctx) {
		this.ctx = ctx;
		this.el = el;
		this.farm = ctx.filters.farm || "";
		this.section = "";
		this.block = hashParam("block");
		this.focusBlock = this.block;
		this.from = daysAgo(6);
		this.to = iso(new Date());
		this.depth = "30";
		this.show = "all";
		this.open = { block: "", mode: "" };

		el.innerHTML = `
${pagehead("Irrometer reading", "Soil water", '<span id="sw-sub">Loading…</span>',
	`<button class="btn ghost" id="sw-refresh" type="button">${icon("refresh")}Refresh</button>`)}
<div class="status" id="sw-status"></div>

<div class="card" id="sw-gcard">
	<div class="ir-filters">
		<label>Farm<select class="select" id="sw-farm"></select></label>
		<label>Section<select class="select" id="sw-section"></select></label>
		<label>Block<select class="select" id="sw-block"></select></label>
		<label>From<input class="input" type="date" id="sw-from"></label>
		<label>To<input class="input" type="date" id="sw-to"></label>
		<div class="pillgroup" id="sw-range">${RANGES.map(([d, l]) => `<button type="button" data-days="${d}"${d === 7 ? ' class="on"' : ""}>${l}</button>`).join("")}</div>
		<div class="pillgroup" id="sw-depth">
			<button type="button" data-depth="30" class="on">30 cm</button>
			<button type="button" data-depth="60">60 cm</button>
			<button type="button" data-depth="both">Both</button>
		</div>
	</div>
	<div class="ir-latest" id="sw-latest"></div>
	<div id="sw-chart"><div class="skel skel-card" style="height:300px"></div></div>
	<div id="sw-gnote" class="list__meta" style="margin-top:6px"></div>
	<div id="sw-rows"></div>
</div>

<div class="card">
	<div class="card__head">
		<h3>${icon("drop")}Latest reading per block</h3>
		<span class="meta">centibars (cb = kPa) · higher = drier · <span id="sw-rule"></span> · follows the farm and section above</span>
	</div>
	<div class="pillgroup" id="sw-filter" style="margin-bottom:10px">
		<button type="button" data-show="all" class="on">All</button>
		<button type="button" data-show="read">With reading</button>
		<button type="button" data-show="blank">No reading</button>
		<button type="button" data-show="dry">Dry</button>
		<button type="button" data-show="sensor">Sensor linked</button>
	</div>
	<div id="sw-table"><div class="skel skel-card" style="height:240px"></div></div>
</div>`;

		const $ = (s) => el.querySelector(s);
		$("#sw-from").value = this.from;
		$("#sw-to").value = this.to;
		$("#sw-to").max = this.to;
		$("#sw-refresh").addEventListener("click", () => this.refresh());
		$("#sw-farm").addEventListener("change", (e) => {
			this.farm = e.target.value;
			this.section = "";
			this.block = "";
			this.fillSelects();
			this.render();
			this.loadGraph();
		});
		$("#sw-section").addEventListener("change", (e) => {
			this.section = e.target.value;
			this.block = "";
			this.fillSelects();
			this.render();
			this.loadGraph();
		});
		$("#sw-block").addEventListener("change", (e) => {
			this.block = e.target.value;
			this.loadGraph();
		});
		const dates = () => {
			let f = $("#sw-from").value, t = $("#sw-to").value;
			if (!f || !t) return;
			if (f > t) [f, t] = [t, f];
			this.from = f;
			this.to = t;
			el.querySelectorAll("#sw-range button").forEach((b) => b.classList.remove("on"));
			this.loadGraph();
		};
		$("#sw-from").addEventListener("change", dates);
		$("#sw-to").addEventListener("change", dates);
		$("#sw-range").addEventListener("click", (e) => {
			const b = e.target.closest("button[data-days]");
			if (!b) return;
			const n = parseInt(b.dataset.days, 10);
			this.to = iso(new Date());
			this.from = daysAgo(n === 1 ? 1 : n - 1);
			$("#sw-from").value = this.from;
			$("#sw-to").value = this.to;
			el.querySelectorAll("#sw-range button").forEach((x) => x.classList.toggle("on", x === b));
			this.loadGraph();
		});
		$("#sw-depth").addEventListener("click", (e) => {
			const b = e.target.closest("button[data-depth]");
			if (!b) return;
			this.depth = b.dataset.depth;
			el.querySelectorAll("#sw-depth button").forEach((x) => x.classList.toggle("on", x === b));
			if (this.graph) this.drawGraph(this.graph);
		});
		$("#sw-filter").addEventListener("click", (e) => {
			const b = e.target.closest("button[data-show]");
			if (!b) return;
			this.show = b.dataset.show;
			el.querySelectorAll("#sw-filter button").forEach((x) => x.classList.toggle("on", x === b));
			this.render();
		});
		$("#sw-latest").addEventListener("click", (e) => this.onClick(e));
		$("#sw-latest").addEventListener("submit", (e) => this.onSubmit(e));
		$("#sw-table").addEventListener("click", (e) => this.onClick(e));
		$("#sw-table").addEventListener("submit", (e) => this.onSubmit(e));
		this.unsubscribe = ctx.onFilterChange((f) => {
			this.farm = f.farm || "";
			this.section = "";
			this.block = "";
		});
		this.timer = setInterval(() => {
			if (!document.hidden) this.loadGraph(true);
		}, LIVE_MS);
	},

	async refresh() {
		const { api } = this.ctx;
		const status = this.el.querySelector("#sw-status");
		statusStrip(status, "");
		try {
			const [{ data }, s] = await Promise.all([
				api.get("upande_irrigation.api.soil.blocks"),
				this.sensors ? Promise.resolve(null) : api.get("upande_irrigation.api.soil.sensors"),
			]);
			this.data = data;
			if (s) this.sensors = s.data || [];
		} catch (err) {
			statusStrip(status, `Could not load soil readings: ${err.message}`);
			return;
		}
		if (this.focusBlock) {
			/* Arrived from a link to one block: show its farm and section. */
			const r = this.data.rows.find((x) => x.block === this.focusBlock);
			this.focusBlock = "";
			if (r) {
				this.farm = r.farm || "";
				this.section = r.section || "";
				this.block = r.block;
			}
		}
		this.fillSelects();
		this.render();
		this.loadGraph();
	},

	inScope() {
		return this.data.rows.filter((r) => (!this.farm || r.farm === this.farm) && (!this.section || r.section === this.section));
	},

	fillSelects() {
		const { charts } = this.ctx;
		const esc = charts.esc;
		const rows = this.data.rows;
		if (this.farm && !this.data.farms.some((f) => f.farm === this.farm)) this.farm = "";
		const total = this.data.farms.reduce((a, f) => a + f.blocks, 0);
		this.el.querySelector("#sw-farm").innerHTML = `<option value="">All farms (${total})</option>${this.data.farms
			.map((f) => `<option value="${esc(f.farm)}"${f.farm === this.farm ? " selected" : ""}>${esc(f.farm)} (${f.blocks})</option>`)
			.join("")}`;
		const inFarm = rows.filter((r) => !this.farm || r.farm === this.farm);
		const secs = [...new Set(inFarm.map((r) => r.section).filter(Boolean))].sort();
		if (this.section && !secs.includes(this.section)) this.section = "";
		this.el.querySelector("#sw-section").innerHTML = `<option value="">All sections</option>${secs
			.map((x) => `<option value="${esc(x)}"${x === this.section ? " selected" : ""}>${esc(sectionLabel(x))}</option>`)
			.join("")}`;
		const scope = this.inScope();
		if (!this.block || !scope.some((r) => r.block === this.block)) {
			/* default to a block that has something to draw: a logger, else any reading */
			this.block = (scope.find((r) => r.sensor) || scope.find((r) => r.date) || scope[0] || {}).block || "";
		}
		this.el.querySelector("#sw-block").innerHTML = scope
			.map((r) => `<option value="${esc(r.block)}"${r.block === this.block ? " selected" : ""}>${esc(r.label)}${this.farm ? "" : ` · ${esc(r.farm || "")}`}${r.d30 != null ? ` — ${charts.fmtNum(r.d30)} cb${r.sensor ? " (logger)" : ""}` : " — no reading"}</option>`)
			.join("");
		const read = scope.filter((r) => r.date);
		const fresh = read.filter((r) => !r.stale);
		this.el.querySelector("#sw-sub").textContent =
			`${this.farm || "All farms"}${this.section ? ` · ${sectionLabel(this.section)}` : ""} · ${read.length} of ${scope.length} blocks have a reading · ${fresh.filter((r) => r.status === "Dry").length} dry · ${scope.filter((r) => r.sensor).length} with a logger`;
		this.el.querySelector("#sw-rule").textContent = `Dry above ${this.data.dry_above_cb} cb at 30 cm`;
	},

	/* ───────────── graph */

	async loadGraph(quiet) {
		const { api, charts } = this.ctx;
		if (!this.block) {
			this.el.querySelector("#sw-latest").innerHTML = "";
			this.el.querySelector("#sw-chart").innerHTML = '<div class="empty">No blocks in this farm / section.</div>';
			return;
		}
		const seq = (this.gseq = (this.gseq || 0) + 1);
		let data;
		try {
			({ data } = await api.get("upande_irrigation.api.soil.history", { block: this.block, from_date: this.from, to_date: this.to }));
		} catch (err) {
			if (!quiet) this.el.querySelector("#sw-chart").innerHTML = `<div class="alert hot">${charts.esc(err.message)}</div>`;
			return;
		}
		if (seq !== this.gseq) return; // a newer pick is already loading
		this.graph = data;
		this.drawLatest(data);
		this.drawGraph(data);
		this.drawRows(data);
	},

	drawLatest(data) {
		const { charts } = this.ctx;
		const esc = charts.esc;
		const r = this.data.rows.find((x) => x.block === this.block) || {};
		const L = data.latest;
		const host = this.el.querySelector("#sw-latest");
		if (!L) {
			host.innerHTML = `<div class="ir-latest__none"><b>${esc(r.label || this.block)}</b> has no irrometer reading yet.
	${this.data.can_enter ? `<button class="btn small" data-act="enter" data-block="${encodeURIComponent(this.block)}">Enter reading</button>` : ""}
	<button class="btn ghost small" data-act="link" data-block="${encodeURIComponent(this.block)}">Link sensor</button></div>
${this.open.block === this.block && this.open.mode === "enter" ? this.enterForm(r) : ""}${this.open.block === this.block && this.open.mode === "link" ? this.linkForm(r) : ""}`;
			return;
		}
		const when = L.at ? charts.fmtDayClock(L.at) : charts.fmtDate(L.date);
		const ago = L.at ? ` (${charts.timeAgo(L.at)})` : "";
		const ch = L.change_24h;
		host.innerHTML = `<div class="ir-latest__main">
	<div class="ir-latest__label">Latest reading · ${esc(r.label || this.block)}</div>
	<div class="ir-latest__value">${charts.fmtNum(L.value)}<small> cb</small> <span class="sev ${L.status === "Dry" ? "hi" : "lo"}">${esc(L.status || "")}</span></div>
	<div class="ir-latest__meta">${esc(when)}${esc(ago)} · ${esc(L.source)}${data.sensor ? ` · logger ${esc(data.sensor)}` : ""}${L.d60 ? ` · 60 cm ${charts.fmtNum(L.d60)} cb` : ""}</div>
</div>
<div class="ir-latest__side">
	${ch != null ? `<div><small>Change in 24 h</small><b>${ch > 0 ? "+" : ""}${charts.fmtNum(ch)} cb</b><span class="list__meta">${ch > 0.5 ? "drying" : ch < -0.5 ? "wetting" : "steady"}</span></div>` : ""}
	<div><small>Irrigation point</small><b>${data.dry_above_cb} cb</b><span class="list__meta">${L.value > data.dry_above_cb ? "past it — dry" : `${charts.fmtNum(data.dry_above_cb - L.value)} cb to go`}</span></div>
</div>`;
	},

	drawGraph(data) {
		const { charts } = this.ctx;
		const showLogger = data.logger.count > 0;
		const r = this.data.rows.find((x) => x.block === this.block) || {};
		const loggerDepth = String(r.sensor_depth_cm || 30);
		const want = (d) => this.depth === "both" || this.depth === d;
		const lines = [];
		let band;
		if (showLogger && want(loggerDepth)) {
			lines.push({ label: `Logger ${loggerDepth} cm, ${data.granularity === "hour" ? "hourly" : "daily"} mean`, color: "#228883", width: 2.4, noDots: true, values: data.logger.avg });
			band = { lo: data.logger.lo, hi: data.logger.hi, color: "#228883", label: `Min – max in the ${data.granularity}` };
		}
		if (want("30")) lines.push({ label: "Daily record 30 cm", color: "#d9a514", values: data.d30 });
		if (want("60")) lines.push({ label: "Daily record 60 cm", color: "#7d4a72", dash: "5 3", values: data.d60 });
		charts.graphPaper(this.el.querySelector("#sw-chart"), {
			labels: data.labels,
			lines,
			band,
			refs: [{ value: data.dry_above_cb, label: `Dry above ${data.dry_above_cb} cb — irrigation point`, color: "#c4302b" }],
			unit: "cb",
			dec: 1,
			yTitle: "Soil tension (cb)",
			xTitle: data.granularity === "hour" ? "Time (hourly)" : "Date",
			W: 1200,
			H: 320,
			empty: "No readings for this block in this date range.",
		});
		const m = data.model;
		this.el.querySelector("#sw-gnote").innerHTML = `${charts.esc(charts.fmtDate(data.from))} – ${charts.esc(charts.fmtDate(data.to))} · ${
			showLogger ? `${data.logger.count} logger readings` : data.sensor ? "logger linked, no uplinks in this range" : "no logger linked"
		} · ${data.rows.length} daily record${data.rows.length === 1 ? "" : "s"}${
			m ? ` · balance model (an estimate, not a reading): deficit ${charts.fmtNum(m.depletion_mm)} of ${charts.fmtNum(m.raw_mm)} mm allowance` : ""
		} · refreshes every 5 min`;
	},

	drawRows(data) {
		const { charts } = this.ctx;
		const n = (v) => (v == null || v === 0 ? "" : charts.fmtNum(v));
		this.el.querySelector("#sw-rows").innerHTML = data.rows.length
			? `<div class="tablewrap" style="margin-top:10px"><table class="table"><thead><tr><th>Daily record</th><th class="num">30 cm</th><th class="num">60 cm</th><th>Status</th><th>Source</th><th></th></tr></thead><tbody>${data.rows
					.map(
						(r) => `<tr><td>${charts.esc(charts.fmtDate(r.date))}</td><td class="num">${n(r.d30)}</td><td class="num">${n(r.d60)}</td><td>${charts.esc(r.status || "")}</td><td>${charts.esc(r.source || "Manual")}${r.sensor ? ` <span class="list__meta">${charts.esc(r.sensor)}</span>` : ""}</td><td><a href="/app/weather-reading/${encodeURIComponent(r.parent)}" target="_blank" rel="noopener">Weather Reading</a></td></tr>`
					)
					.join("")}</tbody></table></div>`
			: "";
	},

	/* ───────────── per-block table */

	rows() {
		return this.inScope().filter((r) => {
			if (this.show === "read") return !!r.date;
			if (this.show === "blank") return !r.date;
			if (this.show === "dry") return r.status === "Dry" && !r.stale;
			if (this.show === "sensor") return !!r.sensor;
			return true;
		});
	},

	render() {
		const host = this.el.querySelector("#sw-table");
		const rows = this.rows();
		if (!rows.length) {
			host.innerHTML = '<div class="empty">No blocks match.</div>';
			return;
		}
		const n = (v) => (v == null ? "" : this.ctx.charts.fmtNum(v));
		host.innerHTML = `<div class="tablewrap"><table class="table">
	<thead><tr><th>Block</th>${this.farm ? "" : "<th>Farm</th>"}<th>Section</th><th class="num">30 cm</th><th class="num">60 cm</th><th>Status</th><th>Latest at</th><th>Source</th><th>Logger</th><th></th></tr></thead>
	<tbody>${rows.map((r) => this.row(r, n)).join("")}</tbody></table></div>`;
	},

	row(r, n) {
		const { charts } = this.ctx;
		const esc = charts.esc;
		const open = this.open.block === r.block ? this.open.mode : "";
		const read = r.date
			? `${esc(r.at ? charts.fmtDayClock(r.at) : charts.fmtDate(r.date))}${r.stale ? ` <span class="sev mo">${r.age_days} d old</span>` : ""}`
			: '<span class="list__meta">—</span>';
		const sensor = r.sensor
			? `${esc(r.sensor_name || r.sensor)} <span class="list__meta">${esc(r.sensor)} · ${r.sensor_depth_cm} cm</span>`
			: '<span class="list__meta">none</span>';
		const b = encodeURIComponent(r.block);
		const actions = `<button class="btn ghost small" data-act="graph" data-block="${b}">Graph</button>
	${this.data.can_enter ? `<button class="btn ghost small" data-act="enter" data-block="${b}">Enter reading</button>` : ""}
	<button class="btn ghost small" data-act="link" data-block="${b}">${r.sensor ? "Change sensor" : "Link sensor"}</button>`;
		let extra = "";
		if (open === "enter") extra = this.enterForm(r);
		else if (open === "link") extra = this.linkForm(r);
		const cols = this.farm ? 10 : 11;
		return `<tr>
	<td><b>${esc(r.label)}</b></td>
	${this.farm ? "" : `<td>${esc(r.farm || "")}</td>`}
	<td>${esc(sectionLabel(r.section))}</td>
	<td class="num">${r.d30 == null ? "" : `<b>${n(r.d30)}</b>`}</td>
	<td class="num">${n(r.d60)}</td>
	<td>${r.status ? `<span class="sev ${r.status === "Dry" ? "hi" : "lo"}">${r.status}</span>` : ""}</td>
	<td>${read}</td>
	<td>${r.source ? esc(r.source) : ""}</td>
	<td>${sensor}</td>
	<td style="white-space:nowrap">${actions}</td>
</tr>${extra ? `<tr class="row-detail"><td colspan="${cols}" style="background:var(--ui-bg2, #f6f7f9)">${extra}</td></tr>` : ""}`;
	},

	enterForm(r) {
		return `<form data-form="enter" data-block="${encodeURIComponent(r.block)}" class="ir-form">
	<label>Date<br><input class="input" type="date" name="date" value="${iso(new Date())}" max="${iso(new Date())}" required></label>
	<label>30 cm (cb)<br><input class="input" type="number" name="d30" step="0.1" min="0.1" max="239" required></label>
	<label>60 cm (cb)<br><input class="input" type="number" name="d60" step="0.1" min="0" max="239"></label>
	<button class="btn small" type="submit">Save reading</button>
	<button class="btn ghost small" type="button" data-act="close">Cancel</button>
	<span class="list__meta">Saved into that day's Weather Reading for the farm (it must exist).</span>
</form>`;
	},

	linkForm(r) {
		const esc = this.ctx.charts.esc;
		const opts = (this.sensors || [])
			.map((s) => `<option value="${esc(s.dev_eui)}" data-name="${esc(s.name)}"${s.dev_eui === r.sensor ? " selected" : ""}>${esc(s.name)} — ${esc(s.dev_eui)}${s.type ? ` (${esc(s.type)})` : ""}</option>`)
			.join("");
		return `<form data-form="link" data-block="${encodeURIComponent(r.block)}" class="ir-form">
	<label>Known sensors<br><select class="select" name="pick"><option value="">— pick or type below —</option>${opts}</select></label>
	<label>DevEUI<br><input class="input" name="dev" value="${esc(r.sensor || "")}" placeholder="a840419d418865d4" pattern="[0-9A-Fa-f]{16}"></label>
	<label>Name<br><input class="input" name="name" value="${esc(r.sensor_name || "")}"></label>
	<label>Depth<br><select class="select" name="depth"><option${r.sensor_depth_cm === 30 ? " selected" : ""}>30</option><option${r.sensor_depth_cm === 60 ? " selected" : ""}>60</option></select></label>
	<button class="btn small" type="submit">Save</button>
	${r.sensor ? '<button class="btn danger small" type="button" data-act="unlink">Unlink</button>' : ""}
	<button class="btn ghost small" type="button" data-act="close">Cancel</button>
</form>`;
	},

	onClick(e) {
		const btn = e.target.closest("[data-act]");
		if (!btn) return;
		const form = btn.closest("form");
		const block = decodeURIComponent(btn.dataset.block || (form && form.dataset.block) || "");
		const act = btn.dataset.act;
		if (act === "close") {
			this.open = { block: "", mode: "" };
			this.render();
			if (this.graph) this.drawLatest(this.graph);
			return;
		}
		if (act === "graph") {
			const r = this.data.rows.find((x) => x.block === block);
			if (r && ((this.farm && r.farm !== this.farm) || (this.section && r.section !== this.section))) {
				this.farm = this.farm ? r.farm : "";
				this.section = this.section ? r.section : "";
			}
			this.block = block;
			this.fillSelects();
			this.loadGraph();
			this.el.querySelector("#sw-gcard").scrollIntoView({ behavior: "smooth", block: "start" });
			return;
		}
		if (act === "unlink") return this.save("upande_irrigation.api.soil.link_sensor", { block, dev_eui: "" }, "Sensor unlinked.");
		const same = this.open.block === block && this.open.mode === act;
		this.open = same ? { block: "", mode: "" } : { block, mode: act };
		this.render();
		if (this.graph) this.drawLatest(this.graph);
		if (!same && act === "link") {
			this.el.querySelectorAll('form[data-form="link"]').forEach((f) =>
				f.pick.addEventListener("change", () => {
					const o = f.pick.selectedOptions[0];
					if (o && o.value) {
						f.dev.value = o.value;
						f.name.value = o.dataset.name || "";
					}
				})
			);
		}
	},

	async onSubmit(e) {
		e.preventDefault();
		const f = e.target;
		const block = decodeURIComponent(f.dataset.block);
		if (f.dataset.form === "enter") {
			await this.save("upande_irrigation.api.flow.log_irrometer", { block, d30: f.d30.value, d60: f.d60.value, date: f.date.value }, "Reading saved.");
		} else {
			await this.save("upande_irrigation.api.soil.link_sensor", { block, dev_eui: f.dev.value.trim(), name: f.name.value.trim(), depth: f.depth.value }, "Sensor linked.");
		}
	},

	async save(method, params, okText) {
		const status = this.el.querySelector("#sw-status");
		try {
			await this.ctx.api.post(method, params);
		} catch (err) {
			statusStrip(status, err.message);
			return false;
		}
		this.open = { block: "", mode: "" };
		this.sensors = null;
		await this.refresh();
		statusStrip(status, okText, "ok");
		return true;
	},

	unmount() {
		if (this.timer) clearInterval(this.timer);
		if (this.unsubscribe) this.unsubscribe();
	},
};
