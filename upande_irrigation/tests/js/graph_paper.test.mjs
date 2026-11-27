import { test } from "node:test";
import assert from "node:assert/strict";

/* graphPaper only needs a host with innerHTML, classList and querySelectorAll. */
function host() {
	return { innerHTML: "", classList: { add() {} }, querySelectorAll: () => [] };
}
globalThis.window = { matchMedia: () => ({ matches: true }), innerWidth: 1200, innerHeight: 800 };
globalThis.document = { createElement: () => ({ classList: { add() {}, remove() {} }, style: {} }), body: { appendChild() {} } };
const { graphPaper } = await import("../../public/js/dashboard/charts.js");

const rects = (html) => (html.match(/<rect class="gp-bar"/g) || []).length;

test("grouped bars draw one bar per non-null value", () => {
	const h = host();
	graphPaper(h, {
		labels: ["1 Nov", "2 Nov", "3 Nov"],
		groups: [
			{ label: "56 ha", color: "#228883", values: [10, null, 30] },
			{ label: "65 ha", color: "#c25a2e", values: [5, 6, 7] },
		],
		unit: "m³",
	});
	assert.equal(rects(h.innerHTML), 5);
});

test("target ticks and reference lines are drawn", () => {
	const h = host();
	graphPaper(h, {
		labels: ["a", "b"],
		groups: [{ label: "s", color: "#000", values: [1, 2], targets: [3, 3] }],
		refs: [{ value: 2.5, label: "median" }],
	});
	assert.equal((h.innerHTML.match(/target-tick/g) || []).length, 2);
	assert.match(h.innerHTML, />median</);
});

test("axis ticks are exact numbers, not 1.5k", () => {
	const h = host();
	graphPaper(h, { labels: ["a"], bars: { label: "m³", color: "#000", values: [1500] } });
	assert.match(h.innerHTML, />1,000</);
	assert.doesNotMatch(h.innerHTML, /\dk</);
});

test("an all-empty chart says so", () => {
	const h = host();
	graphPaper(h, { labels: ["a"], groups: [{ label: "s", color: "#000", values: [null] }], empty: "No readings in this period." });
	assert.match(h.innerHTML, /No readings in this period\./);
});

test("targets alone do not count as data", () => {
	const h = host();
	graphPaper(h, { labels: ["a", "b"], groups: [{ label: "s", color: "#000", values: [null, null], targets: [5, 5] }], empty: "No water meter readings." });
	assert.match(h.innerHTML, /No water meter readings\./);
});
