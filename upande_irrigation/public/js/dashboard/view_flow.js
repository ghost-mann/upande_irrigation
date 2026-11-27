/* Water flow — the farm as one isometric map: river, main pump, reservoir, each
 * section's pump, valves, blocks and tensiometers, live, and the place to act.
 *
 * Data: api.flow.fetch (one call, polled every 30 s). Writes: valves through
 * api.valves.set_override / set_override_bulk (the same path as Valve Control, so
 * both views agree and every change logs a Valve Event); pumps through
 * api.flow.set_pump_override; tensiometer readings through api.flow.log_irrometer.
 * When the payload says can_control is false, no switch is drawn at all.
 *
 * Layout comes from flow_layout.js (pure, unit-tested), drawing from
 * flow_scene.js. Both are loaded with this module's ?v= token so a deploy
 * reaches the browser straight away.
 */

import { pagehead, statusStrip, icon } from "./shell.js";

const V = new URL(import.meta.url).search;
const [{ layout }, scene, { tensionBand }] = await Promise.all([
	import(`./flow_layout.js${V}`),
	import(`./flow_scene.js${V}`),
	import(`./palette.js${V}`),
]);
const { drawScene, sceneBox, INTAKE_KEY, C } = scene;

const VALVE_STATES = [["Auto", "Auto"], ["Forced Open", "Open"], ["Forced Closed", "Close"]];
const PUMP_STATES = [["Auto", "Auto"], ["Forced On", "On"], ["Forced Off", "Off"]];
const VERB = { Auto: "Reset to Auto", "Forced Open": "Force OPEN", "Forced Closed": "Force CLOSED" };
const IRRIGATION_POINT_CB = 40;

/* Linked doctypes: short code, Desk slug, and how to filter/prefill from a node. */
const REC = {
	"Reservoir Pumping Record": { ic: "RP", slug: "reservoir-pumping-record", by: { farm: "farm" } },
	"Water Transfer": { ic: "WT", slug: "water-transfer", by: { farm: "farm" } },
	"Weather Reading": { ic: "WR", slug: "weather-reading", by: { farm: "farm" } },
	"Irrigation Run Sheet": { ic: "RS", slug: "irrigation-run-sheet", by: { farm: "farm" } },
	"Irrigation Scheduler Run": { ic: "SR", slug: "irrigation-scheduler-run", by: {}, noNew: true },
	"Water Meter Reading": { ic: "WM", slug: "water-meter-reading", by: { section: "irrigation_section" } },
	"Electricity Meter Reading": { ic: "EM", slug: "electricity-meter-reading", by: { section: "irrigation_section" } },
	"Irrigation Pump Profile": { ic: "PP", slug: "irrigation-pump-profile", by: { section: "irrigation_section", farm: "farm" } },
	"Irrigation Block Balance": { ic: "BB", slug: "irrigation-block-balance", by: { block: "block" }, noNew: true },
	"Irrometer Reading": { ic: "IR", slug: "weather-reading", by: { farm: "farm" }, tm: true },
	"Irrigation Block Profile": { ic: "BP", slug: "irrigation-block-profile", by: { block: "block" }, doc: "block" },
	"Valve Event": { ic: "VE", slug: "valve-event", by: { block: "block", valve: "valve" }, noNew: true },
	"Tank And Valve": { ic: "VL", slug: "tank-and-valve", by: {}, doc: "valve", noNew: true },
};

