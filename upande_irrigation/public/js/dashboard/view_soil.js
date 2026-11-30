/* Soil water — every block's latest irrometer reading, or blank.
 *
 * A block with no reading stays blank (never a modelled number in its place) and
 * offers two ways to fill it: enter a reading by hand (api.flow.log_irrometer, the
 * same call the Water flow popup uses) or link the logger that reports it
 * (api.soil.link_sensor). "History" lists a block's readings beside the balance
 * model's estimate, labelled as such, so the two can be compared.
 */

import { pagehead, statusStrip, icon } from "./shell.js";
import { sectionLabel } from "./view_today.js";

function todayStr() {
	const d = new Date();
	return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function hashParam(key) {
	const q = (location.hash.split("?")[1] || "");
	return new URLSearchParams(q).get(key) || "";
}

export default {
	id: "soil",
	label: "Soil water",
	pollMs: 0, // no poll: it would wipe a reading being typed

	mount(el, ctx) {
		this.ctx = ctx;
		this.el = el;
		this.show = "all";
		this.section = "";
		this.farm = ctx.filters.farm || "";
		this.open = { block: "", mode: "" };
		this.histBlock = hashParam("block");
		this.focusBlock = this.histBlock;
		el.innerHTML = `
${pagehead("Soil water", "Irrometers", '<span id="sw-sub">Loading…</span>',
	`<button class="btn ghost" id="sw-refresh" type="button">${icon("refresh")}Refresh</button>`)}
<div class="status" id="sw-status"></div>
<div class="card" id="sw-hcard">
	<div class="card__head">
		<h3>${icon("trend")}Reading history</h3>
		<span class="meta">centibars over the sidebar's dates · daily rows from Weather Reading; the logger's own readings per hour where the site keeps them</span>
	</div>
	<div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:8px">
		<label class="list__meta" for="sw-hblock">Block</label>
		<select class="select" id="sw-hblock" style="max-width:280px"></select>
		<span class="list__meta" id="sw-hmeta"></span>
	</div>
	<div id="sw-hchart"></div>
	<div id="sw-hhourly"></div>
	<div id="sw-htable"></div>
</div>
<div class="card">
	<div class="card__head">
		<h3>${icon("drop")}Latest reading per block</h3>
		<span class="meta">centibars (cb = kPa) · higher = drier · <span id="sw-rule"></span></span>
	</div>
	<div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:10px">
		<div class="pillgroup" id="sw-filter">
			<button type="button" data-show="all" class="on">All</button>
			<button type="button" data-show="read">With reading</button>
			<button type="button" data-show="blank">No reading</button>
			<button type="button" data-show="dry">Dry</button>
			<button type="button" data-show="sensor">Sensor linked</button>
		</div>
		<label class="list__meta" for="sw-farm">Farm</label>
		<select class="select" id="sw-farm" style="max-width:220px"><option value="">All farms</option></select>
		<select class="select" id="sw-section" style="max-width:200px"><option value="">All sections</option></select>
	</div>
	<div id="sw-table"><div class="skel skel-card" style="height:240px"></div></div>
</div>`;
		el.querySelector("#sw-refresh").addEventListener("click", () => this.refresh());
		el.querySelector("#sw-filter").addEventListener("click", (e) => {
			const b = e.target.closest("button[data-show]");
			if (!b) return;
			this.show = b.dataset.show;
			el.querySelectorAll("#sw-filter button").forEach((x) => x.classList.toggle("on", x === b));
			this.render();
		});
		el.querySelector("#sw-farm").addEventListener("change", (e) => {
			this.farm = e.target.value;
			this.section = "";
			this.histBlock = "";
			this.fillSelects();
			this.render();
			this.loadHistory();
		});
		el.querySelector("#sw-hblock").addEventListener("change", (e) => {
			this.histBlock = e.target.value;
			this.loadHistory();
		});
		this.unsubscribe = ctx.onFilterChange((f) => {
			this.farm = f.farm || "";
			this.section = "";
		});
		el.querySelector("#sw-section").addEventListener("change", (e) => {
			this.section = e.target.value;
			this.render();
		});
		el.querySelector("#sw-table").addEventListener("click", (e) => this.onClick(e));
		el.querySelector("#sw-table").addEventListener("submit", (e) => this.onSubmit(e));
	},

	async refresh() {
		const { api, filters, charts } = this.ctx;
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
			/* Arrived from a link to one block: narrow to its farm and section so
			 * the row is on screen, not on page 4 of All farms. */
			const r = this.data.rows.find((x) => x.block === this.focusBlock);
			this.focusBlock = "";
			if (r) {
				this.farm = r.farm || "";
				this.section = r.section || "";
			}
		}
		this.fillSelects();
		this.render();
		this.loadHistory();
	},

	fillSelects() {
		const { charts } = this.ctx;
		const farmSel = this.el.querySelector("#sw-farm");
		const total = this.data.farms.reduce((a, f) => a + f.blocks, 0);
		if (this.farm && !this.data.farms.some((f) => f.farm === this.farm)) this.farm = "";
		farmSel.innerHTML = `<option value="">All farms (${total} blocks)</option>${this.data.farms
			.map((f) => `<option value="${charts.esc(f.farm)}"${f.farm === this.farm ? " selected" : ""}>${charts.esc(f.farm)} (${f.blocks} blocks)</option>`)
			.join("")}`;
		const inFarm = this.data.rows.filter((r) => !this.farm || r.farm === this.farm);
		const sel = this.el.querySelector("#sw-section");
		const secs = [...new Set(inFarm.map((r) => r.section).filter(Boolean))].sort();
		sel.innerHTML = `<option value="">All sections</option>${secs
			.map((x) => `<option value="${charts.esc(x)}"${x === this.section ? " selected" : ""}>${charts.esc(sectionLabel(x))}</option>`)
			.join("")}`;
		if (!this.histBlock || !inFarm.some((r) => r.block === this.histBlock)) {
			this.histBlock = (inFarm.find((r) => r.date) || inFarm[0] || {}).block || "";
		}
		this.el.querySelector("#sw-hblock").innerHTML = inFarm
			.map((r) => `<option value="${charts.esc(r.block)}"${r.block === this.histBlock ? " selected" : ""}>${charts.esc(r.label)}${this.farm ? "" : ` · ${charts.esc(r.farm || "")}`}${r.date ? ` — ${charts.fmtNum(r.d30)} cb` : " — no reading"}</option>`)
			.join("");
		const read = inFarm.filter((r) => r.date);
		const fresh = read.filter((r) => !r.stale);
		this.el.querySelector("#sw-sub").textContent =
			`${this.farm || "All farms"} · ${read.length} of ${inFarm.length} blocks have a reading · ${fresh.length} read in the last ${this.data.stale_days} days · ${fresh.filter((r) => r.status === "Dry").length} dry · ${inFarm.filter((r) => r.sensor).length} with a sensor`;
		this.el.querySelector("#sw-rule").textContent = `Dry above ${this.data.dry_above_cb} cb at 30 cm`;
	},

	rows() {
		return this.data.rows.filter((r) => {
			if (this.farm && r.farm !== this.farm) return false;
			if (this.section && r.section !== this.section) return false;
			if (this.show === "read") return !!r.date;
			if (this.show === "blank") return !r.date;
			if (this.show === "dry") return r.status === "Dry" && !r.stale;
			if (this.show === "sensor") return !!r.sensor;
			return true;
		});
	},

	render() {
		const { charts } = this.ctx;
		const host = this.el.querySelector("#sw-table");
		const rows = this.rows();
		if (!rows.length) {
			host.innerHTML = '<div class="empty">No blocks match.</div>';
			return;
		}
		const n = (v) => (v == null ? "" : charts.fmtNum(v));
		const can = this.data.can_enter;
		host.innerHTML = `<div class="tablewrap"><table class="table">
	<thead><tr><th>Block</th>${this.farm ? "" : "<th>Farm</th>"}<th>Section</th><th class="num">30 cm</th><th class="num">60 cm</th><th>Status</th><th>Read on</th><th>Source</th><th>Sensor</th><th></th></tr></thead>
	<tbody>${rows.map((r) => this.row(r, n, can)).join("")}</tbody></table></div>`;
	},

	row(r, n, can) {
		const { charts } = this.ctx;
		const open = this.open.block === r.block ? this.open.mode : "";
		const read = r.date
			? `${charts.esc(charts.fmtDate(r.date))}${r.stale ? ` <span class="sev mo">${r.age_days} d old</span>` : r.age_days ? ` <span class="list__meta">${r.age_days} d</span>` : ""}`
			: '<span class="list__meta">—</span>';
		const sensor = r.sensor
			? `${charts.esc(r.sensor_name || r.sensor)} <span class="list__meta">${charts.esc(r.sensor)} · ${r.sensor_depth_cm} cm</span>`
			: '<span class="list__meta">none</span>';
		const b = encodeURIComponent(r.block);
		const actions = `<button class="btn ghost small" data-act="history" data-block="${b}">History</button>
	${can ? `<button class="btn ghost small" data-act="enter" data-block="${b}">Enter reading</button>` : ""}
	<button class="btn ghost small" data-act="link" data-block="${b}">${r.sensor ? "Change sensor" : "Link sensor"}</button>`;
		let extra = "";
		if (open === "enter") extra = this.enterForm(r);
		else if (open === "link") extra = this.linkForm(r);
		return `<tr>
	<td><b>${charts.esc(r.label)}</b></td>
	${this.farm ? "" : `<td>${charts.esc(r.farm || "")}</td>`}
	<td>${charts.esc(sectionLabel(r.section))}</td>
	<td class="num">${r.d30 == null ? "" : `<b>${n(r.d30)}</b>`}</td>
	<td class="num">${n(r.d60)}</td>
	<td>${r.status ? `<span class="sev ${r.status === "Dry" ? "hi" : "lo"}">${r.status}</span>` : ""}</td>
	<td>${read}</td>
	<td>${r.source ? charts.esc(r.source) : ""}</td>
	<td>${sensor}</td>
	<td style="white-space:nowrap">${actions}</td>
</tr>${extra ? `<tr class="row-detail"><td colspan="${this.farm ? 9 : 10}" style="background:var(--ui-bg2, #f6f7f9)">${extra}</td></tr>` : ""}`;
	},

	enterForm(r) {
		return `<form data-form="enter" data-block="${encodeURIComponent(r.block)}" style="display:flex;gap:8px;flex-wrap:wrap;align-items:end">
	<label>Date<br><input class="input" type="date" name="date" value="${todayStr()}" max="${todayStr()}" required></label>
	<label>30 cm (cb)<br><input class="input" type="number" name="d30" step="0.1" min="0.1" max="239" required></label>
	<label>60 cm (cb)<br><input class="input" type="number" name="d60" step="0.1" min="0" max="239"></label>
	<button class="btn small" type="submit">Save reading</button>
	<button class="btn ghost small" type="button" data-act="close">Cancel</button>
	<span class="list__meta">Saved into that day's Weather Reading for the farm (it must exist).</span>
</form>`;
	},

	linkForm(r) {
		const { charts } = this.ctx;
		const opts = (this.sensors || [])
			.map((s) => `<option value="${charts.esc(s.dev_eui)}" data-name="${charts.esc(s.name)}"${s.dev_eui === r.sensor ? " selected" : ""}>${charts.esc(s.name)} — ${charts.esc(s.dev_eui)}${s.type ? ` (${charts.esc(s.type)})` : ""}</option>`)
			.join("");
		return `<form data-form="link" data-block="${encodeURIComponent(r.block)}" style="display:flex;gap:8px;flex-wrap:wrap;align-items:end">
	<label>Known sensors<br><select class="select" name="pick"><option value="">— pick or type below —</option>${opts}</select></label>
	<label>DevEUI<br><input class="input" name="dev" value="${charts.esc(r.sensor || "")}" placeholder="a840419d418865d4" pattern="[0-9A-Fa-f]{16}"></label>
	<label>Name<br><input class="input" name="name" value="${charts.esc(r.sensor_name || "")}"></label>
	<label>Depth<br><select class="select" name="depth"><option${r.sensor_depth_cm === 30 ? " selected" : ""}>30</option><option${r.sensor_depth_cm === 60 ? " selected" : ""}>60</option></select></label>
	<button class="btn small" type="submit">Save</button>
	${r.sensor ? '<button class="btn danger small" type="button" data-act="unlink">Unlink</button>' : ""}
	<button class="btn ghost small" type="button" data-act="close">Cancel</button>
	<span class="list__meta">The list comes from upande_sensors / Sensor Readings when the site has them; otherwise type the logger's DevEUI.</span>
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
			return this.render();
		}
		if (act === "history") {
			this.histBlock = block;
			this.el.querySelector("#sw-hblock").value = block;
			this.loadHistory();
			this.el.querySelector("#sw-hcard").scrollIntoView({ behavior: "smooth", block: "start" });
			return;
		}
		if (act === "unlink") return this.save("upande_irrigation.api.soil.link_sensor", { block, dev_eui: "" }, "Sensor unlinked.");
		const same = this.open.block === block && this.open.mode === act;
		this.open = same ? { block: "", mode: "" } : { block, mode: act };
		this.render();
		if (!same && act === "link") {
			const f = this.el.querySelector('form[data-form="link"]');
			f.pick.addEventListener("change", () => {
				const o = f.pick.selectedOptions[0];
				if (o && o.value) {
					f.dev.value = o.value;
					f.name.value = o.dataset.name || "";
				}
			});
		}
	},

	async onSubmit(e) {
		e.preventDefault();
		const f = e.target;
		const block = decodeURIComponent(f.dataset.block);
		if (f.dataset.form === "enter") {
			await this.save("upande_irrigation.api.flow.log_irrometer",
				{ block, d30: f.d30.value, d60: f.d60.value, date: f.date.value }, "Reading saved.");
		} else {
			await this.save("upande_irrigation.api.soil.link_sensor",
				{ block, dev_eui: f.dev.value.trim(), name: f.name.value.trim(), depth: f.depth.value }, "Sensor linked.");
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

	async loadHistory() {
		const { api, charts, filters } = this.ctx;
		const block = this.histBlock;
		const meta = this.el.querySelector("#sw-hmeta");
		const chart = this.el.querySelector("#sw-hchart");
		const hourly = this.el.querySelector("#sw-hhourly");
		const table = this.el.querySelector("#sw-htable");
		if (!block) {
			chart.innerHTML = '<div class="empty">No blocks.</div>';
			hourly.innerHTML = table.innerHTML = meta.textContent = "";
			return;
		}
		const seq = (this.histSeq = (this.histSeq || 0) + 1);
		let data;
		try {
			({ data } = await api.get("upande_irrigation.api.soil.history", { block, from_date: filters.from, to_date: filters.to }));
		} catch (err) {
			chart.innerHTML = `<div class="alert hot">${charts.esc(err.message)}</div>`;
			return;
		}
		if (seq !== this.histSeq) return; // a newer pick is already loading

		/* one point per day; a day with two rows keeps the newest (rows come newest first) */
		const byDay = {};
		data.rows.forEach((r) => {
			const k = String(r.date);
			if (!byDay[k]) byDay[k] = r;
		});
		const days = [];
		for (let d = new Date(`${data.from}T00:00:00`); d <= new Date(`${data.to}T00:00:00`); d.setDate(d.getDate() + 1)) {
			days.push(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`);
		}
		const val = (v) => (v == null || v === 0 ? null : v);
		const refs = [{ value: data.dry_above_cb, label: `Dry above ${data.dry_above_cb} cb`, color: "#c4302b" }];
		charts.graphPaper(chart, {
			labels: days.map((d) => charts.fmtDate(d)),
			lines: [
				{ label: "30 cm", color: "#228883", width: 2.5, values: days.map((d) => val(byDay[d] && byDay[d].d30)) },
				{ label: "60 cm", color: "#7d4a72", dash: "5 3", values: days.map((d) => val(byDay[d] && byDay[d].d60)) },
			],
			refs,
			unit: "cb",
			yTitle: "cb",
			W: 1200,
			H: 260,
			empty: "No readings for this block in this period.",
		});
		if (data.hourly && data.hourly.length) {
			charts.graphPaper(hourly, {
				labels: data.hourly.map((h) => h.t.slice(5)),
				lines: [{ label: "Logger, hourly mean", color: "#228883", values: data.hourly.map((h) => h.v) }],
				refs,
				unit: "cb",
				yTitle: "cb (hourly)",
				W: 1200,
				H: 220,
			});
		} else {
			hourly.innerHTML = data.sensor
				? '<p class="list__meta">A logger is linked, but this site keeps none of its individual readings (no Sensor Reading rows in this period) — the daily values above are what was recorded.</p>'
				: "";
		}
		const m = data.model;
		const n = (v) => (v == null || v === 0 ? "" : charts.fmtNum(v));
		meta.textContent = `${data.rows.length} daily reading${data.rows.length === 1 ? "" : "s"} · ${charts.fmtDate(data.from)} – ${charts.fmtDate(data.to)}${data.sensor ? ` · logger ${data.sensor}` : ""}`;
		table.innerHTML = `${
			m
				? `<p class="list__meta" style="margin:8px 0">Balance model (an estimate, not a reading): deficit ${charts.fmtNum(m.depletion_mm)} mm of a ${charts.fmtNum(m.raw_mm)} mm allowance (${charts.fmtNum(m.depletion_pct)} % of available water).</p>`
				: ""
		}${
			data.rows.length
				? `<div class="tablewrap"><table class="table"><thead><tr><th>Date</th><th class="num">30 cm</th><th class="num">60 cm</th><th>Status</th><th>Source</th><th></th></tr></thead><tbody>${data.rows
						.map(
							(r) => `<tr><td>${charts.esc(charts.fmtDate(r.date))}</td><td class="num">${n(r.d30)}</td><td class="num">${n(r.d60)}</td><td>${charts.esc(r.status || "")}</td><td>${charts.esc(r.source || "Manual")}${r.sensor ? ` <span class="list__meta">${charts.esc(r.sensor)}</span>` : ""}</td><td><a href="/app/weather-reading/${encodeURIComponent(r.parent)}" target="_blank" rel="noopener">Weather Reading</a></td></tr>`
						)
						.join("")}</tbody></table></div>`
				: ""
		}`;
	},

	unmount() {
		if (this.unsubscribe) this.unsubscribe();
	},
};
