// Every dashboard file is loaded by the browser as an ES module. `node --check`
// on a .js file parses it as a classic script, where `key:` on its own line is a
// statement label, so a broken object literal can pass it and still kill the page.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { spawnSync } from "node:child_process";

const dir = new URL("../../public/js/dashboard/", import.meta.url);
for (const f of readdirSync(dir).filter((n) => n.endsWith(".js"))) {
	test(`${f} parses as an ES module`, () => {
		const r = spawnSync(process.execPath, ["--input-type=module", "--check"], { input: readFileSync(new URL(f, dir)) });
		assert.equal(r.status, 0, r.stderr.toString());
	});
}
