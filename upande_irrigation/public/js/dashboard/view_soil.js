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
		this.open = { block: hashParam("block"), mode: hashParam("block") ? "history" : "" };
		el.innerHTML = `
${pagehead("Soil water", "Irrometers", '<span id="sw-sub">Loading…</span>',
	`<button class="btn ghost" id="sw-refresh" type="button">${icon("refresh")}Refresh</button>`)}
<div class="status" id="sw-status"></div>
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
			this.fillSelects();
			this.render();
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
		if (this.open.block && !this.focused) {
			/* Arrived from a link to one block: narrow to its farm and section so
			 * the row is on screen, not on page 4 of All farms. */
			this.focused = true;
			const r = this.data.rows.find((x) => x.block === this.open.block);
			if (r) {
				this.farm = r.farm || "";
				this.section = r.section || "";
			}
		}
		this.fillSelects();
		this.render();
		if (this.open.block && this.open.mode === "history") this.loadHistory(this.open.block);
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
		else if (open === "history") extra = `<div id="sw-hist" data-nopage>${this.histHtml || '<div class="list__meta">Loading…</div>'}</div>`;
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
		if (act === "unlink") return this.save("upande_irrigation.api.soil.link_sensor", { block, dev_eui: "" }, "Sensor unlinked.");
		const same = this.open.block === block && this.open.mode === act;
		this.open = same ? { block: "", mode: "" } : { block, mode: act };
		this.histHtml = "";
		this.render();
		if (!same && act === "history") this.loadHistory(block);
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

	async loadHistory(block) {
		const { api, charts } = this.ctx;
		let data;
		try {
			({ data } = await api.get("upande_irrigation.api.soil.history", { block, days: 60 }));
		} catch (err) {
			this.histHtml = `<div class="alert hot">${charts.esc(err.message)}</div>`;
			const h = this.el.querySelector("#sw-hist");
			if (h) h.innerHTML = this.histHtml;
			return;
		}
		const n = (v) => (v == null || v === 0 ? "" : charts.fmtNum(v));
		const m = data.model;
		const model = m
			? `<p class="list__meta" style="margin:0 0 6px">Balance model (estimate, not a reading): deficit ${charts.fmtNum(m.depletion_mm)} mm of a ${charts.fmtNum(m.raw_mm)} mm allowance (${charts.fmtNum(m.depletion_pct)} % of available water).</p>`
			: "";
		this.histHtml = `${model}${
			data.rows.length
				? `<table class="table"><thead><tr><th>Date</th><th class="num">30 cm</th><th class="num">60 cm</th><th>Status</th><th>Source</th><th></th></tr></thead><tbody>${data.rows
						.map(
							(r) => `<tr><td>${charts.esc(charts.fmtDate(r.date))}</td><td class="num">${n(r.d30)}</td><td class="num">${n(r.d60)}</td><td>${charts.esc(r.status || "")}</td><td>${charts.esc(r.source || "Manual")}${r.sensor ? ` <span class="list__meta">${charts.esc(r.sensor)}</span>` : ""}</td><td><a href="/app/weather-reading/${encodeURIComponent(r.parent)}" target="_blank" rel="noopener">Weather Reading</a></td></tr>`
						)
						.join("")}</tbody></table>`
				: '<div class="list__meta">No readings in the last 60 days.</div>'
		}`;
		const h = this.el.querySelector("#sw-hist");
		if (h) h.innerHTML = this.histHtml;
	},

	unmount() {
		if (this.unsubscribe) this.unsubscribe();
	},
};
