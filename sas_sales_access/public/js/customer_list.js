// TZ-05 §3.4: фонова синхронізація Google-таблиць (варіант Б TZ-02).
//
// Пункт «Імпорт» у меню «Додати клієнта» списку Клієнти: «Імпорт з Google-таблиць
// в ERP» і «Експорт з ERP в Google-таблиці». Видимість — тільки System Manager
// (клієнтська перевірка; серверна — api.py, T07). Менеджер пунктів не бачить.
//
// Механізм (TZ-05):
// - dry-run і запис виконуються на сервері у фоновій черзі (start_sheets_job);
//   HTTP-запити миттєві, діалог опитує get_sheets_job_status кожні 3 с;
// - результат (звіт) або помилка ЗАВЖДИ показуються в діалозі;
// - ID/URL таблиці можна запам'ятати (галочка, localStorage sas_sheets_last_url);
// - потік «dry-run → звіт → Записати» зберігається (рішення власника 2026-12-11):
//   кнопка «Записати» неактивна, доки dry-run цього відкриття не завершився успішно;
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
					{
						label: __("Експорт ID клієнтів в Google-таблиці"),
						icon: "upload",
						description: __("Записати лише ID клієнтів (одна колонка); решту дані підтягуються формулами"),
						onclick: () => open_sheets_dialog(listview, "export_ids"),
					},
				],
			});
			return groups;
		};

		// Меню «Додати клієнта» вже побудоване до onload — перебудувати з новими опціями.
		listview.set_primary_action();
	},
};

const LAST_URL_KEY = "sas_sheets_last_url";
const POLL_INTERVAL_MS = 3000;

// Назви діалогів за режимом задачі (import / export / export_ids).
const MODE_TITLES = {
	import: __("Імпорт з Google-таблиць в ERP"),
	export: __("Експорт з ERP в Google-таблиці"),
	export_ids: __("Експорт ID клієнтів в Google-таблиці"),
};

