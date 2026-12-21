// TZ-07 T2.6: індикатор «Застаріла» у списку цін (прапорець рахує сервер за перемикачем на постачальнику).
frappe.listview_settings["Item Price"] = {
	add_fields: ["sas_is_stale"],
	get_indicator(doc) {
		if (doc.sas_is_stale) return [__("Застаріла"), "red", "sas_is_stale,=,1"];
	},
};
