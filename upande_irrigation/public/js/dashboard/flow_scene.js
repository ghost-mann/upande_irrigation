/* Water flow — draws the farm as an isometric SVG scene.
 *
 * drawScene(svg, model, lay, opts) paints everything from the api.flow.fetch
 * payload (`model`) at the positions flow_layout.layout() worked out (`lay`).
 * It holds no state: the view calls it again after every refresh or toggle.
 *
 * Calm on purpose: muted ground, colour only for water (teal), tension bands on
 * the block tiles and gold for operator overrides. The only motion is slow dashes
 * along pipes that carry water and a turning impeller on running pumps, both
 * switched off under prefers-reduced-motion (flow.css).
 */

import { iso, TILE, CELL } from "./flow_layout.js";
import { tensionBand } from "./palette.js";

const NS = "http://www.w3.org/2000/svg";
export const INTAKE_KEY = "__intake__";

export const C = {
	water: "#228883", deep: "#1d6b66", soft: "#d6ebe9", ink: "#0a0a0a", ink4: "#5a5a52", mute: "#8a8780", faint: "#b8b6ae", gold: "#d9a514",
	casing: "#e6e4dd", idle: "#d3d0c8",
};
/* Tile faces per tension band: [top, left, right]. */
export const TILE_TINT = {
	wet: ["#dfecdb", "#cddfc8", "#bcd2b6"],
	optimal: ["#f6e6cb", "#ebd5ad", "#dfc497"],
	drying: ["#f6edc8", "#eadca5", "#ddcc8d"],
	stressed: ["#f2d3ce", "#e6bdb6", "#d8aaa2"],
	none: ["#ecebe5", "#dedcd5", "#d2d0c8"],
	irrigating: ["#c7e3df", "#a9d3cd", "#94c7c0"],
};
const BAND_DOT = { wet: "#3f8f4f", optimal: "#d9962e", drying: "#d9a514", stressed: "#c4302b", none: "#b8b6ae" };
const MEADOW = { ground: "rgba(222,231,207,.55)", contour: "rgba(96,120,70,.10)", bank: "#dfe8d2" };

let svgRoot = null;
function el(tag, attrs = {}, text = null, parent = svgRoot) {
	const e = document.createElementNS(NS, tag);
	for (const k in attrs) if (attrs[k] !== undefined && attrs[k] !== null) e.setAttribute(k, attrs[k]);
	if (text != null) e.textContent = text;
	parent.appendChild(e);
	return e;
}
const pt = (p) => iso(...p).join(",");
const poly = (pts) => pts.map(pt).join(" ");
const pathOf = (pts) => "M" + pts.map((p) => iso(...p).join(" ")).join(" L ");

function box(gx, gy, w, d, h, [top, left, right], parent, opt = {}) {
	el("polygon", { points: poly([[gx + w, gy, h], [gx + w, gy + d, h], [gx + w, gy + d, 0], [gx + w, gy, 0]]), fill: right }, null, parent);
	el("polygon", { points: poly([[gx, gy + d, h], [gx + w, gy + d, h], [gx + w, gy + d, 0], [gx, gy + d, 0]]), fill: left }, null, parent);
	return el("polygon", {
		points: poly([[gx, gy, h], [gx + w, gy, h], [gx + w, gy + d, h], [gx, gy + d, h]]),
		fill: top, stroke: opt.stroke || "none", "stroke-width": opt.sw || 0, "stroke-dasharray": opt.dash || null,
	}, null, parent);
}

function shadow(gx, gy, w, d, parent, o = 0.07) {
	el("polygon", {
		points: poly([[gx + 0.25, gy + 0.35], [gx + w + 0.35, gy + 0.35], [gx + w + 0.35, gy + d + 0.45], [gx + 0.25, gy + d + 0.45]]),
		fill: `rgba(40,36,28,${o})`, filter: "url(#wf-blur)",
	}, null, parent);
}

