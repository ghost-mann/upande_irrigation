/* Week plan: the farm manager reviews, edits and approves each section's
 * weekly irrigation plan (Irrigation Week Plan, api/weekplan.py).
 *
 * Per section: status, season stage and its % (editable), the measured week's
 * ET crop / rain / deficit, one row per shift (hours, cycles and hours per cycle
 * editable), planned hours against lanes × window hours, and the preview of
 * cycles laid on the lanes by day. Save / Approve / Generate now are for
 * System Manager and Agriculture Manager; everyone else sees the same plan
 * read-only (the server enforces the roles either way).
 *
 * No poll: a refresh would throw away figures being typed. Anything else that
 * re-renders every card (week or farm change, Refresh, Generate now) asks first
 * when a card has unsaved edits; Save and Approve re-render only their own card.
 */

import { pagehead, statusStrip, icon } from "./shell.js";

/* Pure helpers live in their own module so node --test can load them. Carry
 * the page's ?v= token so a deploy is not served a stale copy (see shell.js). */
const V = new URL(import.meta.url).search;
const { rowTotals, capacityState, capacityPct, defaultWeekStart, mondayOf, cyclesByDay, reconcile, savedLine } = await import(`./weekplan.js${V}`);

const MANAGERS = ["System Manager", "Agriculture Manager"];
const CAP_TONE = { ok: "high", tight: "mid", over: "low" };
const CAP_SEV = { ok: "lo", tight: "mo", over: "hi" };
const M = "upande_irrigation.api.weekplan.";

const n = (v) => {
	const x = Number(v);
	return Number.isFinite(x) ? x : 0;
};

function hhmm(s) {
	const d = new Date(String(s || "").replace(" ", "T"));
	return isNaN(d) ? "—" : d.toTimeString().slice(0, 5);
}

function dayLabel(date) {
	const d = new Date(`${date}T00:00:00`);
	return isNaN(d) ? date : d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
}

