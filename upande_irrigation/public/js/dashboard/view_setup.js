/* Setup — where each record lives, how many there are, and the gaps that make
 * other views go blank. Links only: the daily records open their Data entry tab
 * (view_entry.js); the rest open the doctype's own Desk form.
 */

import { pagehead, statusStrip, icon } from "./shell.js";
import { newDocUrl } from "./view_today.js";

const GROUPS = [
	["Record daily", [
		["Weather Reading", "One per farm per day: rain, pan, temperatures; tensiometer rows sit inside it"],
		["Water Transfer", "Main pump runs, river → reservoir (intake)"],
		["Water Meter Reading", "Section pump water meters (usage)"],
		["Electricity Meter Reading", "Section pump electricity meters"],
		["Irrigation Run Sheet", "Today's cycles per shift: Start / Done / Partial / Skip"],
		["Valve Event", "Valve overrides (logged automatically)"],
	]],
	["Farm set-up", [
		["Irrigation Block Profile", "Per block: area, trees, soil, emitters, linked soil sensor"],
		["Irrigation Pump Profile", "Per pump/meter: role, section, meter factors, flow, targets"],
		["Tank And Valve", "Valves, their blocks, shifts and run windows"],
		["Irrigation Settings", "Crop coefficients, soil table, age bands, tension points, expected rainfall", true],
	]],
	["Calculated (read-only)", [
		["Irrigation Block Balance", "Daily water balance per block (rebuilt from the records above)"],
	]],
	["Retired (history)", [
		["Irrigation Planner", "Weekly planner, replaced by the run sheet on 2026-09-28"],
		["Reservoir Pumping Record", "Replaced by Water Transfer on 2026-11-27"],
	]],
];

const slug = (dt) => dt.toLowerCase().replace(/ /g, "-");

/* Daily records are entered on the dashboard's Data entry tabs, not in Desk. */
const ENTRY_TAB = {
	"Weather Reading": "entry-weather",
	"Water Transfer": "entry-transfers",
	"Water Meter Reading": "entry-water_meters",
	"Electricity Meter Reading": "entry-electricity",
	"Irrigation Run Sheet": "entry-run_sheets",
	"Valve Event": "entry-valves",
};

export default {
	id: "setup",
	label: "Setup",
	pollMs: 0,

	mount(el, ctx) {
		this.ctx = ctx;
		this.el = el;
		const { charts } = ctx;
		el.innerHTML = `
${pagehead("Setup", "Records", "Every irrigation record, where to enter it, and how many exist.")}
<div class="status" id="su-status"></div>
${GROUPS.map(
	([title, items]) => `<div class="card"><div class="card__head"><h3>${icon("gear")}${charts.esc(title)}</h3></div>
	<div class="tablewrap"><table class="table"><thead><tr><th>Record</th><th>What it holds</th><th class="num">Count</th><th></th></tr></thead><tbody>${items
		.map(
			([dt, what, single]) => `<tr><td><b>${charts.esc(dt)}</b></td><td>${charts.esc(what)}</td><td class="num" data-count="${charts.esc(dt)}">${single ? "single" : "…"}</td>
	<td style="white-space:nowrap">${
		ENTRY_TAB[dt]
			? `<a class="btn ghost small" href="#${ENTRY_TAB[dt]}">List</a> <a class="btn small" href="#${ENTRY_TAB[dt]}?new=1">New</a>`
			: `<a class="btn ghost small" href="/app/${slug(dt)}" target="_blank" rel="noopener">${single ? "Open" : "List"}</a>${single || title.startsWith("Calc") || title.startsWith("Retired") ? "" : ` <a class="btn small" href="${newDocUrl(dt)}" target="_blank" rel="noopener">New</a>`}`
	}</td></tr>`
		)
		.join("")}</tbody></table></div></div>`
).join("")}`;
	},

	async refresh() {
		const { api } = this.ctx;
		const cells = [...this.el.querySelectorAll("[data-count]")].filter((c) => c.textContent === "…");
		await Promise.all(
			cells.map(async (c) => {
				try {
					const { data } = await api.get("frappe.client.get_count", { doctype: c.dataset.count });
					c.textContent = String(data);
				} catch (e) {
					c.textContent = "—";
				}
			})
		);
	},

	unmount() {},
};