function pipe(pts, on, parent = svgRoot, w = 7) {
	const d = pathOf(pts);
	el("path", { d, stroke: C.casing, "stroke-width": w, fill: "none", "stroke-linecap": "round", "stroke-linejoin": "round" }, null, parent);
	el("path", { d, stroke: on ? C.water : C.idle, "stroke-width": on ? 2.6 : 1.6, fill: "none", "stroke-linecap": "round", "stroke-linejoin": "round", opacity: on ? 0.4 : 1 }, null, parent);
	if (on) el("path", { d, stroke: C.water, "stroke-width": 2.6, fill: "none", class: "wf-flow" }, null, parent);
}

function pick(g, opts, kind, key) {
	g.classList.add("hit");
	g.addEventListener("click", (e) => {
		e.stopPropagation();
		opts.onPick && opts.onPick(kind, key, e);
	});
}

function pumpHouse(gx, gy, pump, key, opts, parent) {
	const on = !!(pump && pump.running);
	const g = el("g", {}, null, parent);
	shadow(gx - 0.8, gy - 0.8, 1.6, 1.6, g, 0.1);
	box(gx - 0.8, gy - 0.8, 1.6, 1.6, 15, ["#ffffff", "#eceae4", "#e0ded7"], g);
	const [x, y] = iso(gx, gy, 15);
	el("ellipse", { cx: x, cy: y, rx: 10.5, ry: 6, fill: on ? C.soft : "#f1f0eb", stroke: on ? C.water : C.idle, "stroke-width": 1.2 }, null, g);
	const imp = el("g", { transform: `translate(${x} ${y}) scale(1 .57)` }, null, g);
	const sp = el("g", { class: on ? "wf-spin" : null }, null, imp);
	for (let i = 0; i < 3; i++) {
		el("path", { d: "M0 0 q 4.5 -3 7 -.6", stroke: on ? C.water : C.faint, "stroke-width": 2, fill: "none", "stroke-linecap": "round", transform: `rotate(${i * 120})` }, null, sp);
	}
	el("circle", { cx: 0, cy: 0, r: 1.8, fill: on ? C.water : C.faint }, null, sp);
	if (pump && pump.manual_state && pump.manual_state !== "Auto") {
		el("circle", { cx: x + 11, cy: y - 6, r: 3.6, fill: C.gold, stroke: "#fff", "stroke-width": 1.4 }, null, g);
	}
	pick(g, opts, "pump", key);
	return [x, y];
}

function callout(ax, ay, dx, dy, title, line, color, onClick, parent = svgRoot) {
	const g = el("g", { class: onClick ? "hit" : null }, null, parent);
	const x = ax + dx;
	const y = ay + dy;
	const w = Math.max(118, 22 + Math.max(title.length * 8, line.length * 5.6));
	el("path", { d: `M${ax} ${ay - 2} L${ax} ${y + 38}`, stroke: "#cfccc4", "stroke-width": 1, fill: "none" }, null, g);
	el("circle", { cx: ax, cy: ay - 2, r: 2, fill: "#cfccc4" }, null, g);
	el("rect", { x, y, width: w, height: 38, rx: 10, fill: "#fff", filter: "url(#wf-card)" }, null, g);
	el("text", { x: x + 11, y: y + 16, class: "wf-callout-title" }, title, g);
	el("text", { x: x + 11, y: y + 30, class: "wf-callout-line", fill: color || C.mute }, line, g);
	if (onClick) {
		g.addEventListener("click", (e) => {
			e.stopPropagation();
			onClick();
		});
	}
	return g;
}

function tree(gx, gy, sc) {
	const [x, y] = iso(gx, gy);
	const r = 5.5 * sc;
	el("ellipse", { cx: x + 2, cy: y + 1, rx: r * 1.1, ry: r * 0.5, fill: "rgba(60,70,40,.10)" });
	el("line", { x1: x, y1: y, x2: x, y2: y - r * 1.1, stroke: "#9c8f78", "stroke-width": 1.2 });
	el("circle", { cx: x, cy: y - r * 1.6, r, fill: "#b4c69c" });
	el("circle", { cx: x - r * 0.3, cy: y - r * 1.85, r: r * 0.55, fill: "#c6d5b0" });
}

