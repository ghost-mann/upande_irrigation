import { test } from "node:test";
import assert from "node:assert/strict";
import { tensionBand } from "../../public/js/dashboard/palette.js";

test("tension bands match the Weather view", () => {
	assert.equal(tensionBand(null).key, "none");
	assert.equal(tensionBand(19).key, "wet");
	assert.equal(tensionBand(20).key, "optimal");
	assert.equal(tensionBand(39).key, "optimal");
	assert.equal(tensionBand(40).key, "drying");
	assert.equal(tensionBand(59).key, "drying");
	assert.equal(tensionBand(60).key, "stressed");
	assert.equal(tensionBand(25).label, "Optimal");
	assert.equal(tensionBand(70).color, "var(--ui-hot)");
});
