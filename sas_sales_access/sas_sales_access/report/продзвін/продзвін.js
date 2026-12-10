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
};