export default {
	id: "weekplan",
	label: "Week plan",
	pollMs: 0,

	mount(el, ctx) {
		this.ctx = ctx;
		this.el = el;
		const roles = (ctx.shell && ctx.shell.boot && ctx.shell.boot.roles) || [];
		this.canEdit = roles.some((r) => MANAGERS.includes(r));
		this.week = defaultWeekStart();
		this.plans = [];
		el.innerHTML = `
${pagehead(
	"Week plan",
	"Weekly irrigation plan",
	"Hours and cycles per shift for the week, from last week's weather and the season stage — review, adjust and approve per section",
	`<label class="list__meta" for="wp-week">Week of</label>
	 <input class="input" type="date" id="wp-week" value="${this.week}" aria-label="Week starting (Monday)" style="width:150px">
	 ${this.canEdit ? `<button class="btn" id="wp-generate" type="button">${icon("refresh")}Generate now</button>` : ""}`
)}
<div class="status" id="wp-status"></div>
<div id="wp-body"><div class="loading">Loading…</div></div>`;

		el.querySelector("#wp-week").addEventListener("change", (e) => {
			const monday = mondayOf(e.target.value);
			if (!monday || !this.mayDiscard()) {
				e.target.value = this.week;
				return;
			}
			e.target.value = monday; /* a plan starts on a Monday; snap to it */
			this.week = monday;
			this.refresh(false, true);
		});
		const gen = el.querySelector("#wp-generate");
		if (gen) gen.addEventListener("click", () => this.generate(gen));
	},

	status(msg, kind) {
		statusStrip(this.el.querySelector("#wp-status"), msg, kind);
	},

	/* True when nothing is unsaved, or the manager agrees to drop it. */
	mayDiscard() {
		const cards = [...this.el.querySelectorAll("#wp-body [data-plan]")];
		const dirty = cards.filter((c) => {
			const plan = this.plans[Number(c.getAttribute("data-plan"))];
			const { dirty: rows, stagePct } = this.read(c, plan);
			return rows.length || stagePct != null;
		});
		if (!dirty.length) return true;
		const names = dirty.map((c) => this.plans[Number(c.getAttribute("data-plan"))].section).join(", ");
		return window.confirm(`Unsaved changes on ${names} will be lost. Continue?`);
	},

	/* The shell calls refresh() bare on a farm change or the topbar Refresh;
	 * `confirmed` is passed by callers that already asked. */
	async refresh(keepStatus, confirmed) {
		const { api, filters } = this.ctx;
		if (!confirmed && this.canEdit && !this.mayDiscard()) {
			this.status("Not reloaded — save or undo your changes first. The plans shown are not filtered by the new choice.", "warn");
			return;
		}
		if (!keepStatus) this.status("");
		const body = this.el.querySelector("#wp-body");
		try {
			const { data } = await api.get(`${M}get`, { farm: filters.farm, week_start: this.week });
			this.plans = (data && data.plans) || [];
			this.render(body);
		} catch (err) {
			this.status(`Could not load the week plan: ${err.message}`);
		}
	},

	async generate(btn) {
		const { api, filters } = this.ctx;
		if (!this.mayDiscard()) return;
		btn.disabled = true;
		this.status("Generating the week's plans…", "ok");
		try {
			/* force stays off: the manager's edited rows are kept */
			const { data } = await api.post(`${M}generate`, { farm: filters.farm || "", week_start: this.week, force: 0 });
			const res = data || [];
			const kept = res.filter((r) => r.skipped).length;
			this.status(
				res.length
					? `${res.length - kept} drafted${kept ? `, ${kept} approved (not changed)` : ""}.`
					: "No section with active shifts — nothing to plan.",
				"ok"
			);
			await this.refresh(true, true);
		} catch (err) {
			this.status(`Could not generate: ${err.message}`);
		} finally {
			btn.disabled = false;
		}
	},

	render(body) {
		const { charts } = this.ctx;
		if (!this.plans.length) {
			body.innerHTML = `<div class="card"><div class="empty">No week plan for the week of ${charts.esc(charts.fmtDate(this.week))}${
				this.canEdit ? " yet — use Generate now." : " yet."
			}</div></div>`;
			return;
		}
		body.innerHTML = this.plans.map((p, i) => this.card(p, i)).join("");
		body.querySelectorAll("[data-plan]").forEach((card) => this.bind(card));
	},

	/* Swap one card for its plan as the server now has it; the other cards and
	 * their unsaved edits are left alone. */
	replaceCard(card, plan) {
		const i = Number(card.getAttribute("data-plan"));
		this.plans[i] = plan;
		const tmp = document.createElement("div");
		tmp.innerHTML = this.card(plan, i);
		const fresh = tmp.firstElementChild;
		card.replaceWith(fresh);
		this.bind(fresh);
	},

	bind(card) {
		if (!this.canEdit) return;
		const plan = () => this.plans[Number(card.getAttribute("data-plan"))];
		card.querySelectorAll("tr[data-shift]").forEach((tr) => {
			const inp = (f) => tr.querySelector(`[data-f="${f}"]`);
			["hours", "cycles", "hours_per_cycle"].forEach((f) => {
				inp(f).addEventListener("input", () => this.live(card, plan()));
				/* on change (blur / Enter), not per keystroke: typing "0.5" passes
				 * through "0", which would wipe the row's cycles */
				inp(f).addEventListener("change", () => {
					const r = reconcile({ hours: inp("hours").value, cycles: inp("cycles").value, hours_per_cycle: inp("hours_per_cycle").value }, f);
					if (r) ["hours", "cycles", "hours_per_cycle"].forEach((k) => (inp(k).value = String(r[k])));
					this.live(card, plan());
				});
			});
		});
		const sp = card.querySelector("[data-stage-pct]");
		if (sp) sp.addEventListener("input", () => this.live(card, plan()));
		card.querySelector("[data-save]").addEventListener("click", (e) => this.save(card, plan(), e.currentTarget));
		const ap = card.querySelector("[data-approve]");
		if (ap) ap.addEventListener("click", (e) => this.approve(card, plan(), e.currentTarget));
	},

	statusChip(p) {
		if (p.status === "Approved") return '<span class="sev lo">Approved</span>';
		if (p.not_approved_used) return '<span class="sev hi">not approved — computed figures used</span>';
		return `<span class="sev mo">${this.ctx.charts.esc(p.status || "Draft")}</span>`;
	},

	card(p, i) {
		const { charts } = this.ctx;
		const esc = charts.esc;
		const rows = p.rows || [];
		const tot = rowTotals(rows);
		const stagePct = this.canEdit
			? `<input class="input" type="number" min="0" step="1" data-stage-pct value="${esc(n(p.stage_pct))}" aria-label="Stage %" style="width:72px;display:inline-block"> %`
			: `${charts.fmtNum(n(p.stage_pct), 0)} %`;
		const num = (f, v, step, r) =>
			this.canEdit
				? `<input class="input" type="number" min="0" step="${step}" data-f="${f}" value="${esc(v)}" style="width:80px" aria-label="${esc(`${r.shift} ${f.replace(/_/g, " ")}`)}">`
				: esc(v);
		const flag = (r) =>
			[
				r.edited ? '<span class="sev gold">edited</span>' : "",
				r.balance_flag ? `<span class="sev hi" title="${esc(r.balance_flag)}">${esc(r.balance_flag)}</span>` : "",
			]
				.filter(Boolean)
				.join(" ") || '<span class="list__meta">—</span>';
		return `<div class="card" data-plan="${i}">
	<div class="card__head">
		<h3>${icon("calendar")}${esc(String(p.section || "").replace(/_SECTION.*$/, ""))} ${this.statusChip(p)}</h3>
		<span class="meta">${esc(p.farm || "")} · week of ${esc(charts.fmtDate(p.week_start))}
			${p.approved_by ? ` · approved by ${esc(p.approved_by)}` : ""}
			· <a href="/app/irrigation-week-plan/${encodeURIComponent(p.name)}" target="_blank" rel="noopener">open record</a></span>
	</div>
	<div class="bk-facts" style="margin:0 0 12px">
		<span>Stage <b>${esc(p.stage || "none set")}</b> ${stagePct}${p.stage_overridden ? ' <span class="sev gold">set by hand</span>' : ""}</span>
		<span>ET crop <b>${charts.fmtNum(n(p.et_crop_mm), 1)} mm</b> × Kc <b>${charts.fmtNum(n(p.kc), 2)}</b></span>
		<span>Rain <b>${charts.fmtNum(n(p.rain_mm), 1)} mm</b></span>
		<span>Deficit <b>${charts.fmtNum(n(p.deficit_mm), 1)} mm</b></span>
		<span>Weather <b>${n(p.weather_days)} of 7 days</b></span>
		${p.weather_note ? `<span><span class="sev mo">${esc(p.weather_note)}</span></span>` : ""}
	</div>
	<div data-cap>${this.capacity(tot.hours, p)}</div>
	<div class="tablewrap" data-nopage><table class="table">
		<thead><tr><th>Shift</th><th class="num">mm/h</th><th class="num">Coverage</th><th class="num">Computed h</th><th class="num"><b>Hours</b></th><th class="num"><b>Cycles</b></th><th class="num"><b>h/cycle</b></th><th>Flag</th></tr></thead>
		<tbody>${
			rows
				.map(
					(r) => `<tr data-shift="${esc(r.shift)}">
	<td><b>${esc(r.shift)}</b></td>
	<td class="num">${charts.fmtNum(n(r.mm_hr), 2)}</td>
	<td class="num">${charts.fmtNum(n(r.coverage_pct), 0)}%</td>
	<td class="num">${charts.fmtNum(n(r.computed_hours), 2)}</td>
	<td class="num">${num("hours", n(r.hours), "0.25", r)}</td>
	<td class="num">${num("cycles", n(r.cycles), "1", r)}</td>
	<td class="num">${num("hours_per_cycle", n(r.hours_per_cycle), "0.25", r)}</td>
	<td>${flag(r)}</td>
</tr>`
				)
				.join("") || '<tr><td colspan="8"><div class="empty small">No shifts on this plan.</div></td></tr>'
		}</tbody>
		<tfoot><tr><td><b>Total</b></td><td></td><td></td><td class="num">${charts.fmtNum(
			rows.reduce((s, r) => s + n(r.computed_hours), 0),
			2
		)}</td><td class="num" data-tot-h><b>${charts.fmtNum(tot.hours, 2)}</b></td><td class="num" data-tot-c><b>${tot.cycles}</b></td><td></td><td></td></tr></tfoot>
	</table></div>
	${
		this.canEdit
			? `<div class="pagehead__tools" style="margin:12px 0">
		<button class="btn" type="button" data-save>${icon("check")}Save</button>
		${p.status === "Approved" ? "" : `<button class="btn" type="button" data-approve>${icon("check")}Approve</button>`}
		<span class="list__meta" data-dirty></span>
	</div>`
			: ""
	}
	${this.preview(p)}
</div>`;
	},

	capacity(planned, p) {
		const { charts } = this.ctx;
		const cap = n(p.capacity_hours);
		const state = capacityState(planned, cap);
		const pct = capacityPct(planned, cap);
		const w = cap > 0 ? Math.min(100, (100 * planned) / cap) : planned > 0 ? 100 : 0;
		return `<div class="hb" title="planned hours against ${n(p.lanes)} lanes × ${charts.fmtNum(n(p.window_hours), 1)} window hours">
	<div class="hb__name">Capacity</div>
	<div class="hb__lane"><div class="hb__est" style="width:100%"></div><div class="hb__act ${CAP_TONE[state]}" style="width:${w}%"></div></div>
	<div class="hb__pct"><span class="sev ${CAP_SEV[state]}">${state}</span> ${charts.fmtNum(planned, 1)} / ${charts.fmtNum(cap, 1)} h${pct != null ? ` · ${pct}%` : ""}</div>
</div>
<p class="list__meta" style="margin:4px 0 12px">${n(p.lanes)} lanes (shifts open at once) × ${charts.fmtNum(n(p.window_hours), 1)} h of run windows this week</p>`;
	},

	preview(p) {
		const { charts } = this.ctx;
		const esc = charts.esc;
		const days = cyclesByDay(p.cycles);
		if (!days.length) return '<div class="empty small">No cycles in the preview — nothing to irrigate this week.</div>';
		return `<h4 style="margin:14px 0 6px">Preview by day</h4>
<div class="tablewrap scroll"><table class="table">
	<thead><tr><th>Day</th><th>Lane</th><th>Time</th><th>Shift</th><th class="num">Cycle</th><th class="num">Hours</th><th>Status</th></tr></thead>
	<tbody>${days
		.map((d) =>
			d.cycles
				.map(
					(c, k) => `<tr>
	<td>${k === 0 ? `<b>${d.date ? esc(dayLabel(d.date)) : "Not placed"}</b>` : ""}</td>
	<td>${c.lane ? `Lane ${esc(c.lane)}` : "—"}</td>
	<td class="num">${c.planned_start ? `${hhmm(c.planned_start)}–${hhmm(c.planned_end)}` : "—"}</td>
	<td>${esc(c.shift)}</td>
	<td class="num">${esc(c.cycle_no || "")}</td>
	<td class="num">${charts.fmtNum(n(c.planned_hours), 2)}</td>
	<td>${
		c.status === "Not placed"
			? `<span class="sev hi">Not placed</span>${c.reason ? `<div class="list__meta">${esc(c.reason)}</div>` : ""}`
			: `<span class="sev ink">${esc(c.status || "Planned")}</span>`
	}</td>
</tr>`
				)
				.join("")
		)
		.join("")}</tbody>
</table></div>`;
	},

	/* The rows as the inputs stand, and which of them the manager changed. */
	read(card, plan) {
		const loaded = new Map((plan.rows || []).map((r) => [r.shift, r]));
		const rows = [];
		const dirty = [];
		card.querySelectorAll("tr[data-shift]").forEach((tr) => {
			const shift = tr.getAttribute("data-shift");
			const o = loaded.get(shift) || {};
			/* a blank input is not an edit: it reads as the loaded figure */
			const v = (f) => {
				const el = tr.querySelector(`[data-f="${f}"]`);
				const raw = el ? String(el.value).trim() : "";
				return raw === "" ? n(o[f]) : n(raw);
			};
			const row = { shift, hours: v("hours"), cycles: Math.round(v("cycles")), hours_per_cycle: v("hours_per_cycle") };
			rows.push(row);
			if (
				Math.abs(row.hours - n(o.hours)) > 1e-6 ||
				row.cycles !== Math.round(n(o.cycles)) ||
				Math.abs(row.hours_per_cycle - n(o.hours_per_cycle)) > 1e-6
			)
				dirty.push(row);
		});
		const sp = card.querySelector("[data-stage-pct]");
		const stagePct = sp && sp.value !== "" && Math.abs(n(sp.value) - n(plan.stage_pct)) > 1e-6 ? n(sp.value) : null;
		return { rows, dirty, stagePct };
	},

	live(card, plan) {
		const { charts } = this.ctx;
		const { rows, dirty, stagePct } = this.read(card, plan);
		const tot = rowTotals(rows);
		card.querySelector("[data-tot-h]").innerHTML = `<b>${charts.fmtNum(tot.hours, 2)}</b>`;
		card.querySelector("[data-tot-c]").innerHTML = `<b>${tot.cycles}</b>`;
		card.querySelector("[data-cap]").innerHTML = this.capacity(tot.hours, plan);
		const changes = dirty.length + (stagePct != null ? 1 : 0);
		card.querySelector("[data-dirty]").textContent = changes
			? `${changes} unsaved change${changes === 1 ? "" : "s"}${stagePct != null ? " — rows not edited by hand will be resized to the new stage %" : ""}`
			: "";
	},

	/* Saves only what changed: an untouched row sent back with rounded figures
	 * would read as edited on the server. */
	async persist(card, plan) {
		const { dirty, stagePct } = this.read(card, plan);
		if (!dirty.length && stagePct == null) return false;
		const args = { plan: plan.name, rows: dirty };
		if (stagePct != null) args.stage_pct = stagePct;
		const { data } = await this.ctx.api.post(`${M}save_rows`, args);
		return data;
	},

	async save(card, plan, btn) {
		btn.disabled = true;
		try {
			const saved = await this.persist(card, plan);
			const line = saved ? savedLine(`${plan.name} saved — preview re-laid.`, saved) : { msg: "Nothing changed.", kind: "ok" };
			this.status(line.msg, line.kind);
			if (saved) this.replaceCard(card, saved);
		} catch (err) {
			this.status(`Could not save ${plan.name}: ${err.message}`);
		} finally {
			btn.disabled = false; /* a replaced card's button is gone; harmless */
		}
	},

	async approve(card, plan, btn) {
		btn.disabled = true;
		try {
			/* unsaved figures are what the manager is approving: save them first */
			await this.persist(card, plan);
			const { data } = await this.ctx.api.post(`${M}approve`, { plan: plan.name });
			const line = savedLine(`${plan.name} approved.`, data);
			this.status(line.msg, line.kind);
			this.replaceCard(card, data);
		} catch (err) {
			this.status(`Could not approve ${plan.name}: ${err.message}`);
			btn.disabled = false;
		}
	},

	unmount() {},
};
