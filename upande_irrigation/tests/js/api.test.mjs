import { test } from "node:test";
import assert from "node:assert/strict";
import { shouldBounce, cookieUser } from "../../public/js/dashboard/api.js";

test("shouldBounce: only a 403 for a session that is really gone sends the user to login", () => {
	/* a permission error for a logged-in user stays on the page */
	assert.equal(shouldBounce(403, { user: "manager@example.com" }), false);
	/* Guest, no user cookie (Frappe clears it on expiry), or the server says expired */
	assert.equal(shouldBounce(403, { user: "Guest" }), true);
	assert.equal(shouldBounce(403, { user: "" }), true);
	assert.equal(shouldBounce(403, {}), true);
	assert.equal(shouldBounce(403, { user: "manager@example.com", sessionExpired: 1 }), true);
	/* other statuses never bounce */
	assert.equal(shouldBounce(417, { user: "Guest" }), false);
	assert.equal(shouldBounce(500, { sessionExpired: 1 }), false);
});

test("cookieUser reads Frappe's user_id cookie", () => {
	assert.equal(cookieUser("sid=abc; user_id=manager%40example.com; system_user=yes"), "manager@example.com");
	assert.equal(cookieUser("user_id=Guest"), "Guest");
	assert.equal(cookieUser("sid=abc"), "");
	assert.equal(cookieUser(""), "");
});
