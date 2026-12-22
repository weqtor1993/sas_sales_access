// TZ-07 T2.6: попередження на формі застарілої ціни.
frappe.ui.form.on("Item Price", {
	setup(frm) {
		// R-50: спайка до полотна — лише спайки цього постачальника
		frm.set_query("sas_weld_item", () => ({
			query: "sas_sales_access.order_logic.saw_weld_query",
			filters: { supplier: frm.doc.supplier || "" },
		}));
	},
	refresh(frm) {
		if (frm.doc.sas_is_stale) {
			frm.dashboard.set_headline_alert(
				__("Ціна застаріла: давно не підтверджена постачальником"), "red"
			);
		}
	},
});
