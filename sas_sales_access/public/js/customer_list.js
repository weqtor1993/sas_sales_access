// TZ-02 §2 (T08): пункт «Імпорт» у меню «Додати клієнта» списку Клієнти
// з двома підпунктами: «Імпорт з Google-таблиць в ERP» і
// «Експорт з ERP в Google-таблиці».
//
// Видимість — тільки роль System Manager (клієнтська перевірка; серверна
// перевірка ролі вже є в api.py, T07). Менеджер (SAS Sales Manager,
// Sales User) пунктів не бачить.
//
// Діалог «dry-run → звіт → Записати» — T09 (§4.2). Зараз пункт відкриває
// мінімальний діалог із ID таблиці та кнопкою dry-run.

frappe.listview_settings["Customer"] = {
	onload(listview) {
		if (!frappe.user.has_role("System Manager")) return;

		const original_get_create_options = listview.get_create_options.bind(listview);
		listview.get_create_options = () => {
			const groups = original_get_create_options() || [];
			groups.push({
				group: __("Імпорт"),
				options: [
					{
						label: __("Імпорт з Google-таблиць в ERP"),
						icon: "download",
						description: __("Оновити клієнтів і контакти з Google-таблиць"),
						onclick: () => open_sheets_dialog(listview, "import"),
					},
					{
						label: __("Експорт з ERP в Google-таблиці"),
						icon: "upload",
						description: __("Записати спільні поля з ERP у Google-таблиці"),
						onclick: () => open_sheets_dialog(listview, "export"),
					},
				],
			});
			return groups;
		};

		// Меню «Додати клієнта» вже побудоване до onload — перебудувати з новими опціями.
		listview.set_primary_action();
	},
};

function open_sheets_dialog(listview, mode) {
	const is_import = mode === "import";
	const method = is_import
		? "sas_sales_access.api.import_sheets"
		: "sas_sales_access.api.export_sheets";

	const d = new frappe.ui.Dialog({
		title: is_import
			? __("Імпорт з Google-таблиць в ERP")
			: __("Експорт з ERP в Google-таблиці"),
		fields: [
			{
				fieldname: "sheet_id",
				fieldtype: "Data",
				label: __("ID або URL Google-таблиці"),
				reqd: 1,
				description: __("Можна вставити повне посилання на таблицю"),
			},
		],
		primary_action_label: __("Dry-run (без запису)"),
		primary_action(values) {
			const sheet_id = extract_sheet_id(values.sheet_id);
			if (!sheet_id) {
				frappe.msgprint(__("Не вдалося визначити ID таблиці. Вставте ID або URL."));
				return;
			}
			d.disable_primary_action();
			frappe.call({
				method,
				args: { sheet_id, dry_run: true },
				freeze: true,
				freeze_message: __("Читання Google-таблиці…"),
				callback(r) {
					d.hide();
					show_report(r.message, is_import);
				},
				error() {
					d.enable_primary_action();
				},
			});
		},
	});
	d.show();
}

// З URL «https://docs.google.com/spreadsheets/d/<ID>/…» витягуємо ID;
// якщо рядок уже ID — повертаємо його.
function extract_sheet_id(value) {
	const match = String(value || "").match(/\/spreadsheets\/d\/([A-Za-z0-9_-]+)/);
	return match ? match[1] : String(value || "").trim();
}

function format_value(value) {
	if (Array.isArray(value)) return value.join(", ");
	if (value && typeof value === "object") return JSON.stringify(value);
	return String(value);
}

// Тимчасовий показ звіту (T09 замінить на повний діалог «звіт → Записати»).
function show_report(report, is_import) {
	if (!report) {
		frappe.msgprint(__("Порожній звіт."));
		return;
	}
	const lines = Object.entries(report).map(
		([key, value]) =>
			`<tr><td style="padding:4px 12px 4px 0;white-space:nowrap">${frappe.utils.escape_html(key)}</td>` +
			`<td style="padding:4px 0">${frappe.utils.escape_html(format_value(value))}</td></tr>`
	);
	frappe.msgprint({
		title: is_import
			? __("Звіт dry-run імпорту")
			: __("Звіт dry-run експорту"),
		message: `<table>${lines.join("")}</table>`,
	});
}