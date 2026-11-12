/* Water flow — where everything sits on the isometric ground.
 *
 * Pure: takes the api.flow.fetch payload, returns grid positions. No DOM, so it
 * runs under `node --test` (tests/js/flow_layout.test.mjs).
 *
 * Grid units: gx runs down-right on screen, gy down-left. The river runs along
 * gx = riverX. River-fed sections are stacked from the top at gx = 7; reservoir-fed
 * ones below them at gx = 21, behind a trunk main at gx = 15 that the reservoir
 * (fed by the main pump off the river) supplies. Each section's pump sits at its
 * head corner, its header main runs down the left edge, and blocks fill rows of
 * at most COLS, a new row (and a little extra room) for each name group.
 */

export const U = 17;
export const CELL = 2.05;
export const TILE = 1.6;
export const COLS = 6;

const GROUP_GAP = 0.7;
const SECTION_GAP = 6.5;
const RIVER_X = -1.2;
const RIVER_SECTION_X = 7;
const RESERVOIR_SECTION_X = 21;
const TRUNK_X = 15;
const RES = { gx: 6.5, size: 6.4 };
const MAIN_X = 2.6;

export function iso(gx, gy, z = 0) {
	return [(gx - gy) * U * 0.866, (gx + gy) * U * 0.5 - z];
}

function rowsOf(blocks) {
	const rows = [];
	let prev = null;
	(blocks || []).forEach((b) => {
		const g = b.group || "";
		const last = rows[rows.length - 1];
		if (!last || g !== prev || last.blocks.length === COLS) {
			rows.push({ group: g !== prev ? g : "", newGroup: g !== prev && rows.length > 0, blocks: [] });
			prev = g;
		}
		rows[rows.length - 1].blocks.push(b);
	});
	return rows;
}

function place(section, ox, oy) {
	const rows = rowsOf(section.blocks);
	let y = oy;
	rows.forEach((r) => {
		if (r.newGroup) y += GROUP_GAP;
		r.y = y;
		r.blocks = r.blocks.map((b, i) => ({ name: b.name, gx: ox + i * CELL, gy: y }));
		y += CELL;
	});
	const width = Math.max(1, ...rows.map((r) => r.blocks.length)) * CELL;
	return {
		o: [ox, oy],
		width,
		depth: Math.max(CELL, y - oy),
		pump: [ox - 0.95, oy - 2.4],
		headerX: ox - 0.95,
		rows: rows.map(({ y: ry, group, blocks }) => ({ y: ry, group, blocks })),
	};
}

export function layout(model) {
	const sections = (model && model.sections) || [];
	const river = sections.filter((s) => s.source === "River");
	const fromRes = sections.filter((s) => s.source !== "River");
	const out = { riverX: RIVER_X, main: null, reservoir: null, trunkX: TRUNK_X, sections: {}, bounds: null, end: 0 };

	let y = 2.4;
	river.forEach((s) => {
		const p = place(s, RIVER_SECTION_X, y);
		out.sections[s.name] = p;
		y = p.o[1] + p.depth + SECTION_GAP;
	});
	if (fromRes.length) {
		y = Math.max(y, 8);
		fromRes.forEach((s) => {
			const p = place(s, RESERVOIR_SECTION_X, y);
			out.sections[s.name] = p;
			y = p.o[1] + p.depth + SECTION_GAP;
		});
		const pumps = fromRes.map((s) => out.sections[s.name].pump[1]);
		const mid = (Math.min(...pumps) + Math.max(...pumps)) / 2;
		out.reservoir = { gx: RES.gx, gy: mid - RES.size / 2, w: RES.size, d: RES.size };
		out.main = [MAIN_X, mid];
		out.trunkSpan = [Math.min(mid, ...pumps), Math.max(mid, ...pumps)];
	}
	out.end = y;

	const all = Object.values(out.sections);
	out.bounds = {
		minGx: RIVER_X - 2,
		minGy: Math.min(-3, ...all.map((s) => s.pump[1] - 2)),
		maxGx: Math.max(RESERVOIR_SECTION_X, ...all.map((s) => s.o[0] + s.width + 1)),
		maxGy: Math.max(y - SECTION_GAP + 1, ...all.map((s) => s.o[1] + s.depth + 1)),
	};
	return out;
}
