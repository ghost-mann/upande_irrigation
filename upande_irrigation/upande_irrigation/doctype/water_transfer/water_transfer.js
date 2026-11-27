// The pump is the farm's main pump (Reservoir intake).
frappe.ui.form.on("Water Transfer", {
	setup(frm) {
		frm.set_query("pump", () => ({ filters: { pump_role: "Reservoir intake", ...(frm.doc.farm ? { farm: frm.doc.farm } : {}) } }));
	},
});
