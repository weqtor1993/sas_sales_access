// Картка клієнта: кнопка «Записати дзвінок» і статус обдзвону у заголовку.
frappe.ui.form.on("Customer", {
	refresh(frm) {
		if (frm.is_new()) return;

		frm.add_custom_button(__("Записати дзвінок"), () => frappe.sas_calls.open_call_dialog(frm)).addClass("btn-primary-light");

		const [label, color] = frappe.sas_calls.call_indicator(frm.doc);
		frm.page.set_indicator(label, color);
	},
});
