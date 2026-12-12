/* Data entry: every manual irrigation record type as a tab of the "Data entry"
 * job — a filtered table, a New button, and a side panel that opens the record
 * in place (upande_irrigation.api.entry: types / list_rows / save / act).
 *
 * The screen is generic: which fields a tab lists, filters and edits, the user's
 * rights and whether the tab is read-only, add-only or submittable all come from
 * entry.types(), fetched once per page load. The views are built from a static
 * list of tab ids so the shell can register them before that call returns; a tab
 * the site does not have says so.
 *
 * Rules the panel keeps (the server enforces them too):
 * - a submitted record opens read-only, with Cancel when the tab allows it and
 *   the user may; a saved draft of a submittable tab offers Submit;
 * - add-only tabs (valve events) take new records; existing ones open read-only;
 * - child rows from a device (weather irrometer rows whose source is not Manual)
 *   are shown read-only, cannot be removed and are sent back unchanged;
 * - unsaved panel edits are confirmed before the panel closes, another row
 *   opens, the filters change or the user leaves the tab.
 *
 * No poll: a refresh would throw away figures being typed.
 */

import { pagehead, statusStrip, icon } from "./shell.js";

/* Pure helpers live in their own module so node --test can load them. Carry
 * the page's ?v= token so a deploy is not served a stale copy (see shell.js). */
const V = new URL(import.meta.url).search;
const { filterQuery, collectForm, formValue, inputValue, isLockedRow, cellText, panelMode, rowControls, staleGuard, panelNote } = await import(
	`./entry.js${V}`
);

const M = "upande_irrigation.api.entry.";
const PAGE = 500; /* list_rows' cap; the shell's TablePager pages it on screen */

/* Same ids and order as the shell's NAV "Data entry" job. */
export const ENTRY_TABS = [
	["weather", "Weather"],
	["transfers", "Water transfers"],
	["water_meters", "Water meters"],
	["electricity", "Electricity"],
	["valves", "Valve events"],
	["run_sheets", "Run sheets"],
	["expected_rain", "Expected rain"],
	["reservoir", "Reservoir pumping"],
	["sensors", "Sensors"],
	["pumps", "Pumps"],
	["blocks", "Blocks"],
	["stages", "Season stages"],
	["shifts", "Shifts"],
];

let typesPromise = null;
function loadTypes(api) {
	if (!typesPromise) {
		typesPromise = api.get(`${M}types`).then(({ data }) => data || []);
		typesPromise.catch(() => (typesPromise = null)); /* a failed load may be retried */
	}
	return typesPromise;
}

const pad = (n) => String(n).padStart(2, "0");
function nowParts() {
	const d = new Date();
	return { date: `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`, time: `${pad(d.getHours())}:${pad(d.getMinutes())}` };
}
const slug = (dt) => String(dt || "").toLowerCase().replace(/ /g, "-");
const options = (f) => String(f.options || "").split("\n");

export function entryViews() {
	return ENTRY_TABS.map(([tab, label]) => makeView(tab, label));
}

