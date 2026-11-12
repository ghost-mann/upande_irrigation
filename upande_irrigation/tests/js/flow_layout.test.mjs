import { test } from "node:test";
import assert from "node:assert/strict";
import { iso, layout } from "../../public/js/dashboard/flow_layout.js";

const blocks = (n, group = "") => Array.from({ length: n }, (_, i) => ({ name: `${group}${i}`, group }));
const sec = (name, source, bl) => ({ name, source, blocks: bl, pump: {} });

test("iso projects", () => {
	const [x, y] = iso(1, 0);
	assert.equal(x.toFixed(3), "14.722");
	assert.equal(y.toFixed(3), "8.500");
});

test("river sections come first", () => {
	const lay = layout({ intake: {}, sections: [sec("R1", "Reservoir", blocks(5)), sec("V1", "River", blocks(5))] });
	assert.ok(lay.sections.V1.o[1] < lay.sections.R1.o[1]);
});

test("rows wrap at 6 and break on group", () => {
	const lay = layout({ sections: [sec("S", "Reservoir", [...blocks(8, "A"), ...blocks(3, "B")])] });
	const rows = lay.sections.S.rows;
	assert.deepEqual(rows.map((r) => r.blocks.length), [6, 2, 3]);
	assert.equal(rows[0].group, "A");
	assert.equal(rows[1].group, "");
	assert.equal(rows[2].group, "B");
	assert.ok(rows[2].y - rows[1].y > rows[1].y - rows[0].y);
});

test("no reservoir when every section is river-fed", () => {
	const lay = layout({ sections: [sec("V1", "River", blocks(4))] });
	assert.equal(lay.reservoir, null);
	assert.equal(lay.main, null);
});

test("reservoir and main pump when a section draws from it", () => {
	const lay = layout({ sections: [sec("R1", "Reservoir", blocks(4))] });
	assert.ok(lay.reservoir && lay.main);
});

test("layout handles 64-block section without overlap", () => {
	const lay = layout({ sections: [sec("E", "Reservoir", blocks(64)), sec("F", "Reservoir", blocks(23))] });
	const box = (s) => ({ x0: s.pump[0] - 1, x1: s.o[0] + s.width, y0: s.pump[1] - 1, y1: s.o[1] + s.depth });
	const a = box(lay.sections.E), b = box(lay.sections.F);
	const overlap = a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;
	assert.equal(overlap, false);
	assert.ok(lay.bounds.maxGy >= b.y1);
});