export default {
	id: "flow",
	label: "Water flow",
	pollMs: 30000,

	mount(el, ctx) {
		this.ctx = ctx;
		this.el = el;
		this.model = null;
		this.sel = null;
		this.view = { kind: "farm" };
		this.layers = { valves: true, tensio: true, labels: true };
		this.vb = null;
		this.pop = null;
		el.innerHTML = `
${pagehead("Water flow", "Farm", "River, reservoir, pumps, valves and every block as they stand now. Click a pump, valve or tensiometer.", '<div class="wf-kpis" id="wf-kpis"></div>')}
<div class="status" id="wf-status"></div>
<div class="wf-tabs" id="wf-tabs"></div>
<div class="wf-stage">
	<div class="wf-card" id="wf-card">
		<div class="wf-tools">
			<div class="wf-grp" id="wf-layers"></div>
			<div class="wf-grp wf-right">
				<button type="button" data-zoom="in" title="Zoom in">+</button>
				<button type="button" data-zoom="out" title="Zoom out">−</button>
				<button type="button" data-zoom="fit" title="Show the whole farm">Fit</button>
			</div>
		</div>
		<svg class="wf-svg" id="wf-svg" role="img" aria-label="Isometric map of the farm's water flow"></svg>
		<div class="wf-legend">
			<span><i style="background:${scene.TILE_TINT.wet[0]}"></i>Wet</span>
			<span><i style="background:${scene.TILE_TINT.optimal[0]}"></i>Optimal</span>
			<span><i style="background:${scene.TILE_TINT.drying[0]}"></i>Drying</span>
			<span><i style="background:${scene.TILE_TINT.stressed[0]}"></i>Stressed</span>
			<span><i style="background:${scene.TILE_TINT.none[0]}"></i>No reading</span>
			<span><i class="irr"></i>Irrigating</span>
			<span><i class="ovr"></i>Override</span>
		</div>
	</div>
	<aside class="wf-panel" id="wf-panel"><div class="loading">Loading…</div></aside>
</div>`;
		this.svg = el.querySelector("#wf-svg");
		this.card = el.querySelector("#wf-card");
		this.bindCamera();
		el.querySelectorAll("[data-zoom]").forEach((b) => {
			b.addEventListener("click", () => {
				const z = b.getAttribute("data-zoom");
				if (z === "fit") this.select(null);
				else this.zoom(z === "in" ? 1 / 1.25 : 1.25);
			});
		});
		this.onDocClick = (e) => {
			if (this.pop && !this.pop.contains(e.target) && !e.target.closest(".hit")) this.closePop();
		};
		document.addEventListener("click", this.onDocClick);
		this.onResize = () => this.fit(false);
		window.addEventListener("resize", this.onResize);
		this.unsubscribe = ctx.onFilterChange(() => {
			this.sel = null;
			this.view = { kind: "farm" };
			this.vb = null;
			this.refresh();
		});
	},

	async refresh() {
		const { api, filters, shell } = this.ctx;
		const status = this.el.querySelector("#wf-status");
		let data;
		try {
			({ data } = await api.get("upande_irrigation.api.flow.fetch", { farm: filters.farm || "" }));
		} catch (err) {
			statusStrip(status, `Could not load the water flow: ${err.message}`);
			return;
		}
		if (!data) return;
		statusStrip(status, "");
		this.model = data;
		shell.setFarms(data.farms || []);
		const eyebrow = this.el.querySelector("[data-eyebrow]");
		if (eyebrow) eyebrow.textContent = data.farm || "No farm";
		if (!data.sections.length) {
			this.svg.innerHTML = "";
			this.el.querySelector("#wf-panel").innerHTML = `<div class="empty">No active Irrigation Block Profiles${data.farm ? ` on ${this.esc(data.farm)}` : ""}. Add block profiles to see the farm here.</div>`;
			this.el.querySelector("#wf-tabs").innerHTML = "";
			this.el.querySelector("#wf-kpis").innerHTML = "";
			return;
		}
		if (this.sel && !data.sections.some((s) => s.name === this.sel)) {
			this.sel = null;
			this.view = { kind: "farm" };
		}
		this.lay = layout(data);
		this.render();
		if (!this.vb) this.fit(false);
		const overrides = this.overrideCount();
		shell.setCount("flow", overrides || "");
	},

	/* ── helpers ─────────────────────────────────────────────────────── */

	esc(s) {
		return this.ctx.charts.esc(s == null ? "" : String(s));
	},
	section(name) {
		return this.model.sections.find((s) => s.name === name);
	},
	block(name) {
		for (const s of this.model.sections) {
			const b = s.blocks.find((x) => x.name === name);
			if (b) return [s, b];
		}
		return [null, null];
	},
	pumpOf(key) {
		return key === INTAKE_KEY ? this.model.intake : (this.section(key) || {}).pump;
	},
	valvesIn(section) {
		const list = section ? [this.section(section)] : this.model.sections;
		return list.flatMap((s) => s.blocks.flatMap((b) => b.valves));
	},
	overrideCount() {
		const v = Object.values(this.model.valves).filter((x) => x.override_active).length;
		const p = this.model.sections.filter((s) => s.pump.manual_state !== "Auto").length + (this.model.intake && this.model.intake.manual_state !== "Auto" ? 1 : 0);
		return v + p;
	},

	/* ── render ──────────────────────────────────────────────────────── */

	render() {
		drawScene(this.svg, this.model, this.lay, {
			selected: this.sel,
			layers: this.layers,
			onPick: (kind, key, e) => this.onPick(kind, key, e),
			onSection: (name) => this.select(name),
		});
		if (this.vb) this.setVB(this.vb);
		this.renderKpis();
		this.renderTabs();
		this.renderLayers();
		this.renderPanel();
		if (this.pop) this.fillPop();
	},

	renderKpis() {
		const m = this.model;
		const pumps = m.sections.map((s) => s.pump).concat(m.intake ? [m.intake] : []);
		const irr = m.sections.reduce((a, s) => a + s.blocks.filter((b) => b.irrigating).length, 0);
		const ov = this.overrideCount();
		const inflow = m.reservoir && m.reservoir.inflow_m3 != null ? Math.round(m.reservoir.inflow_m3).toLocaleString() : "—";
		const k = (label, value, unit, cls = "") => `<div class="wf-kpi ${cls}"><small>${label}</small><b>${value}<em>${unit}</em></b></div>`;
		this.el.querySelector("#wf-kpis").innerHTML =
			k("Inflow", inflow, inflow === "—" ? "" : "m³") +
			k("Pumps on", pumps.filter((p) => p.running).length, `of ${pumps.length}`) +
			k("Irrigating", irr, "blocks") +
			k("Overrides", ov, "", ov ? "warn" : "");
	},

	renderTabs() {
		const tabs = [[null, "Whole farm"], ...this.model.sections.map((s) => [s.name, s.label])];
		const host = this.el.querySelector("#wf-tabs");
		host.innerHTML = tabs.map(([n, l]) => `<button type="button" class="${this.sel === n ? "on" : ""}" data-s="${this.esc(n || "")}">${this.esc(l)}</button>`).join("");
		host.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => this.select(b.getAttribute("data-s") || null)));
	},

	renderLayers() {
		const host = this.el.querySelector("#wf-layers");
		host.innerHTML = [["valves", "Valves"], ["tensio", "Tensiometers"], ["labels", "Labels"]]
			.map(([k, l]) => `<button type="button" class="${this.layers[k] ? "on" : ""}" data-l="${k}">${l}</button>`).join("");
		host.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
			const k = b.getAttribute("data-l");
			this.layers[k] = !this.layers[k];
			this.render();
		}));
	},

	select(section) {
		this.sel = section;
		this.view = section ? { kind: "section", s: section } : { kind: "farm" };
		this.closePop();
		this.render();
		this.fit(true);
	},

	onPick(kind, key, e) {
		if (this.dragMoved) return;
		if (kind === "block") {
			const [s] = this.block(key);
			this.sel = s ? s.name : this.sel;
			this.view = { kind: "block", s: this.sel, b: key };
			this.render();
			return;
		}
		this.openPop(kind, key, e);
	},

	/* ── camera ──────────────────────────────────────────────────────── */

	setVB(v) {
		this.vb = v;
		this.svg.setAttribute("viewBox", `${v.x} ${v.y} ${v.w} ${v.h}`);
	},
	fit(animate) {
		if (!this.lay) return;
		const r = this.card.getBoundingClientRect();
		if (!r.width || !r.height) return;
		const ar = r.width / r.height;
		let { x, y, w, h } = sceneBox(this.lay, this.sel);
		if (w / h < ar) {
			const nw = h * ar;
			x -= (nw - w) / 2;
			w = nw;
		} else {
			const nh = w / ar;
			y -= (nh - h) / 2;
			h = nh;
		}
		const to = { x, y, w, h };
		const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
		if (!animate || !this.vb || reduce) return this.setVB(to);
		const from = { ...this.vb };
		const t0 = performance.now();
		const step = (t) => {
			const k = Math.min(1, (t - t0) / 420);
			const e = 1 - Math.pow(1 - k, 3);
			this.setVB({ x: from.x + (to.x - from.x) * e, y: from.y + (to.y - from.y) * e, w: from.w + (to.w - from.w) * e, h: from.h + (to.h - from.h) * e });
			if (k < 1) requestAnimationFrame(step);
		};
		requestAnimationFrame(step);
	},
	zoom(f, cx, cy) {
		if (!this.vb) return;
		const r = this.card.getBoundingClientRect();
		cx = cx ?? r.width / 2;
		cy = cy ?? r.height / 2;
		const px = this.vb.x + (this.vb.w * cx) / r.width;
		const py = this.vb.y + (this.vb.h * cy) / r.height;
		const w = Math.min(6000, Math.max(220, this.vb.w * f));
		const h = (this.vb.h * w) / this.vb.w;
		this.setVB({ x: px - ((px - this.vb.x) * w) / this.vb.w, y: py - ((py - this.vb.y) * h) / this.vb.h, w, h });
	},
	bindCamera() {
		this.svg.addEventListener("wheel", (e) => {
			e.preventDefault();
			const r = this.card.getBoundingClientRect();
			this.zoom(e.deltaY > 0 ? 1.1 : 1 / 1.1, e.clientX - r.left, e.clientY - r.top);
		}, { passive: false });
		this.svg.addEventListener("pointerdown", (e) => {
			if (e.target.closest(".hit") || !this.vb) return;
			this.drag = { x: e.clientX, y: e.clientY, vb: { ...this.vb } };
			this.dragMoved = false;
			this.svg.classList.add("drag");
		});
		this.onMove = (e) => {
			if (!this.drag) return;
			const r = this.card.getBoundingClientRect();
			const dx = ((e.clientX - this.drag.x) * this.vb.w) / r.width;
			const dy = ((e.clientY - this.drag.y) * this.vb.h) / r.height;
			if (Math.abs(e.clientX - this.drag.x) + Math.abs(e.clientY - this.drag.y) > 3) this.dragMoved = true;
			this.setVB({ ...this.drag.vb, x: this.drag.vb.x - dx, y: this.drag.vb.y - dy });
		};
		this.onUp = () => {
			if (!this.drag) return;
			this.drag = null;
			this.svg.classList.remove("drag");
			setTimeout(() => (this.dragMoved = false), 0);
		};
		window.addEventListener("pointermove", this.onMove);
		window.addEventListener("pointerup", this.onUp);
	},

	/* ── records ─────────────────────────────────────────────────────── */

	recUrl(dt, scope, value, isNew) {
		const meta = REC[dt];
		const field = meta.by[scope];
		const q = field && value ? `?${field}=${encodeURIComponent(value)}` : "";
		if (meta.doc && meta.doc === scope && !isNew) return `/app/${meta.slug}/${encodeURIComponent(value)}`;
		return isNew ? `/app/${meta.slug}/new${q}` : `/app/${meta.slug}${q}`;
	},
	records(scope, value, title = "Records", only = null) {
		const all = this.model.records || {};
		const recs = scope === "farm" ? all.farm || {} : (all[scope] || {})[value] || {};
		const farm = this.model.farm;
		const rows = Object.entries(recs).filter(([dt]) => !only || only.includes(dt));
		if (!rows.length) return "";
		return `<div class="wf-recs"><div class="wf-sub">${title}</div>${rows.map(([dt, r]) => {
			const meta = REC[dt] || { ic: "··", slug: "" };
			const filterScope = meta.by[scope] ? scope : "farm";
			const filterVal = filterScope === "farm" ? farm : value;
			const open = `<a href="${this.recUrl(dt, filterScope, filterVal, false)}" target="_blank" rel="noopener">Open</a>`;
			const add = meta.noNew || (meta.tm && !this.model.can_control) ? "" : meta.tm
				? `<a href="#" data-logtm="${this.esc(value)}">+ Log</a>`
				: `<a href="${this.recUrl(dt, filterScope, filterVal, true)}" target="_blank" rel="noopener">+ Log</a>`;
			return `<div class="wf-rec"><span class="ic">${meta.ic}</span><div class="nm">${this.esc(dt)}<small>${this.esc(r.date)} · ${this.esc(r.summary)}</small></div>${open}${add}</div>`;
		}).join("")}</div>`;
	},
	bindRecords(host) {
		host.querySelectorAll("[data-logtm]").forEach((a) => a.addEventListener("click", (e) => {
			e.preventDefault();
			e.stopPropagation();
			this.openPop("tm", a.getAttribute("data-logtm"), e, true);
		}));
	},

	/* ── side panel ──────────────────────────────────────────────────── */

	seg(states, current, attr) {
		return `<div class="wf-mode">${states.map(([v, l]) => `<button type="button" class="${current === v ? "on" : ""}" ${attr}="${v}">${l}</button>`).join("")}</div>`;
	},
	stateLine(on, a, b) {
		return `<div class="wf-state"><i style="background:${on ? C.water : C.faint}"></i>${on ? a : b}</div>`;
	},
	bulkBar(scope = null) {
		if (!this.model.can_control || !this.valvesIn(scope).length) return "";
		return `<div class="wf-bulk"><button type="button" class="btn ghost" data-bulk="Auto">Reset to Auto</button><button type="button" class="btn ghost" data-bulk="Forced Open">Open all</button><button type="button" class="btn danger" data-bulk="Forced Closed">Close all</button></div>`;
	},

	renderPanel() {
		const host = this.el.querySelector("#wf-panel");
		const m = this.model;
		const v = this.view;
		let h = "";
		if (v.kind === "farm") {
			const irr = m.sections.reduce((a, s) => a + s.blocks.filter((b) => b.irrigating).length, 0);
			h = `<div class="eyebrow">${this.esc(m.farm)}</div><h3>Farm</h3><p class="wf-s">${irr} blocks irrigating · ${this.valvesIn().length} valves</p>
			${m.can_control && this.valvesIn().length ? `<div class="wf-sub">All valves</div>${this.bulkBar()}` : ""}
			<div class="wf-sub">Pumps &amp; sections</div><div class="wf-scroll">
			${m.intake ? `<div class="wf-row" data-pump="${INTAKE_KEY}"><i style="background:${m.intake.running ? C.water : C.faint}"></i><div class="meta"><b>Main pump</b><small>${m.intake.running ? "on" : "off"} · river → reservoir</small></div><span class="go">›</span></div>` : ""}
			${m.sections.map((s) => {
				const n = s.blocks.filter((b) => b.irrigating).length;
				const ov = s.blocks.flatMap((b) => b.valves).filter((x) => (m.valves[x] || {}).override_active).length + (s.pump.manual_state !== "Auto" ? 1 : 0);
				return `<div class="wf-row" data-s="${this.esc(s.name)}"><i style="background:${s.pump.running ? C.water : C.faint}"></i><div class="meta"><b>${this.esc(s.label)}</b><small>${s.pump.profile ? (s.pump.running ? "pump on" : "pump off") : "no Pump Profile"} · ${n} irrigating${ov ? ` · <span class="warn">${ov} override${ov > 1 ? "s" : ""}</span>` : ""} · from ${s.source.toLowerCase()}</small></div><span class="go">›</span></div>`;
			}).join("")}
			${this.records("farm", m.farm, "Farm records")}</div>`;
		} else if (v.kind === "section") {
			const s = this.section(v.s);
			const p = s.pump;
			h = `<a class="wf-back" href="#" data-back>‹ Farm</a><div class="eyebrow">Section · from ${s.source.toLowerCase()}</div><h3>${this.esc(s.label)}</h3>
			<p class="wf-s">${s.blocks.length} blocks · ${s.area_ha} ha · ${this.valvesIn(s.name).length} valves</p>
			<div class="wf-row" data-pump="${this.esc(s.name)}"><i style="background:${p.running ? C.water : C.faint}"></i><div class="meta"><b>Pump · ${this.esc(p.label)}</b><small>${p.profile ? "switch it or log its meters" : "no Pump Profile"}</small></div><span class="go">›</span></div>${this.stateLine(p.running, `Running${p.flow ? ` · ${p.flow} m³/h` : ""}`, "Stopped")}
			${p.profile && m.can_control ? this.seg(PUMP_STATES, p.manual_state, "data-pmode") : p.profile ? "" : '<p class="wf-note">No Irrigation Pump Profile for this section — add one to switch its pump.</p>'}
			<div class="wf-sub">Valves</div>${this.bulkBar(s.name)}
			<div class="wf-scroll">${s.blocks.filter((b) => b.valves.length).flatMap((b) => b.valves.map((vn) => this.valveRow(b, vn))).join("") || '<p class="wf-s">No valves on record in this section.</p>'}
			${this.records("section", s.name, "Section records")}</div>`;
		} else {
			const [s, b] = this.block(v.b);
			if (!b) {
				this.view = { kind: "farm" };
				return this.renderPanel();
			}
			const t = b.tension;
			const band = tensionBand(t ? t.d30 : null);
			h = `<a class="wf-back" href="#" data-back>‹ ${this.esc(s.label)}</a><div class="eyebrow">Block · ${this.esc(s.label)}</div><h3>${this.esc(b.group ? `${b.group} ${b.label}` : b.label)}</h3><p class="wf-s">${b.area_ha} ha</p>
			${b.valves.length ? b.valves.map((vn) => this.valveRow(b, vn, true)).join("") : '<p class="wf-note">No valve on record for this block.</p>'}
			<div class="wf-sub">Tensiometer</div>
			<div class="wf-r"><span>30 cm</span><b style="color:${band.color}">${t ? `${t.d30} cb · ${band.label}` : "—"}</b></div>
			<div class="wf-r"><span>60 cm</span><b>${t && t.d60 ? `${t.d60} cb` : "—"}</b></div>
			<div class="wf-r"><span>Read</span><b>${t ? this.esc(t.date) : "never"}</b></div>
			<div class="wf-r"><span>Balance</span><b>${b.balance ? `${b.balance.depletion_mm} of ${b.balance.raw_mm} mm used` : "—"}</b></div>
			<div class="wf-r"><span>Runs today</span><b>${b.runs.length ? b.runs.map((r) => `${this.esc(r.shift.split(" - ").pop())} ${this.ctx.charts.fmtClock(r.start)} · ${this.esc(r.status)}`).join("<br>") : "—"}</b></div>
			<div class="wf-bulk"><button type="button" class="btn ghost" data-tm="${this.esc(b.name)}">Tensiometer details</button></div>
			<div class="wf-scroll">${this.records("block", b.name, "Block records")}</div>`;
		}
		// Keep the list where the operator scrolled it, unless they moved to another node.
		const key = JSON.stringify(this.view);
		const oldScroll = host.querySelector(".wf-scroll");
		const keep = this.panelKey === key && oldScroll ? oldScroll.scrollTop : 0;
		this.panelKey = key;
		host.innerHTML = h;
		const sc = host.querySelector(".wf-scroll");
		if (sc && keep) sc.scrollTop = keep;
		this.bindPanel(host);
	},

	valveRow(b, vn, big = false) {
		const v = this.model.valves[vn] || {};
		const open = v.effective_state === "ON";
		const sub = `${open ? (b.irrigating ? "open · flowing" : "open · no pressure") : "closed"}${v.override_active ? " · override" : ""}`;
		const ctl = this.model.can_control ? this.seg(VALVE_STATES, v.manual_state || "Auto", `data-v="${this.esc(vn)}" data-vmode`) : "";
		return `<div class="wf-vrow${big ? " big" : ""}"><i style="background:${open ? C.water : "#dcdad3"}"></i><div class="nm">${this.esc(big ? v.label : `${b.group ? `${b.group} ` : ""}${b.label}`)}<small>${sub}</small></div>${ctl}</div>`;
	},

	bindPanel(host) {
		host.querySelectorAll("[data-s]").forEach((e) => e.addEventListener("click", () => this.select(e.getAttribute("data-s"))));
		host.querySelectorAll("[data-pump]").forEach((e) => e.addEventListener("click", (ev) => {
			ev.stopPropagation();
			this.openPop("pump", e.getAttribute("data-pump"), ev);
		}));
		const back = host.querySelector("[data-back]");
		if (back) back.addEventListener("click", (e) => {
			e.preventDefault();
			this.select(this.view.kind === "block" ? this.view.s : null);
		});
		host.querySelectorAll("[data-bulk]").forEach((b) => b.addEventListener("click", () => {
			const scope = this.view.kind === "section" ? this.view.s : null;
			const names = this.valvesIn(scope);
			this.bulk(b.getAttribute("data-bulk"), names, scope ? `${this.section(scope).label} section` : `the whole of ${this.model.farm}`);
		}));
		host.querySelectorAll("[data-pmode]").forEach((b) => b.addEventListener("click", () => this.setPump(this.view.s, b.getAttribute("data-pmode"))));
		host.querySelectorAll("[data-vmode]").forEach((b) => b.addEventListener("click", () => this.setValve(b.getAttribute("data-v"), b.getAttribute("data-vmode"))));
		host.querySelectorAll("[data-tm]").forEach((b) => b.addEventListener("click", (e) => {
			e.stopPropagation();
			this.openPop("tm", b.getAttribute("data-tm"), e);
		}));
		this.bindRecords(host);
	},

	/* ── popups ──────────────────────────────────────────────────────── */

	openPop(kind, key, evt, logOpen = false) {
		this.closePop();
		const r = this.card.getBoundingClientRect();
		this.popAt = evt && evt.clientX != null ? { x: evt.clientX - r.left, y: evt.clientY - r.top } : { x: r.width / 2, y: 80 };
		this.popFor = { kind, key, logOpen };
		this.pop = document.createElement("div");
		this.pop.className = "wf-pop";
		this.card.appendChild(this.pop);
		this.fillPop();
	},
	closePop() {
		if (this.pop) this.pop.remove();
		this.pop = null;
		this.popFor = null;
	},
	placePop() {
		const r = this.card.getBoundingClientRect();
		const w = this.pop.offsetWidth;
		const h = this.pop.offsetHeight;
		let x = this.popAt.x + 14;
		let y = this.popAt.y - 20;
		if (x + w > r.width - 12) x = this.popAt.x - w - 14;
		if (y + h > r.height - 12) y = r.height - h - 12;
		x = Math.min(x, r.width - w - 12); // opened from the side panel: keep it inside the map card
		this.pop.style.left = `${Math.max(12, x)}px`;
		this.pop.style.top = `${Math.max(12, y)}px`;
	},
	fillPop() {
		const { kind, key } = this.popFor;
		// A poll re-renders the popup: keep whatever the operator was typing.
		const typed = {};
		const oldForm = this.pop.querySelector(".wf-log");
		if (oldForm && !oldForm.hidden) {
			this.popFor.logOpen = true;
			typed.values = {};
			oldForm.querySelectorAll("input[name]").forEach((i) => (typed.values[i.name] = i.value));
			typed.focus = document.activeElement && oldForm.contains(document.activeElement) ? document.activeElement.name : null;
		}
		const m = this.model;
		const can = m.can_control;
		let h = '<button type="button" class="wf-x" aria-label="Close">×</button>';
		if (kind === "pump") {
			const p = this.pumpOf(key);
			if (!p) return this.closePop();
			const s = key === INTAKE_KEY ? null : this.section(key);
			h += `<div class="eyebrow">${key === INTAKE_KEY ? "Main pump · river → reservoir" : `Section pump · ${this.esc(s.label)}`}</div><h4>${this.esc(p.label)}</h4>
			<p class="wf-s">Draws from ${this.esc(key === INTAKE_KEY ? "the river" : s.source === "River" ? "the river" : "the reservoir")}</p>
			${this.stateLine(p.running, "Running", "Stopped")}
			${p.profile && can ? this.seg(PUMP_STATES, p.manual_state, "data-pmode") : ""}
			<div class="wf-r"><span>Flow</span><b>${p.flow ? `${p.flow} m³/h` : "—"}</b></div>
			<div class="wf-r"><span>Window today</span><b>${p.windows_today.length ? p.windows_today.map((w) => w.join("–")).join(", ") : "none"}</b></div>
			<div class="wf-r"><span>Schedule now</span><b>${p.scheduled ? "on" : "off"}</b></div>
			${p.manual_state !== "Auto" ? `<p class="wf-note">Manual override · ${p.manual_state === "Forced On" ? "forced on" : "forced off"}. It stays until reset to Auto.</p>` : ""}
			${!p.profile ? '<p class="wf-note">No Irrigation Pump Profile — add one to switch this pump and log its meters.</p>' : ""}
			${p.profile && can ? this.pumpLogForm(key === INTAKE_KEY) : ""}
			${key === INTAKE_KEY ? this.records("farm", m.farm) : this.records("section", key)}`;
		} else if (kind === "valve") {
			const v = m.valves[key];
			if (!v) return this.closePop();
			const [s, b] = this.block(v.block);
			const open = v.effective_state === "ON";
			h += `<div class="eyebrow">Valve · ${this.esc(s ? s.label : "")}</div><h4>${this.esc(v.label)}</h4><p class="wf-s">${this.esc(b ? `${b.group ? `${b.group} ` : ""}${b.label} · ${b.area_ha} ha` : v.block)}</p>
			${this.stateLine(open, b && b.irrigating ? "Open · water flowing" : "Open · no pressure, pump off", "Closed")}
			${can ? this.seg(VALVE_STATES, v.manual_state || "Auto", `data-v="${this.esc(key)}" data-vmode`) : ""}
			<div class="wf-r"><span>Schedule</span><b>${this.esc(v.schedule_state || "OFF")}${v.schedule_ends_at ? ` · ends ${this.ctx.charts.fmtClock(v.schedule_ends_at)}` : v.next_scheduled_at ? ` · next ${this.ctx.charts.fmtDayClock(v.next_scheduled_at)}` : ""}</b></div>
			${v.override_active ? '<p class="wf-note">Override stays until reset to Auto.</p>' : ""}
			${this.records("valve", key)}`;
		} else if (kind === "tm") {
			const [s, b] = this.block(key);
			if (!b) return this.closePop();
			const t = b.tension;
			h += `<div class="eyebrow">Tensiometer · ${this.esc(s.label)}</div><h4>${this.esc(b.group ? `${b.group} ${b.label}` : b.label)}</h4>`;
			if (t) {
				const b30 = tensionBand(t.d30);
				const b60 = tensionBand(t.d60);
				h += `<p class="wf-s">Read ${this.esc(t.date)}</p><div class="wf-depths">
				<div><small>30 cm</small><b style="color:${b30.color}">${t.d30}</b> cb</div>
				<div><small>60 cm</small><b style="color:${b60.color}">${t.d60 ?? "—"}</b>${t.d60 ? " cb" : ""}</div></div>${this.spark(t.trend)}
				<p class="wf-s small">Last ${t.trend.length} readings at 30 cm · dashed line = ${IRRIGATION_POINT_CB} cb irrigation point</p>`;
			} else {
				h += '<p class="wf-s">No reading on record.</p>';
			}
			if (can) {
				h += `<form class="wf-log" ${this.popFor.logOpen ? "" : "hidden"}><label>30 cm <input name="d30" type="number" min="1" max="200" step="1" required></label><label>60 cm <input name="d60" type="number" min="0" max="200" step="1"></label><button class="btn" type="submit">Save</button></form>
				<div class="wf-bulk"><button type="button" class="btn" data-logopen ${this.popFor.logOpen ? "hidden" : ""}>Log reading</button></div>`;
			}
			h += this.records("block", key, "Records", ["Irrometer Reading"]);
		} else if (kind === "reservoir") {
			const r = m.reservoir || {};
			h += `<div class="eyebrow">Reservoir · ${this.esc(m.farm)}</div><h4>Reservoir</h4><p class="wf-s">Filled from the river by the main pump</p>
			<div class="wf-r"><span>Inflow</span><b>${r.inflow_m3 != null ? `${Math.round(r.inflow_m3).toLocaleString()} m³ · ${this.esc(r.inflow_date)}` : "none recorded"}</b></div>
			<div class="wf-r"><span>From</span><b>${this.esc(r.inflow_source || "—")}</b></div>
			<div class="wf-r"><span>Drawn now</span><b>${r.draw_m3_hr ? `${r.draw_m3_hr} m³/h` : "nothing"}</b></div>
			<p class="wf-s small">No record holds the reservoir level, so none is shown.</p>
			${this.records("farm", m.farm)}`;
		}
		this.pop.innerHTML = h;
		this.pop.querySelector(".wf-x").addEventListener("click", () => this.closePop());
		this.pop.querySelectorAll("[data-pmode]").forEach((b) => b.addEventListener("click", () => this.setPump(key, b.getAttribute("data-pmode"))));
		this.pop.querySelectorAll("[data-vmode]").forEach((b) => b.addEventListener("click", () => this.setValve(b.getAttribute("data-v"), b.getAttribute("data-vmode"))));
		const lo = this.pop.querySelector("[data-logopen]");
		const form = this.pop.querySelector(".wf-log");
		if (form && typed.values) {
			Object.entries(typed.values).forEach(([k, v]) => {
				if (form[k] && v !== "") form[k].value = v;
			});
		}
		if (form && typed.focus) form[typed.focus].focus();
		if (lo && form) lo.addEventListener("click", () => {
			this.popFor.logOpen = true;
			form.hidden = false;
			lo.hidden = true;
			form.querySelector("input").focus();
			this.placePop();
		});
		if (form) form.addEventListener("submit", (e) => {
			e.preventDefault();
			if (kind === "pump") this.logPump(key, form);
			else this.logReading(key, form);
		});
		this.bindRecords(this.pop);
		this.placePop();
	},

	/* The main pump logs a transfer (times + stop readings; starts come from the
	 * last transfer). A section pump logs its two meters as read now. */
	pumpLogForm(intake) {
		const open = this.popFor.logOpen;
		const fields = intake
			? `<label>Date <input name="date" type="date" value="${new Date().toISOString().slice(0, 10)}" required></label>
			<label>Start <input name="start" type="time" required></label><label>Stop <input name="stop" type="time" required></label>
			<label>Water meter at stop <input name="water" type="number" min="0" step="any"></label>
			<label>Electricity meter at stop <input name="elec" type="number" min="0" step="any"></label>`
			: `<label>Water meter <input name="water" type="number" min="0" step="any"></label>
			<label>Electricity meter <input name="elec" type="number" min="0" step="any"></label>`;
		const note = intake
			? "Start readings are taken from the last transfer. Hours, m³ and kWh are worked out with the pump's meter factors."
			: "Type what the meters show now. The previous reading and the meter factor come from the pump.";
		return `<form class="wf-log" ${open ? "" : "hidden"}>${fields}<p class="wf-s small">${note}</p><button class="btn" type="submit">Save</button></form>
		<div class="wf-bulk"><button type="button" class="btn" data-logopen ${open ? "hidden" : ""}>${intake ? "Log transfer" : "Log meter reading"}</button></div>`;
	},

	spark(trend) {
		if (!trend || trend.length < 2) return "";
		const max = Math.max(60, ...trend);
		const W = 214;
		const step = W / (trend.length - 1);
		const y = (v) => 46 - (v / max) * 40;
		const pts = trend.map((v, i) => `${(4 + i * (step - 1.2)).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
		return `<svg class="wf-spark" viewBox="0 0 ${W} 52" width="${W}" height="52" aria-hidden="true">
		<line x1="0" x2="${W}" y1="${y(IRRIGATION_POINT_CB)}" y2="${y(IRRIGATION_POINT_CB)}" stroke="var(--ui-hot)" stroke-dasharray="3 3" opacity=".5"/>
		<polyline points="${pts}" fill="none" stroke="${C.water}" stroke-width="2" stroke-linejoin="round"/>
		${trend.map((v, i) => `<circle cx="${(4 + i * (step - 1.2)).toFixed(1)}" cy="${y(v).toFixed(1)}" r="2.2" fill="${C.water}"/>`).join("")}</svg>`;
	},

	/* ── writes ──────────────────────────────────────────────────────── */

	async write(method, args, okMsg) {
		const status = this.el.querySelector("#wf-status");
		const busy = this.el.querySelectorAll(".wf-mode button, .wf-bulk button, .wf-log button");
		busy.forEach((b) => (b.disabled = true));
		try {
			await this.ctx.api.post(method, args);
			if (okMsg) statusStrip(status, okMsg, "ok");
			await this.refresh();
			return true;
		} catch (err) {
			statusStrip(status, `${err.message}`);
			busy.forEach((b) => (b.disabled = false));
			if (this.pop) {
				let note = this.pop.querySelector(".wf-err");
				if (!note) {
					note = document.createElement("p");
					note.className = "wf-note wf-err";
					(this.pop.querySelector(".wf-log") || this.pop.querySelector(".wf-mode") || this.pop.lastElementChild).after(note);
				}
				note.textContent = err.message;
				this.placePop();
			}
			return false;
		}
	},
	setValve(valve, state) {
		return this.write("upande_irrigation.api.valves.set_override", { valve, state });
	},
	setPump(key, state) {
		const p = this.pumpOf(key);
		if (!p || !p.profile) return;
		return this.write("upande_irrigation.api.flow.set_pump_override", { pump_profile: p.profile, state });
	},
	async logReading(block, form) {
		const d30 = form.d30.value;
		const d60 = form.d60.value;
		if (!d30) return;
		const ok = await this.write("upande_irrigation.api.flow.log_irrometer", { block, d30, d60 }, "Tensiometer reading saved.");
		if (ok && this.popFor) this.popFor.logOpen = false;
	},
	async logPump(key, form) {
		const p = this.pumpOf(key);
		if (!p || !p.profile) return;
		const v = (n) => (form[n] ? form[n].value : "");
		let ok;
		if (key === INTAKE_KEY) {
			if (!v("start") || !v("stop") || (!v("water") && !v("elec"))) return;
			ok = await this.write("upande_irrigation.api.flow.log_transfer",
				{ pump: p.profile, date: v("date"), start_time: v("start"), stop_time: v("stop"), water_stop: v("water"), elec_stop: v("elec") },
				"Transfer saved.");
		} else {
			if (!v("water") && !v("elec")) return;
			ok = await this.write("upande_irrigation.api.flow.log_meter", { pump: p.profile, water: v("water"), electricity: v("elec") }, "Meter reading saved.");
		}
		if (ok && this.popFor) this.popFor.logOpen = false;
	},
	bulk(state, names, what) {
		if (!names.length) return;
		const verb = VERB[state];
		const veil = document.createElement("div");
		veil.className = "wf-veil";
		veil.innerHTML = `<div class="wf-dlg" role="dialog" aria-modal="true"><h4>${verb}</h4><p>${verb} <b>${names.length} valve${names.length === 1 ? "" : "s"}</b> — ${this.esc(what)}?</p>
		<div class="wf-bulk end"><button type="button" class="btn ghost" data-c>Cancel</button><button type="button" class="btn ${state === "Forced Closed" ? "danger" : ""}" data-o>${verb}</button></div></div>`;
		this.card.appendChild(veil);
		const close = () => veil.remove();
		veil.querySelector("[data-c]").addEventListener("click", close);
		veil.querySelector("[data-o]").addEventListener("click", async () => {
			close();
			await this.write("upande_irrigation.api.valves.set_override_bulk", { state, valves: JSON.stringify(names) }, `${verb}: ${names.length} valve${names.length === 1 ? "" : "s"} — ${what}.`);
		});
		veil.querySelector("[data-o]").focus();
	},

	unmount() {
		if (this.unsubscribe) this.unsubscribe();
		document.removeEventListener("click", this.onDocClick);
		window.removeEventListener("resize", this.onResize);
		window.removeEventListener("pointermove", this.onMove);
		window.removeEventListener("pointerup", this.onUp);
		this.closePop();
	},
};
