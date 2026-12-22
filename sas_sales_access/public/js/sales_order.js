// TZ-07 T4.2 (R-44): вигляд замовлення за типом розрахунку напрямку, кнопка «Виписати рахунок»,
// підстановка одержувача з картки клієнта.
const SAS_SAW_COLUMNS = ["sas_length_m", "sas_total_m", "sas_weld", "sas_weld_amount"];
const SAS_WINDOW_COLUMNS = ["sas_price_in_usd"];
const SAS_WINDOW_FIELDS = ["sas_window_sec", "sas_batch_no", "sas_batch_profit", "sas_eur_usd", "sas_eur_usd_actual", "sas_transfer_pct_actual"];

function sas_apply_calc_type(frm) {
	const cc = frm.doc.cost_center;
	const apply = (kind) => {
		const saw = kind === "пили";
		const win = kind === "віконка";
		frm.fields_dict.items.grid.set_column_disp(SAS_SAW_COLUMNS, saw);
		frm.fields_dict.items.grid.set_column_disp(SAS_WINDOW_COLUMNS, win);
		SAS_WINDOW_FIELDS.forEach((f) => frm.toggle_display(f, win));
	};
	if (!cc) return apply("стандартний");
	frappe.db.get_value("Cost Center", cc, "sas_calc_type").then((r) => apply((r.message || {}).sas_calc_type || "стандартний"));
}

function sas_toggle_address(frm) {
	const pickup = frm.doc.sas_carrier === "Самовивіз";
	["sas_recipient_city", "sas_recipient_region", "sas_recipient_branch"].forEach((f) => {
		frm.toggle_reqd(f, !!frm.doc.sas_carrier && !pickup);
	});
}

frappe.ui.form.on("Sales Order", {
	refresh(frm) {
		sas_apply_calc_type(frm);
		sas_toggle_address(frm);
		if (!frm.is_new() && frm.doc.sas_fop && !frm.doc.sas_invoice_no) {
			frm.add_custom_button(__("Виписати рахунок"), () => {
				frappe.call({
					method: "sas_sales_access.order_logic.issue_invoice",
					args: { order: frm.doc.name },
					freeze: true,
				}).then((r) => {
					frappe.show_alert({ message: __("Рахунок № {0}", [r.message]), indicator: "green" });
					frm.reload_doc();
				});
			});
		}
	},
	cost_center(frm) {
		sas_apply_calc_type(frm);
	},
	sas_carrier(frm) {
		sas_toggle_address(frm);
	},
	customer(frm) {
		if (!frm.doc.customer) return;
		frappe.db.get_value("Customer", frm.doc.customer, ["customer_name", "mobile_no"]).then((r) => {
			const c = r.message || {};
			if (!frm.doc.sas_recipient_name && c.customer_name) frm.set_value("sas_recipient_name", c.customer_name);
			if (!frm.doc.sas_recipient_phone && c.mobile_no) frm.set_value("sas_recipient_phone", c.mobile_no);
		});
	},
});