function occupied(lay, gx, gy) {
	if (gx < lay.riverX + 2.4) return true;
	const R = lay.reservoir;
	if (R && gx > R.gx - 2 && gx < R.gx + R.w + 1.5 && gy > R.gy - 2.5 && gy < R.gy + R.d + 1) return true;
	if (lay.main && Math.abs(gy - lay.main[1]) < 1.6 && gx < (R ? R.gx : lay.main[0] + 2)) return true;
	if (R && Math.abs(gx - lay.trunkX) < 1.4) return true;
	return Object.values(lay.sections).some((s) => gx > s.pump[0] - 2 && gx < s.o[0] + s.width + 1.5 && gy > s.pump[1] - 2.5 && gy < s.o[1] + s.depth + 1.5)
		|| Object.values(lay.sections).some((s) => Math.abs(gy - s.pump[1]) < 1.2 && gx < s.pump[0]);
}

function trees(lay) {
	let sd = 5;
	const rnd = () => (sd = (sd * 9301 + 49297) % 233280) / 233280;
	const b = lay.bounds;
	const pts = [];
	for (let i = 0; i < 300 && pts.length < 46; i++) {
		const gx = b.minGx + 1 + rnd() * (b.maxGx - b.minGx);
		const gy = b.minGy + rnd() * (b.maxGy - b.minGy);
		if (!occupied(lay, gx, gy)) pts.push([gx, gy, 0.75 + rnd() * 0.6]);
	}
	pts.sort((a, c) => a[0] + a[1] - (c[0] + c[1])).forEach((p) => tree(...p));
}

function ground(lay) {
	const b = lay.bounds;
	const corners = [[b.minGx - 2, b.minGy - 1], [b.maxGx + 1, b.minGy - 1], [b.maxGx + 1, b.maxGy], [b.minGx - 2, b.maxGy]];
	const defs = el("defs");
	const f = el("filter", { id: "wf-blur", x: "-20%", y: "-20%", width: "140%", height: "140%" }, null, defs);
	el("feGaussianBlur", { stdDeviation: 2 }, null, f);
	const f2 = el("filter", { id: "wf-card", x: "-20%", y: "-30%", width: "140%", height: "180%" }, null, defs);
	el("feDropShadow", { dx: 0, dy: 4, stdDeviation: 6, "flood-color": "#0a0a0a", "flood-opacity": 0.08 }, null, f2);
	const U2 = iso(1, 0)[0];
	const grid = el("pattern", { id: "wf-grid", width: U2 * 2, height: iso(1, 1)[1], patternUnits: "userSpaceOnUse" }, null, defs);
	const h = iso(1, 1)[1];
	el("path", { d: `M0 ${h / 2} L${U2} 0 L${U2 * 2} ${h / 2} L${U2} ${h} Z`, fill: "none", stroke: "rgba(10,10,10,.035)", "stroke-width": 1 }, null, grid);
	const clip = el("clipPath", { id: "wf-ground" }, null, defs);
	el("polygon", { points: poly(corners) }, null, clip);
	el("polygon", { points: poly(corners), fill: MEADOW.ground });
	const cg = el("g", { "clip-path": "url(#wf-ground)" });
	for (let k = Math.floor(b.minGy / 4.2) - 2; k < b.maxGy / 4.2 + 2; k++) {
		const pts = [];
		for (let gx = b.minGx - 4; gx <= b.maxGx + 4; gx += 0.8) {
			pts.push([gx, k * 4.2 + Math.sin(gx / 4.5 + k * 1.7) * 1.6 + Math.sin(gx / 11 + k) * 1.2]);
		}
		el("path", { d: pathOf(pts), stroke: MEADOW.contour, "stroke-width": k % 4 === 0 ? 1.2 : 0.8, fill: "none" }, null, cg);
	}
	el("polygon", { points: poly(corners), fill: "url(#wf-grid)", opacity: 0.5 }, null, cg);
	// river
	const rv = [];
	for (let gy = b.minGy - 1; gy <= b.maxGy; gy += 0.5) rv.push([lay.riverX + Math.sin(gy / 4) * 0.7, gy]);
	const rd = pathOf(rv);
	el("path", { d: rd, stroke: MEADOW.bank, "stroke-width": 44, fill: "none", "stroke-linecap": "round", opacity: 0.7 });
	el("path", { d: rd, stroke: "#e3efed", "stroke-width": 30, fill: "none", "stroke-linecap": "round" });
	el("path", { d: rd, stroke: C.soft, "stroke-width": 20, fill: "none", "stroke-linecap": "round" });
	el("path", { d: rd, stroke: C.water, "stroke-width": 1.6, fill: "none", class: "wf-flow", opacity: 0.55 });
	const [lx, ly] = iso(lay.riverX, b.minGy - 0.5);
	el("text", { x: lx, y: ly - 10, "text-anchor": "middle", class: "wf-river-label" }, "RIVER");
}

