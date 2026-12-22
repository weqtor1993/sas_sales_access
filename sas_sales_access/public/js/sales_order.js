// TZ-07 T4.2 (R-44): вигляд замовлення за типом розрахунку напрямку, кнопка «Виписати рахунок»,
// підстановка одержувача з картки клієнта.
const SAS_SAW_BUTTON = "Додати стрічкове полотно";
const SAS_SAW_GROUP = "Стрічкові пили";
const SAS_WINDOW_COLUMNS = ["sas_price_in_usd"];
const SAS_WINDOW_FIELDS = ["sas_window_sec", "sas_batch_no", "sas_batch_profit", "sas_eur_usd", "sas_eur_usd_actual", "sas_transfer_pct_actual"];

function sas_apply_calc_type(frm) {
	const cc = frm.doc.cost_center;
	const apply = (kind) => {
		const win = kind === "віконка";
		frm.fields_dict.items.grid.set_column_disp(SAS_WINDOW_COLUMNS, win);
		SAS_WINDOW_FIELDS.forEach((f) => frm.toggle_display(f, win));
	};
	if (!cc) return apply("стандартний");
	frappe.db.get_value("Cost Center", cc, "sas_calc_type").then((r) => apply((r.message || {}).sas_calc_type || "стандартний"));
}

// R-49: кнопка-помічник. Додає лише рядки полотна (кількість = штук × довжина, в метрах);
// спайку менеджер додає вручну окремим рядком (товар «Спайка …»). Ціни з прайсу підставляє сервер при збереженні.
function sas_saw_dialog(frm) {
	const dialog = new frappe.ui.Dialog({
		title: __(SAS_SAW_BUTTON),
		size: "large",
		fields: [
			{
				fieldname: "saws", fieldtype: "Table", label: __("Полотно"), cannot_add_rows: false, in_place_edit: true,
				data: [],
				fields: [
					{
						fieldname: "supplier", fieldtype: "Link", options: "Supplier", label: __("Постачальник"), in_list_view: 1, reqd: 1, columns: 3,
						// лише постачальники полотна; менеджер бачить своїх (права на сервері)
						get_query: () => ({ query: "sas_sales_access.order_logic.saw_supplier_query" }),
						onchange() {
							if (this.doc && this.doc.item_code) this.doc.item_code = "";
						},
					},
					{
						fieldname: "item_code", fieldtype: "Link", options: "Item", label: __("Полотно"), in_list_view: 1, reqd: 1, columns: 4,
						// поки не вибрано постачальника — поле недоступне; далі лише полотна цього постачальника
						read_only_depends_on: "eval:!doc.supplier",
						get_query: (doc) => ({ query: "sas_sales_access.order_logic.saw_item_query", filters: { supplier: (doc || {}).supplier || "" } }),
					},
					{ fieldname: "pieces", fieldtype: "Int", label: __("Штук"), in_list_view: 1, reqd: 1, columns: 1, default: 1 },
					{ fieldname: "length", fieldtype: "Float", label: __("Довжина, м"), in_list_view: 1, reqd: 1, columns: 1 },
				],
			},
			{ fieldname: "hint", fieldtype: "HTML", options: `<p class="text-muted">${__("Кількість у рядку = штук × довжина (метри). Спайку додайте окремим рядком вручну.")}</p>` },
		],
		primary_action_label: __("Додати в замовлення"),
		primary_action(values) {
			const rows = (values.saws || []).filter((r) => r.item_code && r.pieces > 0 && r.length > 0);
			if (!rows.length) {
				frappe.msgprint(__("Додайте хоча б один рядок: полотно, постачальник, штук і довжина."));
				return;
			}
			(frm.doc.items || []).filter((r) => !r.item_code).forEach((r) => frappe.model.clear_doc(r.doctype, r.name));
			rows.forEach((r) => {
				const row = frm.add_child("items");
				frappe.model.set_value(row.doctype, row.name, "item_code", r.item_code).then(() => {
					frappe.model.set_value(row.doctype, row.name, "supplier", r.supplier);
					frappe.model.set_value(row.doctype, row.name, "qty", flt(r.pieces) * flt(r.length));
				});
			});
			frm.refresh_field("items");
			dialog.hide();
		},
	});
	dialog.show();
}

// Кнопка у блоці кнопок таблиці «Товари» — одразу після «Додати рядок» / «Додати кілька». Бачать усі, не залежить від напрямку.
function sas_saw_button(frm) {
	const grid = frm.fields_dict.items.grid;
	grid.clear_custom_buttons();
	if (frm.doc.docstatus !== 0 || frm.doc.sas_payment_status === "оплачено") return;
	grid.add_custom_button(SAS_SAW_BUTTON, () => sas_saw_dialog(frm)).appendTo(grid.grid_buttons);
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
		sas_saw_button(frm);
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
