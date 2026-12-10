// Звіт «Продзвін» (TZ-01 §6.2). Редагування прямо в таблиці — тільки «Завдання» і «Конкурент».
// Інші поля — через форму дзвінка / зняття. Значення перевіряє сервер: call_workflow.set_queue_field.

const SAS_EDITABLE = {
	next_call_date: "date",
	competitor: "competitor",
};

function sas_escape(value) {
	return frappe.utils.escape_html(value == null ? "" : String(value));
}

function sas_ensure_competitor_list(competitors) {
	if (!document.getElementById("sas-competitors")) {
		const list = document.createElement("datalist");
		list.id = "sas-competitors";
		document.body.appendChild(list);
	}
	const list = document.getElementById("sas-competitors");
	list.innerHTML = (competitors || []).map((c) => `<option value="${sas_escape(c)}">`).join("");
}

frappe.query_reports["Продзвін"] = {
	filters: [
		{
			fieldname: "manager",
			label: __("Менеджер"),
			fieldtype: "Link",
			options: "User",
			description: __("Менеджер бачить тільки свої рядки. Адмін може вибрати менеджера."),
		},
		{
			fieldname: "date",
			label: __("На дату"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
		},
	],

	onload: function () {
		frappe.call({
			method: "sas_sales_access.call_workflow.get_call_dictionaries",
			callback: (r) => sas_ensure_competitor_list((r.message || {}).competitors),
		});
	},

	formatter: function (value, row, column, data, default_value) {
		const kind = SAS_EDITABLE[column.fieldname];
		if (!kind || !data || !data.row) {
			return default_value;
		}
		const row_attr = `data-row="${sas_escape(data.row)}" data-field="${column.fieldname}"`;
		if (kind === "date") {
			return `<input type="date" class="sas-queue-edit form-control input-xs" ${row_attr} value="${sas_escape(value)}">`;
		}
		return `<input type="text" list="sas-competitors" class="sas-queue-edit form-control input-xs" ${row_attr} value="${sas_escape(value)}">`;
	},
};

// Делегований обробник: клітинки перемальовуються при кожному оновленні звіту.
$(document)
	.off("change.sas_queue")
	.on("change.sas_queue", ".sas-queue-edit", function () {
		const input = $(this);
		frappe.call({
			method: "sas_sales_access.call_workflow.set_queue_field",
			args: {
				row: input.data("row"),
				field: input.data("field"),
				value: input.val() || null,
			},
			freeze: false,
			callback: () => frappe.show_alert({ message: __("Збережено"), indicator: "green" }, 2),
			error: () => frappe.query_report.refresh(),
		});
	});
