// УВ-черга для адміна (TZ-01 §6.5). Дії погодження — ті самі, що в картці клієнта: review_uv (§4.5).
// Менеджер сюди доступу не має: get_uv_queue перевіряє роль на сервері.

frappe.query_reports["УВ-черга"] = {
	filters: [
		{
			fieldname: "manager",
			label: __("Менеджер"),
			fieldtype: "Link",
			options: "User",
		},
	],

	onload: function () {
		frappe.call({
			method: "sas_sales_access.call_workflow.get_call_dictionaries",
			callback: (r) => {
				frappe.query_reports["УВ-черга"]._return_journey = (r.message || {}).return_journey || [];
			},
		});
	},

	formatter: function (value, row, column, data, default_value) {
		if (column.fieldname !== "review_action" || !data || !data.customer) {
			return default_value;
		}
		const customer = frappe.utils.escape_html(data.customer);
		const manager = frappe.utils.escape_html(data.manager || "");
		return `<button class="btn btn-xs btn-default sas-uv-review" data-customer="${customer}" data-manager="${manager}">${__("Погодити")}</button>`;
	},
};

function sas_open_uv_review(customer, manager, customer_name) {
	const journey = frappe.query_reports["УВ-черга"]._return_journey || ["0.1", "0.2", "0.5", "0.9"];
	const dialog = new frappe.ui.Dialog({
		title: __("Погодження УВ: {0}", [customer_name || customer]),
		fields: [
			{ fieldname: "manager", label: __("Менеджер"), fieldtype: "Data", read_only: 1, default: manager },
			{
				fieldname: "action", label: __("Дія"), fieldtype: "Select", reqd: 1, default: "confirm",
				options: [
					{ label: __("Підтвердити (статус 0, остаточно)"), value: "confirm" },
					{ label: __("Повернути в продзвін"), value: "return" },
				],
			},
			{ fieldname: "new_cj", label: __("Новий статус"), fieldtype: "Select", options: journey, default: "0.1", depends_on: "eval:doc.action=='return'" },
			{ fieldname: "next_call_date", label: __("Дата наступного дзвінка"), fieldtype: "Date", depends_on: "eval:doc.action=='return'", mandatory_depends_on: "eval:doc.action=='return'" },
			{ fieldname: "comment", label: __("Коментар (в історію)"), fieldtype: "Small Text" },
		],
		primary_action_label: __("Зберегти"),
		primary_action(values) {
			frappe.call({
				method: "sas_sales_access.call_workflow.review_uv",
				args: {
					customer: customer,
					manager: manager,
					action: values.action,
					new_cj: values.new_cj || null,
					next_call_date: values.next_call_date || null,
					comment: values.comment || null,
				},
				freeze: true,
				callback() {
					dialog.hide();
					frappe.query_report.refresh();
					frappe.show_alert({ message: __("УВ погоджено"), indicator: "green" });
				},
			});
		},
	});
	dialog.show();
}

// Делегований обробник: клітинки перемальовуються при кожному оновленні звіту.
$(document)
	.off("click.sas_uv_review")
	.on("click.sas_uv_review", ".sas-uv-review", function () {
		const btn = $(this);
		sas_open_uv_review(btn.data("customer"), btn.data("manager"));
	});