function makeView(tabId, label) {
	return {
		id: `entry-${tabId}`,
		label,
		pollMs: 0,

		mount(el, ctx) {
			this.ctx = ctx;
			this.el = el;
			this.tab = null;
			this.rows = [];
			this.tabFilters = {};
			this.doc = undefined; /* undefined: panel closed; null: a new record */
			this.snapshot = "";
			this.linkTimers = new Map();
			/* Request counters: only the latest list / suggestion response is applied,
			 * so a slow older answer cannot overwrite a newer one. */
			this.loadSeq = 0;
			this.linkSeq = new Map();
			this.alive = true;
			this.onUnload = (e) => {
				if (this.isDirty()) {
					e.preventDefault();
					e.returnValue = "";
				}
			};
			window.addEventListener("beforeunload", this.onUnload);
			/* #entry-<tab>?new=1 (Setup's New links) opens a new record once */
			this.wantNew = /[?&]new=1\b/.test(location.hash);
			if (this.wantNew) history.replaceState(null, "", `#${this.id}`);

			el.innerHTML = `
${pagehead(label, "Data entry", "", `<span class="list__meta" data-e="count"></span><span data-e="new"></span>`)}
<div class="status" data-e="status"></div>
<div data-e="missing"></div>
<div class="card" data-e="filters" hidden></div>
<div data-e="body"><div class="loading">Loading…</div></div>
<div class="guide" data-e="panel" hidden style="pointer-events:none"></div>`;
			this.$ = (k) => el.querySelector(`[data-e="${k}"]`);
		},

		status(msg, kind) {
			statusStrip(this.$("status"), msg, kind);
		},

		/* ── leaving / discarding ────────────────────────────────────────── */

		isDirty() {
			if (this.doc === undefined || !this.panelEditable) return false;
			try {
				return JSON.stringify(this.readPanel()) !== this.snapshot;
			} catch (e) {
				return true;
			}
		},

		mayDiscard() {
			if (!this.isDirty()) return true;
			const what = this.doc && this.doc.name ? this.doc.name : `the new ${label.toLowerCase()} record`;
			return window.confirm(`Unsaved changes to ${what} will be lost. Continue?`);
		},

		/* Asked by the shell before it switches to another view. */
		canLeave() {
			return this.mayDiscard();
		},

		/* ── list ────────────────────────────────────────────────────────── */

		/* The shell calls refresh() bare on a sidebar filter change or the
		 * topbar Refresh; `confirmed` is passed by callers that already asked. */
		async refresh(confirmed) {
			const { api } = this.ctx;
			if (!this.tab) {
				let types;
				try {
					types = await loadTypes(api);
				} catch (err) {
					this.status(`Could not load the data entry tabs: ${err.message}`);
					return;
				}
				if (!this.alive) return;
				this.tab = types.find((t) => t.tab === tabId) || null;
				if (!this.tab) {
					this.$("body").innerHTML = `<div class="card"><div class="empty">${this.ctx.charts.esc(label)} is not available on this site.</div></div>`;
					return;
				}
				if (!this.tab.can_read) {
					this.$("body").innerHTML = `<div class="card"><div class="empty">You do not have access to ${this.ctx.charts.esc(this.tab.doctype)}.</div></div>`;
					this.tab = null; /* asked again on the next refresh */
					return;
				}
				this.renderChrome();
			}
			if (confirmed !== true) {
				if (!this.mayDiscard()) {
					this.status("Not reloaded — save or undo the changes in the panel first. The list shown is not filtered by the new choice.", "warn");
					return;
				}
				if (this.isDirty()) this.closePanel(true);
			}
			await this.load();
			if (this.wantNew) {
				this.wantNew = false;
				if (this.tab.can_create && !this.tab.read_only) this.openNew();
			}
		},

		async load() {
			const { api, filters } = this.ctx;
			const q = { ...filterQuery(this.tab, filters, this.tabFilters), page_length: PAGE };
			const body = this.$("body");
			const seq = ++this.loadSeq;
			try {
				const { data } = await api.get(`${M}list_rows`, q);
				if (!this.alive || seq !== this.loadSeq) return;
				this.rows = (data && data.rows) || [];
				this.total = (data && data.total) || 0;
				this.renderMissing(data && data.missing_days);
				this.renderTable(body);
			} catch (err) {
				if (!this.alive || seq !== this.loadSeq) return;
				this.status(`Could not load ${label.toLowerCase()}: ${err.message}`);
			}
		},

		renderChrome() {
			const { charts } = this.ctx;
			const esc = charts.esc;
			const t = this.tab;
			const sub = [
				t.read_only ? "Read-only: these records come from devices." : "",
				t.append_only ? "Add-only: a logged event cannot be changed." : "",
				t.single ? `Rows of ${t.doctype}.` : "", /* plain text: escaped once below */
				t.date_field ? "" : "Not filtered by the period.",
				t.farm_field ? "" : "Not filtered by farm.",
			]
				.filter(Boolean)
				.join(" ");
			const subEl = this.el.querySelector(".pagehead__sub");
			if (subEl) subEl.textContent = sub;
			else if (sub) this.el.querySelector(".pagehead > div").insertAdjacentHTML("beforeend", `<p class="pagehead__sub">${esc(sub)}</p>`);

			if (t.can_create && !t.read_only) {
				this.$("new").innerHTML = `<button class="btn" type="button">${icon("check")}New</button>`;
				this.$("new").firstElementChild.addEventListener("click", () => this.openNew());
			}

			const fl = this.$("filters");
			if (!t.filters.length) return;
			fl.hidden = false;
			fl.innerHTML = `<div class="entry">${t.filters.map((f) => `<div><label>${esc(f.label)}</label>${this.filterInput(f)}</div>`).join("")}</div>`;
			fl.querySelectorAll("[data-filter]").forEach((inp) => {
				const prev = () => this.tabFilters[inp.dataset.filter] ?? "";
				inp.addEventListener("change", () => {
					if (!this.mayDiscard()) {
						inp.value = prev();
						return;
					}
					this.closePanel(true);
					const v = inp.value;
					const f = t.filters.find((x) => x.fieldname === inp.dataset.filter);
					this.tabFilters[inp.dataset.filter] = f && f.fieldtype === "Check" && v !== "" ? Number(v) : v;
					this.status("");
					this.load();
				});
			});
			this.bindLinks(fl);
		},

		filterInput(f) {
			const esc = this.ctx.charts.esc;
			const a = `data-filter="${esc(f.fieldname)}" aria-label="${esc(f.label)}"`;
			if (f.fieldtype === "Check") return `<select class="select" ${a}><option value="">All</option><option value="1">Yes</option><option value="0">No</option></select>`;
			if (f.fieldtype === "Select")
				return `<select class="select" ${a}><option value="">All</option>${options(f)
					.filter(Boolean)
					.map((o) => `<option value="${esc(o)}">${esc(o)}</option>`)
					.join("")}</select>`;
			return `<input class="input" type="text" ${a} ${this.linkAttrs(f)}>`;
		},

		renderMissing(days) {
			const host = this.$("missing");
			if (tabId !== "weather") return;
			const { charts, filters } = this.ctx;
			if (!filters.farm) {
				host.innerHTML = '<p class="list__meta">Pick a farm in the sidebar to see the days with no weather reading.</p>';
				return;
			}
			const list = days || [];
			if (!list.length) {
				host.innerHTML = "";
				return;
			}
			const shown = list.slice(0, 14).map((d) => charts.fmtDate(d)).join(", ");
			statusStrip(host, `No weather reading for ${filters.farm} on ${list.length} day${list.length === 1 ? "" : "s"}: ${shown}${list.length > 14 ? ` and ${list.length - 14} more` : ""}`, "hot");
		},

		renderTable(body) {
			const { charts } = this.ctx;
			const esc = charts.esc;
			const t = this.tab;
			const cols = t.columns;
			const status = t.submittable;
			this.$("count").textContent =
				this.total > this.rows.length ? `${this.rows.length} of ${this.total} — narrow the filters to see the rest` : `${this.total} record${this.total === 1 ? "" : "s"}`;
			if (!this.rows.length) {
				body.innerHTML = `<div class="card"><div class="empty">No ${esc(label.toLowerCase())} for these filters.</div></div>`;
				return;
			}
			const isNum = (f) => ["Float", "Int", "Percent", "Currency"].includes(f.fieldtype);
			body.innerHTML = `<div class="card"><div class="tablewrap scroll"><table class="table">
	<thead><tr>${cols.map((c) => `<th${isNum(c) ? ' class="num"' : ""}>${esc(c.label)}</th>`).join("")}${status ? "<th>Status</th>" : ""}</tr></thead>
	<tbody>${this.rows
		.map(
			(r, i) => `<tr data-i="${i}" style="cursor:pointer" tabindex="0">${cols
				.map((c) => `<td${isNum(c) ? ' class="num"' : ""}>${esc(cellText(c.fieldtype, r[c.fieldname]))}</td>`)
				.join("")}${status ? `<td>${this.docstatusChip(r.docstatus)}</td>` : ""}</tr>`
		)
		.join("")}</tbody>
</table></div></div>`;
			body.querySelectorAll("tr[data-i]").forEach((tr) => {
				const open = () => this.openRow(this.rows[Number(tr.dataset.i)]);
				tr.addEventListener("click", open);
				tr.addEventListener("keydown", (e) => {
					if (e.key === "Enter") open();
				});
			});
		},

		docstatusChip(ds) {
			const n = Number(ds || 0);
			if (n === 1) return '<span class="sev lo">Submitted</span>';
			if (n === 2) return '<span class="sev hi">Cancelled</span>';
			return '<span class="sev mo">Draft</span>';
		},

		/* ── panel ───────────────────────────────────────────────────────── */

		openNew() {
			if (!this.mayDiscard()) return;
			const { filters } = this.ctx;
			const t = this.tab;
			const doc = {};
			const now = nowParts();
			t.form.forEach((f) => {
				if (f.fieldname === t.farm_field && f.options === "Farm" && filters.farm) doc[f.fieldname] = filters.farm;
				if (f.fieldname === t.date_field && f.fieldtype === "Date") doc[f.fieldname] = now.date;
				if (f.fieldname === t.date_field && f.fieldtype === "Datetime") doc[f.fieldname] = `${now.date} ${now.time}:00`;
			});
			if (t.child && !t.single) doc[t.child] = [];
			this.renderPanel(null, doc);
		},

		async openRow(row) {
			if (!row) return;
			if (this.doc && this.doc.name === row.name) return;
			if (!this.mayDiscard()) return;
			const t = this.tab;
			/* A Single's table row and a read-only device reading are shown as listed. */
			if (t.single || t.read_only) {
				this.renderPanel(row, row);
				return;
			}
			try {
				const { data } = await this.ctx.api.get("frappe.client.get", { doctype: t.doctype, name: row.name });
				if (!this.alive) return;
				this.renderPanel(data, data);
			} catch (err) {
				this.status(`Could not open ${row.name}: ${err.message}`);
			}
		},

		closePanel(force) {
			if (!force && !this.mayDiscard()) return false;
			const p = this.$("panel");
			if (p) {
				p.hidden = true;
				p.innerHTML = "";
			}
			this.doc = undefined;
			this.panelEditable = false;
			this.snapshot = "";
			return true;
		},

		/* `doc` is the saved record (null for a new one); `values` what the
		 * inputs start from. */
		renderPanel(doc, values) {
			const { charts } = this.ctx;
			const esc = charts.esc;
			const t = this.tab;
			const mode = panelMode(t, doc);
			this.doc = doc;
			this.values = values || {};
			this.panelEditable = mode.editable;
			this.childRows = t.child && !t.single ? (this.values[t.child] || []).map((r) => ({ ...r })) : [];

			const fields = mode.editable ? t.form : this.displayFields();
			const title = doc && doc.name ? doc.name : `New ${label.toLowerCase()} record`;
			const desk = doc && doc.name && !t.single ? `<a class="btn ghost small" href="/app/${slug(t.doctype)}/${encodeURIComponent(doc.name)}" target="_blank" rel="noopener">Open in Desk</a>` : "";
			const p = this.$("panel");
			p.hidden = false;
			p.innerHTML = `<div class="guide__panel" role="dialog" aria-label="${esc(title)}" style="pointer-events:auto">
	<div class="guide__head"><h2>${esc(title)}</h2><button class="guide__close" type="button" data-p="close" aria-label="Close">×</button></div>
	<p class="guide__lead">${esc(t.doctype)}${t.submittable && doc && doc.name ? ` · ${this.docstatusChip(doc.docstatus)}` : ""}${
		mode.editable ? "" : ' · <span class="sev ink">read-only</span>'
	}</p>
	${panelNote(t, mode.editable) ? `<p class="list__meta" data-p="note">${esc(panelNote(t, mode.editable))}</p>` : ""}
	<div class="status" data-p="status"></div>
	<div class="entry" style="grid-template-columns:1fr 1fr">${fields.map((f) => this.fieldHtml(f, mode.editable)).join("")}</div>
	${t.child && !t.single ? this.childHtml(mode.editable) : ""}
	<div class="pagehead__tools" style="margin:16px 0 0;flex-wrap:wrap">
		${mode.editable ? `<button class="btn" type="button" data-p="save">${icon("check")}Save</button>` : ""}
		${mode.submit ? `<button class="btn" type="button" data-p="submit">${icon("check")}Submit</button>` : ""}
		${mode.cancel ? `<button class="btn ghost" type="button" data-p="cancel">Cancel record</button>` : ""}
		<button class="btn ghost" type="button" data-p="close2">Close</button>
		${desk}
	</div>
</div>`;
			const on = (k, fn) => {
				const b = p.querySelector(`[data-p="${k}"]`);
				if (b) b.addEventListener("click", fn);
			};
			on("close", () => this.closePanel());
			on("close2", () => this.closePanel());
			on("save", (e) => this.save(e.currentTarget));
			on("submit", (e) => this.act("submit", e.currentTarget));
			on("cancel", (e) => this.act("cancel", e.currentTarget));
			on("addrow", () => this.addRow());
			this.bindGrid(p);
			this.bindLinks(p);
			this.snapshot = mode.editable ? JSON.stringify(this.readPanel()) : "";
		},

		/* Read-only panel: the form's fields and the list's columns. */
		displayFields() {
			const t = this.tab;
			const seen = new Set();
			return [...t.form, ...t.columns].filter((f) => !seen.has(f.fieldname) && seen.add(f.fieldname));
		},

		panelStatus(msg, kind) {
			statusStrip(this.$("panel").querySelector('[data-p="status"]'), msg, kind);
		},

		linkAttrs(f) {
			if (f.fieldtype !== "Link" || !f.options) return "";
			return `list="dl-${this.id}-${this.ctx.charts.esc(f.fieldname)}" data-link="${this.ctx.charts.esc(f.options)}" autocomplete="off"`;
		},

		inputHtml(f, value, attrs) {
			const esc = this.ctx.charts.esc;
			const v = esc(inputValue(f.fieldtype, value));
			const a = `${attrs} aria-label="${esc(f.label)}"`;
			switch (f.fieldtype) {
				case "Check":
					return `<input type="checkbox" ${a}${Number(value) ? " checked" : ""}>`;
				case "Select": {
					const opts = options(f);
					if (!opts.includes("")) opts.unshift("");
					const cur = value == null ? "" : String(value);
					if (!opts.includes(cur)) opts.push(cur);
					return `<select class="select" ${a}>${opts.map((o) => `<option value="${esc(o)}"${o === cur ? " selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
				}
				case "Date":
					return `<input class="input" type="date" ${a} value="${v}">`;
				case "Datetime":
					return `<input class="input" type="datetime-local" ${a} value="${v}">`;
				case "Time":
					return `<input class="input" type="time" ${a} value="${v}">`;
				case "Small Text":
				case "Text":
				case "Long Text":
					return `<textarea class="input" rows="2" ${a}>${v}</textarea>`;
				case "Float":
				case "Currency":
				case "Percent":
					return `<input class="input" type="text" inputmode="decimal" ${a} value="${v}">`;
				case "Int":
					return `<input class="input" type="text" inputmode="numeric" ${a} value="${v}">`;
				default:
					return `<input class="input" type="text" ${a} ${this.linkAttrs(f)} value="${v}">`;
			}
		},

		fieldHtml(f, editable) {
			const esc = this.ctx.charts.esc;
			const value = this.values[f.fieldname];
			const wide = ["Small Text", "Text", "Long Text"].includes(f.fieldtype) ? ' style="grid-column:1 / -1"' : "";
			const lab = `<label>${esc(f.label)}${editable && f.reqd && !f.read_only ? " *" : ""}</label>`;
			if (!editable || f.read_only) {
				const text = cellText(f.fieldtype, value);
				return `<div${wide}>${lab}<div>${text ? esc(text) : '<span class="list__meta">—</span>'}</div></div>`;
			}
			return `<div${wide}>${lab}${this.inputHtml(f, value, `data-f="${esc(f.fieldname)}"`)}</div>`;
		},

		/* ── child grid ──────────────────────────────────────────────────── */

		childCols() {
			return this.tab.child_fields;
		},

		childEditable(f) {
			return !f.read_only && f.fieldname !== this.tab.child_source;
		},

		childHtml(editable) {
			const esc = this.ctx.charts.esc;
			const cols = this.childCols();
			return `<h4 style="margin:16px 0 6px">Rows</h4>
<div class="tablewrap scroll" data-nopage><table class="table" data-p="grid">
	<thead><tr>${cols.map((c) => `<th>${esc(c.label)}</th>`).join("")}${editable ? "<th></th>" : ""}</tr></thead>
	<tbody>${this.childRows.map((r, i) => this.childRowHtml(r, i, editable)).join("")}</tbody>
</table></div>
${this.childRows.length ? "" : '<div class="empty small" data-p="norows">No rows.</div>'}
${rowControls(this.tab, editable).add ? `<button class="btn ghost small" type="button" data-p="addrow" style="margin-top:8px">+ Add row</button>` : ""}`;
		},

		childRowHtml(r, i, editable) {
			const esc = this.ctx.charts.esc;
			const locked = isLockedRow(r, this.tab.child_source);
			const cells = this.childCols()
				.map((c) => {
					if (!editable || locked || !this.childEditable(c)) return `<td>${esc(cellText(c.fieldtype, r[c.fieldname]))}</td>`;
					return `<td>${this.inputHtml(c, r[c.fieldname], `data-c="${esc(c.fieldname)}" style="min-width:${c.fieldtype === "Check" ? 0 : 96}px"`)}</td>`;
				})
				.join("");
			const tail = editable
				? `<td>${locked ? `<span class="list__meta" title="From ${esc(r[this.tab.child_source])}: kept as recorded">${esc(r[this.tab.child_source])}</span>` : rowControls(this.tab, editable).remove ? `<button class="btn ghost small" type="button" data-rm aria-label="Remove row">×</button>` : ""}</td>`
				: "";
			return `<tr data-row="${i}">${cells}${tail}</tr>`;
		},

		bindGrid(p) {
			const grid = p.querySelector('[data-p="grid"]');
			if (!grid) return;
			grid.addEventListener("click", (e) => {
				const b = e.target.closest("[data-rm]");
				if (!b) return;
				b.closest("tr").remove();
			});
		},

		addRow() {
			const p = this.$("panel");
			const tbody = p.querySelector('[data-p="grid"] tbody');
			const row = {};
			/* a new row takes the record's date where the row has one */
			const t = this.tab;
			const dateIn = p.querySelector(`[data-f="${t.date_field}"]`);
			this.childCols().forEach((c) => {
				if (c.fieldname === t.date_field && c.fieldtype === "Date" && dateIn) row[c.fieldname] = dateIn.value;
			});
			this.childRows.push(row);
			tbody.insertAdjacentHTML("beforeend", this.childRowHtml(row, this.childRows.length - 1, true));
			const none = p.querySelector('[data-p="norows"]');
			if (none) none.remove();
			this.bindLinks(tbody.lastElementChild);
		},

		/* ── reading and saving ──────────────────────────────────────────── */

		/* The inputs as raw strings: what the dirty check compares. */
		readPanel() {
			const p = this.$("panel");
			const raw = (inp) => (inp.type === "checkbox" ? inp.checked : inp.value);
			const fields = {};
			p.querySelectorAll("[data-f]").forEach((inp) => (fields[inp.dataset.f] = raw(inp)));
			const rows = [];
			p.querySelectorAll('[data-p="grid"] tbody tr[data-row]').forEach((tr) => {
				const r = { i: Number(tr.dataset.row) };
				tr.querySelectorAll("[data-c]").forEach((inp) => (r[inp.dataset.c] = raw(inp)));
				rows.push(r);
			});
			return { fields, rows };
		},

		/* The record to send, or the errors that stop it. */
		buildDoc() {
			const t = this.tab;
			const { fields, rows } = this.readPanel();
			const { values, errors } = collectForm(t.form, fields);
			const msgs = errors.map((e) => `${(t.form.find((f) => f.fieldname === e.fieldname) || {}).label || e.fieldname} ${e.message}`);
			const doc = { ...values };
			if (this.doc && this.doc.name) doc.name = this.doc.name;
			Object.assign(doc, staleGuard(t, this.doc)); /* the server refuses a copy changed since it was loaded */
			if (t.child && !t.single) {
				const cols = this.childCols();
				doc[t.child] = rows.map((r, n) => {
					const orig = this.childRows[r.i] || {};
					/* a device row goes back exactly as it was loaded */
					if (isLockedRow(orig, t.child_source)) {
						const out = { name: orig.name };
						cols.forEach((c) => (out[c.fieldname] = orig[c.fieldname]));
						return out;
					}
					const out = orig.name ? { name: orig.name } : {};
					cols.filter((c) => this.childEditable(c)).forEach((c) => {
						const v = formValue(c.fieldtype, r[c.fieldname]);
						if (v === null && r[c.fieldname] !== undefined && String(r[c.fieldname]).trim() !== "" && c.fieldtype !== "Check")
							msgs.push(`Row ${n + 1}: ${c.label} is not a number`);
						out[c.fieldname] = v;
					});
					return out;
				});
			}
			return { doc, msgs };
		},

		async persist() {
			const { doc, msgs } = this.buildDoc();
			if (msgs.length) throw new Error(msgs.join("; "));
			const { data } = await this.ctx.api.post(`${M}save`, { tab: tabId, doc });
			return data;
		},

		async save(btn) {
			btn.disabled = true;
			try {
				const saved = await this.persist();
				this.renderPanel(saved, saved);
				this.panelStatus(`Saved ${saved && saved.name ? saved.name : ""}.`, "ok");
				await this.load();
			} catch (err) {
				this.panelStatus(`Not saved: ${err.message}`);
				btn.disabled = false;
			}
		},

		async act(action, btn) {
			const name = this.doc && this.doc.name;
			if (!name) return;
			if (action === "cancel" && !window.confirm(`Cancel ${name}? A cancelled record no longer counts and cannot be edited.`)) return;
			btn.disabled = true;
			let saved = null;
			try {
				/* unsaved figures are what the user is submitting: save them first */
				if (action === "submit" && this.isDirty()) saved = await this.persist();
				const { data } = await this.ctx.api.post(`${M}act`, { tab: tabId, name, action });
				this.renderPanel(data, data);
				this.panelStatus(`${name} ${action === "submit" ? "submitted" : "cancelled"}.`, "ok");
				await this.load();
			} catch (err) {
				if (saved) {
					/* the save went through, the submit did not: show the saved draft
					 * so the dirty check starts from what the server now holds */
					this.renderPanel(saved, saved);
					this.panelStatus(`Saved ${name}, but could not submit it: ${err.message}`);
					this.load();
					return;
				}
				this.panelStatus(`Could not ${action} ${name}: ${err.message}`);
				btn.disabled = false;
			}
		},

		/* ── link suggestions ────────────────────────────────────────────── */

		/* Each Link input gets a <datalist> filled from entry.link_options (names
		 * only, 20, containing what was typed) once the user types or focuses it.
		 * Not frappe.client.get_list: its 403 for a doctype the role cannot read
		 * would read as an expired session in api.js and bounce to /login.
		 * link_options answers [] instead. */
		bindLinks(root) {
			root.querySelectorAll("input[data-link]").forEach((inp) => {
				const id = inp.getAttribute("list");
				let dl = document.getElementById(id);
				if (!dl) {
					dl = document.createElement("datalist");
					dl.id = id;
					this.$("panel").parentNode.appendChild(dl);
				}
				const fill = () => {
					clearTimeout(this.linkTimers.get(id));
					this.linkTimers.set(
						id,
						setTimeout(async () => {
							const seq = (this.linkSeq.get(id) || 0) + 1;
							this.linkSeq.set(id, seq);
							try {
								const { data } = await this.ctx.api.get(`${M}link_options`, { doctype: inp.dataset.link, txt: inp.value });
								if (!this.alive || this.linkSeq.get(id) !== seq) return;
								const esc = this.ctx.charts.esc;
								dl.innerHTML = (data || []).map((n) => `<option value="${esc(n)}"></option>`).join("");
							} catch (e) {
								/* suggestions are a convenience: a failure just offers none */
							}
						}, 250)
					);
				};
				inp.addEventListener("focus", fill, { once: true });
				inp.addEventListener("input", fill);
			});
		},

		unmount() {
			this.alive = false;
			window.removeEventListener("beforeunload", this.onUnload);
			this.linkTimers.forEach((h) => clearTimeout(h));
			this.doc = undefined;
		},
	};
}