function riverY(lay, gy) {
	return lay.riverX + Math.sin(gy / 4) * 0.7;
}

function drawSection(model, s, L, opts) {
	const dim = opts.selected && opts.selected !== s.name;
	const g = el("g", { opacity: dim ? 0.35 : 1, class: "wf-section" });
	const on = !!s.pump.running;
	const ox = L.o[0];
	const hx = L.headerX;
	const rows = L.rows;
	const byName = Object.fromEntries(s.blocks.map((b) => [b.name, b]));
	const irrigating = (name) => !!(byName[name] && byName[name].irrigating);
	const first = rows[0] ? rows[0].y : L.o[1];
	const last = rows.length ? rows[rows.length - 1].y : first;

	// pad
	const x0 = ox - 1.4, y0 = L.pump[1] - 1.2, w = L.width + 1.6, d = L.o[1] + L.depth - y0 - 0.2;
	const sel = opts.selected === s.name;
	el("polygon", {
		points: poly([[x0, y0], [x0 + w, y0], [x0 + w, y0 + d], [x0, y0 + d]]),
		fill: sel ? "rgba(34,136,131,.05)" : "rgba(255,255,255,.7)",
		stroke: sel ? "rgba(34,136,131,.45)" : "rgba(10,10,10,.07)", "stroke-width": 1, "stroke-dasharray": sel ? null : "4 4",
	}, null, g);

	// header main and laterals
	pipe([[hx, L.pump[1]], [hx, last - 0.35]], false, g);
	pipe([[hx, L.pump[1]], [hx, first - 0.35]], on, g);
	const lastFlowRow = rows.reduce((acc, r, i) => (on && r.blocks.some((b) => irrigating(b.name)) ? i : acc), -1);
	if (lastFlowRow >= 0) pipe([[hx, L.pump[1]], [hx, rows[lastFlowRow].y - 0.35]], true, g);

	rows.forEach((r) => {
		const ly = r.y - 0.35;
		const lastIrr = r.blocks.reduce((acc, b, i) => (irrigating(b.name) ? i : acc), -1);
		pipe([[hx, ly], [ox + (r.blocks.length - 1) * CELL + TILE / 2, ly]], false, g, 5);
		if (lastIrr >= 0) pipe([[hx, ly], [ox + lastIrr * CELL + TILE / 2, ly]], true, g, 5);
		if (r.group && opts.layers.labels) {
			const [tx, ty] = iso(hx - 0.4, r.y + 0.9);
			el("text", { x: tx - 4, y: ty, "text-anchor": "end", class: "wf-group" }, r.group, g);
		}
		r.blocks.forEach((pos) => {
			const b = byName[pos.name];
			if (!b) return;
			const irr = b.irrigating;
			const band = tensionBand(b.tension ? b.tension.d30 : null).key;
			const z = irr ? 6 : 3.5;
			const t = el("g", { class: "wf-tile" }, null, g);
			shadow(pos.gx, pos.gy, TILE, TILE, t, 0.06);
			box(pos.gx, pos.gy, TILE, TILE, z, TILE_TINT[irr ? "irrigating" : band], t, {
				stroke: irr ? C.water : b.valves.length ? null : C.faint,
				sw: irr ? 1.4 : b.valves.length ? 0 : 1,
				dash: b.valves.length || irr ? null : "3 2.5",
			});
			const [cx, cy] = iso(pos.gx + TILE / 2, pos.gy + TILE / 2, z);
			el("text", { x: cx, y: cy + 3.2, "text-anchor": "middle", class: irr ? "wf-tile-label on" : "wf-tile-label" }, b.label.replace(/^BLK\s+/i, ""), t);
			el("title", {}, `${b.name} · ${b.area_ha} ha`, t);
			pick(t, opts, "block", b.name);

			if (opts.layers.tensio && b.tension) {
				const [sx, sy] = iso(pos.gx + 0.28, pos.gy + 0.28, z);
				const tg = el("g", {}, null, g);
				el("circle", { cx: sx, cy: sy - 9, r: 6, fill: "transparent" }, null, tg);
				el("line", { x1: sx, y1: sy, x2: sx, y2: sy - 9, stroke: "#7d796f", "stroke-width": 1 }, null, tg);
				el("rect", { x: sx - 2.6, y: sy - 13.5, width: 5.2, height: 5.2, rx: 1.4, fill: BAND_DOT[band], stroke: "#fff", "stroke-width": 0.9 }, null, tg);
				pick(tg, opts, "tm", b.name);
			}
			if (opts.layers.valves) {
				b.valves.forEach((vn, vi) => {
					const v = model.valves[vn] || {};
					const open = v.effective_state === "ON";
					const [vx, vy] = iso(pos.gx + TILE / 2 + vi * 0.5, ly);
					const vg = el("g", {}, null, g);
					el("circle", { cx: vx, cy: vy - 4, r: 7, fill: "transparent" }, null, vg);
					el("line", { x1: vx, y1: vy, x2: vx, y2: vy - 4, stroke: "#9a958c", "stroke-width": 1 }, null, vg);
					el("ellipse", { cx: vx, cy: vy - 5, rx: 3.6, ry: 2.4, fill: open ? C.water : "#fff", stroke: open ? C.water : C.mute, "stroke-width": 1.1 }, null, vg);
					if (v.override_active) el("circle", { cx: vx + 4.5, cy: vy - 8, r: 2.1, fill: C.gold }, null, vg);
					pick(vg, opts, "valve", vn);
				});
			}
		});
	});

	const pp = pumpHouse(L.pump[0], L.pump[1], s.pump, s.name, opts, g);
	if (opts.layers.labels) {
		const n = s.blocks.filter((b) => b.irrigating).length;
		const pumpTxt = s.pump.profile ? (on ? "pump on" : "pump off") : "no Pump Profile";
		const c = callout(pp[0], pp[1], -96, -74, s.label, `${pumpTxt} · ${n} irrigating`, on ? C.water : C.mute, () => opts.onSection && opts.onSection(s.name));
		if (dim) c.setAttribute("opacity", 0.35);
	}
}

