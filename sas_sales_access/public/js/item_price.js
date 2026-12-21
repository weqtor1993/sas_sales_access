// TZ-07 T2.6: попередження на формі застарілої ціни.
frappe.ui.form.on("Item Price", {
	refresh(frm) {
		if (frm.doc.sas_is_stale) {
			frm.dashboard.set_headline_alert(
				__("Ціна застаріла: давно не підтверджена постачальником"), "red"
			);
		}
	},
});
