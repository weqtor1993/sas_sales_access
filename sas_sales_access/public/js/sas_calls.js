// Обдзвін: спільна логіка для картки клієнта і списку. Серверна частина — customer_calls.py.
frappe.provide("frappe.sas_calls");

(function () {
	const RESULTS = ["Розмова", "НБ", "ПЗ"];
	const REMOVED_REASONS = [
		"Відмова",
		"Немає потреби",
		"Помилковий номер",
		"Переїхав / закрився",
		"Купив у конкурента",
		"Інше",
	];
	// Зсув від сьогодні для швидкого вибору дати. «Своя дата» — поле лишається порожнім.
	const PRESETS = {
		"": null,
		"1 тиждень": { days: 7 },
		"1 місяць": { months: 1 },
		"3 місяці": { months: 3 },
		"6 місяців": { months: 6 },
		"1 рік": { months: 12 },
		"Своя дата": null,
	};

	// Текст і колір статусу клієнта в обдзвоні. Використовується в індикаторах форми і списку.
	function call_indicator(doc) {
		const today = frappe.datetime.get_today();
		if (doc.call_removed_reason && !doc.next_call_date) {
			return [__("Знято: {0}", [doc.call_removed_reason]), "gray"];
		}
		if (!doc.next_call_date) {
			return [__("Без дати дзвінка"), "orange"];
		}
		if (doc.next_call_date < today) {
			const days = frappe.datetime.get_diff(today, doc.next_call_date);
			return [__("Прострочено {0} дн.", [days]), "red"];
		}
		if (doc.next_call_date === today) {
			return [__("Дзвонити сьогодні"), "blue"];
		}
		return [__("Дзвінок {0}", [frappe.datetime.str_to_user(doc.next_call_date)]), "green"];
	}

	// Діалог «Записати дзвінок»: результат, резюме, дата наступного дзвінка або причина зняття.
	function open_call_dialog(frm) {
		const today = frappe.datetime.get_today();
		const dialog = new frappe.ui.Dialog({
			title: __("Записати дзвінок: {0}", [frm.doc.customer_name || frm.doc.name]),
			fields: [
				{
					fieldname: "result",
					label: __("Результат"),
					fieldtype: "Select",
					options: RESULTS,
					default: "Розмова",
					reqd: 1,
				},
				{
					fieldname: "comment",
					label: __("Резюме"),
					fieldtype: "Small Text",
					description: __("Для розмови обов'язково. Дата занесення додається автоматично."),
				},
				{ fieldtype: "Section Break", label: __("Наступний дзвінок") },
				{
					fieldname: "preset",
					label: __("Через"),
					fieldtype: "Select",
					options: Object.keys(PRESETS),
					default: "",
					onchange() {
						const shift = PRESETS[dialog.get_value("preset")];
						if (!shift) return;
						let date = frappe.datetime.add_months(today, shift.months || 0);
						date = frappe.datetime.add_days(date, shift.days || 0);
						dialog.set_value("next_call_date", date);
					},
				},
				{
					fieldname: "next_call_date",
					label: __("Дата наступного дзвінка"),
					fieldtype: "Date",
					default: frm.doc.next_call_date || "",
				},
				{ fieldtype: "Column Break" },
				{
					fieldname: "removed_reason",
					label: __("Або зняти з обдзвону: причина"),
					fieldtype: "Select",
					options: [""].concat(REMOVED_REASONS),
					description: __("Заповнюється тільки якщо дати наступного дзвінка немає."),
				},
			],
			primary_action_label: __("Зберегти"),
			primary_action(values) {
				const isTalk = values.result === "Розмова";
				if (isTalk && !(values.comment || "").trim()) {
					frappe.msgprint(__("Для розмови опишіть резюме."));
					return;
				}
				if (!values.next_call_date && !values.removed_reason) {
					frappe.msgprint(__("Вкажіть дату наступного дзвінка або причину зняття з обдзвону."));
					return;
				}
				frappe.call({
					method: "sas_sales_access.customer_calls.log_call",
					args: {
						customer: frm.doc.name,
						result: values.result,
						comment: values.comment,
						next_call_date: values.next_call_date,
						removed_reason: values.removed_reason,
					},
					freeze: true,
					callback() {
						dialog.hide();
						frm.reload_doc();
						frappe.show_alert({ message: __("Дзвінок записано"), indicator: "green" });
					},
				});
			},
		});
		dialog.show();
	}

	frappe.sas_calls.call_indicator = call_indicator;
	frappe.sas_calls.open_call_dialog = open_call_dialog;
	frappe.sas_calls.REMOVED_REASONS = REMOVED_REASONS;
})();