function open_sheets_dialog(listview, mode) {
	// Кнопка «Записати» доступна лише після успішного dry-run цього відкриття (§3.4).
	let dry_run_done = false;
	// Опитування статусу: один активний таймер, захист від накопичення.
	let poll_timer = null;
	let polling = false;

	const saved_url = localStorage.getItem(LAST_URL_KEY) || "";

	const d = new frappe.ui.Dialog({
		title: MODE_TITLES[mode] || __("Синхронізація з Google-таблицею"),
		fields: [
			{
				fieldname: "sheet_id",
				fieldtype: "Data",
				label: __("ID або URL Google-таблиці"),
				reqd: 1,
				default: saved_url,
				description: __("Можна вставити повне посилання на таблицю"),
			},
			{
				fieldname: "remember_url",
				fieldtype: "Check",
				label: __("Запам'ятати URL таблиці"),
				default: saved_url ? 1 : 0,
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
			start_job(d, mode, sheet_id, true);
		},
		secondary_action_label: __("Записати (після dry-run)"),
		secondary_action() {
			confirm_write();
		},
	});

	// Кнопка запису неактивна до завершення dry-run (§3.4, §4.2 TZ-02).
	// Увага: у frappe v16 Dialog НЕ має set_html / disable_secondary_action —
	// HTML-поле оновлюється через set_value, а стан вторинної кнопки —
	// через DOM (.btn-modal-secondary). Виклики неіснуючих методів кидали
	// TypeError при показі діалогу (регресія 2026-12-11).
	d.$wrapper.on("show.bs.modal", () => {
		set_secondary_enabled(d, false);
	});

	function set_secondary_enabled(dialog, enabled) {
		dialog.get_secondary_btn().prop("disabled", !enabled).toggleClass("disabled", !enabled);
	}

	function start_job(dialog, job_mode, sheet_id, dry_run) {
		stop_polling();
		dry_run_done = false;
		dialog.set_value("report", "");
		dialog.disable_primary_action();
		set_secondary_enabled(dialog, false);
		dialog.set_value(
			"report",
			`<p class="text-muted" style="margin-top:8px">${__(
				"Виконується… (це може тривати кілька хвилин)"
			)}</p>`
		);

		frappe.call({
			method: "sas_sales_access.api.start_sheets_job",
			args: { mode: job_mode, sheet_id, dry_run },
			callback(r) {
				poll_job(dialog, job_mode, sheet_id, dry_run, r.message.job);
			},
			error(r) {
				// Помилка запуску (роль, конкурентна задача) — показуємо в діалозі (§3.4).
				dialog.enable_primary_action();
				set_secondary_enabled(dialog, true);
				show_error(
					dialog,
					(r && r.message && r.message.message) || __("Помилка запуску задачі.")
				);
			},
		});
	}

	function poll_job(dialog, job_mode, sheet_id, dry_run, job) {
		polling = true;
		const tick = () => {
			frappe.call({
				method: "sas_sales_access.api.get_sheets_job_status",
				args: { job },
				callback(r) {
					const status = r.message.status;
					if (status === "Done") {
						stop_polling();
						on_done(dialog, job_mode, sheet_id, dry_run, r.message.report);
					} else if (status === "Error") {
						stop_polling();
						dialog.enable_primary_action();
						if (dry_run) set_secondary_enabled(dialog, true);
						show_error(dialog, r.message.error_message);
					} else if (polling) {
						poll_timer = setTimeout(tick, POLL_INTERVAL_MS);
					}
				},
				error() {
					// Тимчасова помилка опитування — продовжуємо спробувати.
					if (polling) poll_timer = setTimeout(tick, POLL_INTERVAL_MS);
				},
			});
		};
		tick();
	}

	function stop_polling() {
		polling = false;
		if (poll_timer) {
			clearTimeout(poll_timer);
			poll_timer = null;
		}
	}

	function on_done(dialog, job_mode, sheet_id, dry_run, report) {
		if (dry_run) {
			dry_run_done = true;
			render_report(dialog, report, job_mode, false);
			// «Записати» з'являється тільки після dry-run (§4.2 TZ-02).
			set_secondary_enabled(dialog, true);
		} else {
			dry_run_done = false; // після запису новий dry-run обов'язковий
			render_report(dialog, report, job_mode, true);
		}
		dialog.enable_primary_action();
	}

	// Запис: друге підтвердження обов'язкове (§4.2 TZ-02), той самий механізм з dry_run: false.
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
				[mode === "import" ? "дані в ERP" : "дані в Google-таблиці", mode === "import" ? "ERP" : "лист"]
			),
			() => {
				// Успішний запуск — зберігаємо/очищаємо URL згідно з галочкою (§3.4).
				const values = d.get_values();
				if (values.remember_url) {
					localStorage.setItem(LAST_URL_KEY, extract_sheet_id(values.sheet_id) || values.sheet_id);
				} else {
					localStorage.removeItem(LAST_URL_KEY);
				}
				start_job(d, mode, sheet_id, false);
			}
		);
	}

	// Діалог закрито під час виконання — зупиняємо опитування; фонова задача
	// на сервері не переривається (§3.4).
	const original_onhide = d.onhide;
	d.onhide = () => {
		stop_polling();
		if (typeof original_onhide === "function") original_onhide();
	};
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

// Помилка фонової задачі — текстом у діалозі (§3.4), не msgprint.
function show_error(dialog, message) {
	dialog.set_value(
		"report",
		`<div class="text-danger" style="margin-top:12px;white-space:pre-wrap">${frappe.utils.escape_html(
			message || __("Помилка виконання задачі.")
		)}</div>`
	);
}

// Звіт §4.2 (імпорт) / §5.2 (експорт) — показуємо в діалозі під полем ID.
function render_report(dialog, report, mode, after_write) {
	if (!report) {
		dialog.set_value("report", `<p class="text-muted">${__("Порожній звіт.")}</p>`);
		return;
	}
	const title = after_write
		? __("Результат запису")
		: mode === "import"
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
	dialog.set_value(
		"report",
		`<h6 style="margin:12px 0 8px">${frappe.utils.escape_html(title)}</h6>` +
			`<table>${lines.join("")}</table>${note}`
	);
}