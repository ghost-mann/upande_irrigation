// The pump picker lists active section pumps: the main pump is logged in Water Transfer.
frappe.ui.form.on("Electricity Meter Reading", {
	setup(frm) {
		frm.set_query("pump", () => ({ filters: { pump_role: "Section pump", is_active: 1 } }));
	},
});
