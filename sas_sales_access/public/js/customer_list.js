// TZ-02 §2 (T08) + §4.2 (T09): пункт «Імпорт» у меню «Додати клієнта» списку
// Клієнти з двома підпунктами: «Імпорт з Google-таблиць в ERP» і
// «Експорт з ERP в Google-таблиці».
//
// Видимість — тільки роль System Manager (клієнтська перевірка; серверна
// перевірка ролі вже є в api.py, T07). Менеджер (SAS Sales Manager,
// Sales User) пунктів не бачить.
//
// Діалог «dry-run → звіт → Записати» (§4.2, T09):
// - перший запуск завжди dry-run;
// - кнопка «Записати» з'являється ТІЛЬКИ після успішного dry-run;
// - перед записом — друге підтвердження (обов'язкове);
// - запис викликає той самий метод api.py з dry_run: false;
// - режим повного видалення (§4.3) з кнопки недоступний ніколи.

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

	// Кнопка «Записати» доступна лише після dry-run (§4.2).
	let dry_run_done = false;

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
			{
				fieldname: "report",
				fieldtype: "HTML",
			},
		],
		primary_action_label: __("Dry-run (без запису)"),
		primary_action(values) {
			const sheet_id = extract_sheet_id(values.sheet_id);
			if (!sheet_id) {
				frappe.msgprint(__("Не вдалося визначити ID таблиці. Вставте ID або URL."));
				return;
			}
			run_dry_run(d, method, sheet_id, is_import);
		},
	});

	function run_dry_run(dialog, api_method, sheet_id, import_mode) {
		dialog.disable_primary_action();
		frappe.call({
			method: api_method,
			args: { sheet_id, dry_run: true },
			freeze: true,
			freeze_message: __("Читання Google-таблиці…"),
			callback(r) {
				dry_run_done = true;
				render_report(dialog, r.message, import_mode);
				// «Записати» з'являється тільки після dry-run (§4.2).
				dialog.set_primary_action(__("Записати"), () => confirm_write());
				dialog.enable_primary_action();
			},
			error() {
				dialog.enable_primary_action();
			},
		});
	}

	// Запис: друге підтвердження обов'язкове (§4.2), той самий метод з dry_run: false.
	function confirm_write() {
		if (!dry_run_done) return; // «Записати» без dry-run неможлива (§4.2)
		const sheet_id = extract_sheet_id(d.get_values().sheet_id);
		if (!sheet_id) {
			frappe.msgprint(__("Не вдалося визначити ID таблиці. Вставте ID або URL."));
			return;
		}
		frappe.confirm(
			__(
				"Записати зміни {0}? Це оновить {1}. Dry-run уже виконано.",
				[is_import ? "дані в ERP" : "дані в Google-таблиці", is_import ? "ERP" : "лист"]
			),
			() => write(d, method, sheet_id, is_import)
		);
	}

	function write(dialog, api_method, sheet_id, import_mode) {
		dialog.disable_primary_action();
		frappe.call({
			method: api_method,
			args: { sheet_id, dry_run: false },
			freeze: true,
			freeze_message: __("Запис…"),
			callback(r) {
				dry_run_done = false; // після запису новий dry-run обов'язковий
				render_report(dialog, r.message, import_mode, true);
				dialog.set_primary_action(__("Dry-run (без запису)"), () =>
					run_dry_run(dialog, api_method, sheet_id, import_mode)
				);
				dialog.enable_primary_action();
			},
			error() {
				dialog.enable_primary_action();
			},
		});
	}

	d.show();
}

// З URL «https://docs.google.com/spreadsheets/d/<ID>/…» витягуємо ID;
// якщо рядок уже ID — повертаємо його.
function extract_sheet_id(value) {
	const match = String(value || "").match(/\/spreadsheets\/d\/([A-Za-z0-9_-]+)/);
	return match ? match[1] : String(value || "").trim();
}

function format_value(value) {
	if (value === null || value === undefined) return "—";
	if (Array.isArray(value)) return value.length ? value.join(", ") : "—";
	if (value && typeof value === "object") return JSON.stringify(value);
	return String(value);
}

// Звіт §4.2 (імпорт) / §5.2 (експорт) — показуємо в діалозі під полем ID.
function render_report(dialog, report, is_import, after_write) {
	if (!report) {
		dialog.set_html("report", `<p class="text-muted">${__("Порожній звіт.")}</p>`);
		return;
	}
	const title = after_write
		? __("Результат запису")
		: is_import
			? __("Звіт dry-run імпорту")
			: __("Звіт dry-run експорту");
	const lines = Object.entries(report)
		.filter(([key]) => key !== "dry_run")
		.map(
			([key, value]) =>
				`<tr><td style="padding:4px 12px 4px 0;white-space:nowrap;vertical-align:top">${frappe.utils.escape_html(key)}</td>` +
				`<td style="padding:4px 0">${frappe.utils.escape_html(format_value(value))}</td></tr>`
		);
	const note = after_write
		? ""
		: `<p class="text-muted" style="margin-top:8px">${__(
				"Нічого не записано. Натисніть «Записати» для застосування змін."
			)}</p>`;
	dialog.set_html(
		"report",
		`<h6 style="margin:12px 0 8px">${frappe.utils.escape_html(title)}</h6>` +
			`<table>${lines.join("")}</table>${note}`
	);
}