export function drawScene(svg, model, lay, opts) {
	svgRoot = svg;
	svg.innerHTML = "";
	ground(lay);
	trees(lay);

	const sections = model.sections || [];
	const running = (s) => !!(s.pump && s.pump.running);
	const fromRes = sections.filter((s) => s.source !== "River");
	const intakeOn = !!(model.intake && model.intake.running);
	const R = lay.reservoir;

	if (R) {
		shadow(R.gx, R.gy, R.w, R.d, svg, 0.09);
		box(R.gx, R.gy, R.w, R.d, 12, ["#fbfaf7", "#e7e5de", "#dcd9d1"], svg);
		el("polygon", { points: poly([[R.gx + 0.45, R.gy + 0.45, 12], [R.gx + R.w - 0.45, R.gy + 0.45, 12], [R.gx + R.w - 0.45, R.gy + R.d - 0.45, 12], [R.gx + 0.45, R.gy + R.d - 0.45, 12]]), fill: "#e9e7e1" });
		el("polygon", { points: poly([[R.gx + 0.45, R.gy + 0.45, 8], [R.gx + R.w - 0.45, R.gy + 0.45, 8], [R.gx + R.w - 0.45, R.gy + R.d - 0.45, 8], [R.gx + 0.45, R.gy + R.d - 0.45, 8]]), fill: "rgba(34,136,131,.26)" });
		const rh = el("polygon", { points: poly([[R.gx, R.gy, 12], [R.gx + R.w, R.gy, 12], [R.gx + R.w, R.gy + R.d, 12], [R.gx, R.gy + R.d, 12]]), fill: "transparent" });
		pick(rh, opts, "reservoir", "reservoir");

		const my = lay.main[1];
		pipe([[riverY(lay, my), my], [lay.main[0], my]], intakeOn);
		pipe([[lay.main[0], my], [R.gx, my]], intakeOn);
		const anyOn = fromRes.some(running);
		pipe([[R.gx + R.w, my], [lay.trunkX, my]], anyOn);
		pipe([[lay.trunkX, lay.trunkSpan[0]], [lay.trunkX, lay.trunkSpan[1]]], false);
		fromRes.forEach((s) => {
			const P = lay.sections[s.name].pump;
			if (running(s)) pipe([[lay.trunkX, my], [lay.trunkX, P[1]]], true);
			pipe([[lay.trunkX, P[1]], [P[0], P[1]]], running(s));
		});
	}
	sections.filter((s) => s.source === "River").forEach((s) => {
		const P = lay.sections[s.name].pump;
		pipe([[riverY(lay, P[1]), P[1]], [P[0], P[1]]], running(s));
	});

	sections.forEach((s) => drawSection(model, s, lay.sections[s.name], opts));

	if (R) {
		const mp = pumpHouse(lay.main[0], lay.main[1], model.intake, INTAKE_KEY, opts, svg);
		if (opts.layers.labels) {
			const res = model.reservoir || {};
			const inflow = res.inflow_m3 != null ? `in ${Math.round(res.inflow_m3).toLocaleString()} m³ · ${res.inflow_date || ""}` : "no inflow recorded";
			callout(...iso(R.gx, R.gy, 12), -59, -78, "Reservoir", inflow, C.mute, () => opts.onPick && opts.onPick("reservoir", "reservoir", null));
			const ip = model.intake;
			callout(mp[0], mp[1], -140, -58, "Main pump", ip ? (ip.running ? `on · ${ip.flow} m³/h` : "off") : "no intake profile", ip && ip.running ? C.water : C.mute);
		}
	}
}

/* The scene's bounding box in screen units, for the camera's Fit. */
export function sceneBox(lay, section = null) {
	let pts;
	if (section && lay.sections[section]) {
		const s = lay.sections[section];
		pts = [[s.pump[0] - 2, s.pump[1] - 1], [s.o[0] + s.width + 1, s.pump[1] - 1], [s.o[0] + s.width + 1, s.o[1] + s.depth + 1], [s.pump[0] - 2, s.o[1] + s.depth + 1]];
	} else {
		const b = lay.bounds;
		pts = [[b.minGx, b.minGy], [b.maxGx, b.minGy], [b.maxGx, b.maxGy], [b.minGx, b.maxGy]];
	}
	const ps = pts.map((p) => iso(...p));
	const xs = ps.map((p) => p[0]);
	const ys = ps.map((p) => p[1]);
	const pad = section ? 40 : 10;
	return { x: Math.min(...xs) - pad, y: Math.min(...ys) - pad - 60, w: Math.max(...xs) - Math.min(...xs) + pad * 2, h: Math.max(...ys) - Math.min(...ys) + pad * 2 + 60 };
}
