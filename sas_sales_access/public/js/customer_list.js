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
				],
			});
			groups.push({
				group: __("Персональна синхронізація"),
				options: Object.entries(PERSONAL_ACTIONS).map(([mode, action]) => ({
					label: action.label,
					icon: action.icon,
					description: action.description,
					onclick: () => open_personal_dialog(mode),
				})),
			});
			return groups;
		};

		// Меню «Додати клієнта» вже побудоване до onload — перебудувати з новими опціями.
		listview.set_primary_action();
	},
};

const LAST_URL_KEY = "sas_sheets_last_url";
const POLL_INTERVAL_MS = 3000;

function open_sheets_dialog(listview, mode) {
	const is_import = mode === "import";

	// Кнопка «Записати» доступна лише після успішного dry-run цього відкриття (§3.4).
	let dry_run_done = false;
	// Опитування статусу: один активний таймер, захист від накопичення.
	let poll_timer = null;
	let polling = false;

	const saved_url = localStorage.getItem(LAST_URL_KEY) || "";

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
			render_report(dialog, report, job_mode === "import", false);
			// «Записати» з'являється тільки після dry-run (§4.2 TZ-02).
			set_secondary_enabled(dialog, true);
		} else {
			dry_run_done = false; // після запису новий dry-run обов'язковий
			render_report(dialog, report, job_mode === "import", true);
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
				[is_import ? "дані в ERP" : "дані в Google-таблиці", is_import ? "ERP" : "лист"]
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
function render_report(dialog, report, is_import, after_write) {
	if (!report) {
		dialog.set_value("report", `<p class="text-muted">${__("Порожній звіт.")}</p>`);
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
	dialog.set_value(
		"report",
		`<h6 style="margin:12px 0 8px">${frappe.utils.escape_html(title)}</h6>` +
			`<table>${lines.join("")}</table>${note}`
	);
}

// --- Персональна синхронізація менеджерів (TZ-06) ---

const MANUAL_TABLE = "__manual__";
const DEFAULT_PERSONAL_SHEET = "база_клієнтів_персонально";

const PERSONAL_ACTIONS = {
	personal_export_ids: {
		label: __("Експорт ID клієнтів менеджера в таблицю"),
		icon: "upload",
		description: __("Лише колонка «ID клієнта»"),
		target: __("Google-таблицю"),
	},
	personal_export: {
		label: __("Експорт персональних даних в таблицю"),
		icon: "upload",
		description: __("Усі персональні колонки з ERP"),
		target: __("Google-таблицю"),
	},
	personal_import: {
		label: __("Імпорт персональних даних з таблиці"),
		icon: "download",
		description: __("Персональні колонки з таблиці в ERP"),
		target: __("ERP"),
	},
};

function open_personal_dialog(mode) {
	frappe.call({
		method: "sas_sales_access.api.get_personal_sync_tables",
		callback: (r) => show_personal_dialog(mode, r.message || []),
	});
}

function show_personal_dialog(mode, tables) {
	const action = PERSONAL_ACTIONS[mode];
	// Параметри успішного dry-run: запис іде тільки з ними. Зміна полів їх скидає.
	let checked = null;
	let timer = null;
	let closed = false;
	let d = null;

	const set_write_enabled = (enabled) =>
		d.get_secondary_btn().prop("disabled", !enabled).toggleClass("disabled", !enabled);
	const reset = () => {
		checked = null;
		set_write_enabled(false);
	};
	const manual = `eval:doc.table=="${MANUAL_TABLE}"`;

	const params = () => {
		const values = d.get_values();
		if (!values) return null;
		let args;
		if (values.table === MANUAL_TABLE) {
			args = {
				manager_email: values.manager_email,
				sheet_id: extract_sheet_id(values.sheet_id),
				sheet_name: values.sheet_name,
			};
		} else {
			const row = tables.find((t) => t.manager_email === values.table);
			args = row && {
				manager_email: row.manager_email,
				sheet_id: row.spreadsheet_id,
				sheet_name: row.sheet_name,
			};
		}
		if (!args || !args.manager_email || !args.sheet_id || !args.sheet_name) {
			frappe.msgprint(__("Вкажіть менеджера, ID таблиці та назву листа."));
			return null;
		}
		return args;
	};

	const finish = (html) => {
		d.enable_primary_action();
		d.set_value("report", html);
	};
	const fail = (message) =>
		finish(
			`<div class="text-danger" style="margin-top:12px;white-space:pre-wrap">${frappe.utils.escape_html(
				message || __("Помилка виконання задачі.")
			)}</div>`
		);

	const poll = (job, args, dry_run) => {
		if (closed) return;
		frappe.call({
			method: "sas_sales_access.api.get_sheets_job_status",
			args: { job },
			callback(r) {
				const { status, report, error_message } = r.message;
				if (status === "Error") return fail(error_message);
				if (status !== "Done") {
					timer = setTimeout(() => poll(job, args, dry_run), POLL_INTERVAL_MS);
					return;
				}
				render_report(d, report, mode === "personal_import", !dry_run);
				d.enable_primary_action();
				if (dry_run) {
					checked = args;
					set_write_enabled(true);
				}
			},
			error() {
				timer = setTimeout(() => poll(job, args, dry_run), POLL_INTERVAL_MS);
			},
		});
	};

	const start = (args, dry_run) => {
		reset();
		d.disable_primary_action();
		d.set_value(
			"report",
			`<p class="text-muted" style="margin-top:8px">${__(
				"Виконується у фоні… Вікно можна закрити, задача не зупиниться (список SAS Sheets Sync Job)."
			)}</p>`
		);
		frappe.call({
			method: "sas_sales_access.api.start_personal_job",
			args: Object.assign({ mode, dry_run }, args),
			callback: (r) => poll(r.message.job, args, dry_run),
			error: () => fail(__("Помилка запуску задачі.")),
		});
	};

	d = new frappe.ui.Dialog({
		title: action.label,
		fields: [
			{
				fieldname: "table",
				fieldtype: "Select",
				label: __("Таблиця менеджера"),
				reqd: 1,
				options: tables
					.map((t) => ({
						label: `${t.manager_email} — ${t.spreadsheet_id}`,
						value: t.manager_email,
					}))
					.concat([{ label: __("Ввести ID таблиці вручну"), value: MANUAL_TABLE }]),
				default: tables.length ? tables[0].manager_email : MANUAL_TABLE,
				onchange: () => d && reset(),
			},
			{
				fieldname: "manager_email",
				fieldtype: "Link",
				options: "User",
				label: __("Менеджер"),
				depends_on: manual,
				mandatory_depends_on: manual,
				onchange: () => d && reset(),
			},
			{
				fieldname: "sheet_id",
				fieldtype: "Data",
				label: __("ID або URL Google-таблиці"),
				depends_on: manual,
				mandatory_depends_on: manual,
				onchange: () => d && reset(),
			},
			{
				fieldname: "sheet_name",
				fieldtype: "Data",
				label: __("Назва листа"),
				default: DEFAULT_PERSONAL_SHEET,
				depends_on: manual,
				mandatory_depends_on: manual,
				onchange: () => d && reset(),
			},
			{ fieldname: "report", fieldtype: "HTML" },
		],
		primary_action_label: __("Dry-run (без запису)"),
		primary_action() {
			const args = params();
			if (args) start(args, true);
		},
		secondary_action_label: __("Записати (після dry-run)"),
		secondary_action() {
			const args = checked;
			if (!args) return;
			frappe.confirm(
				__("Записати зміни в {0} для менеджера {1}?", [action.target, args.manager_email]),
				() => start(args, false)
			);
		},
	});

	const original_onhide = d.onhide;
	d.onhide = () => {
		closed = true;
		clearTimeout(timer);
		if (typeof original_onhide === "function") original_onhide();
	};
	d.show();
	set_write_enabled(false);
}
