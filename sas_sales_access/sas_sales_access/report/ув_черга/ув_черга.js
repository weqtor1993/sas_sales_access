frappe.query_reports["УВ-черга"] = {
	filters: [
		{
			fieldname: "manager",
			label: __("Менеджер"),
			fieldtype: "Link",
			options: "User",
		},
	],
};
