// Картка клієнта: дії обдзвону (TZ-01 §6.4, §4.4, §6.5; TZ-04). Логіка — у call_workflow.py, тут тільки форми.
frappe.provide("sas.calls");

(function () {
	let dicts = null;

	// Підписи швидких кнопок результату (TZ-04 R-5). Значення в базі — ті самі, що в dictionaries.md.
	const QUICK_LABELS = {
		"НБ": __("Не взяв трубку"),
		"поза зоною": __("Поза зоною"),
		"збив": __("Збив дзвінок"),
	};
	// Швидкі дати завдання (TZ-04 §3): [підпис, місяців, днів].
	const DATE_PRESETS = [
		[__("завтра"), () => frappe.datetime.add_days(frappe.datetime.get_today(), 1)],
		[__("+7 днів"), () => preset_date(0, 7)],
		[__("наступний понеділок"), () => next_monday()],
		[__("+1 міс"), () => preset_date(1, 0)],
		[__("+3 міс"), () => preset_date(3, 0)],
		[__("+6 міс"), () => preset_date(6, 0)],
	];
	// Швидкі фрази для резюме (TZ-04 v1.3): натискання вставляє текст у поле. Персональні: кожен менеджер
	// має свій список у налаштуваннях користувача (frappe.model.user_settings), «+ Своє» його доповнює.
	const RESUME_KEY = "sas_quick_notes";
	const DEFAULT_RESUME_PHRASES = [QUICK_LABELS["НБ"], QUICK_LABELS["поза зоною"], QUICK_LABELS["збив"]];
	const BOX_STYLE = "border:1px solid var(--border-color);border-radius:var(--border-radius);padding:12px;margin-bottom:12px;";

	function load_dicts(callback) {
		if (dicts) return callback(dicts);
		frappe.call({
			method: "sas_sales_access.call_workflow.get_call_dictionaries",
			callback(r) {
				dicts = r.message;
				callback(dicts);
			},
		});
	}

	function preset_date(months, days) {
		let d = frappe.datetime.add_months(frappe.datetime.get_today(), months || 0);
		return frappe.datetime.add_days(d, days || 0);
	}

	// Наступний понеділок строго після сьогодні (якщо сьогодні понеділок — через тиждень).
	function next_monday() {
		const today = frappe.datetime.get_today();
		const weekday = frappe.datetime.str_to_obj(today).getDay(); // 0 — неділя, 1 — понеділок
		return frappe.datetime.add_days(today, ((8 - weekday) % 7) || 7);
	}


	function is_admin() {
		return frappe.user.has_role("System Manager");
	}

	// Кеш рядків історії за name — для кнопок ✎/🗑 (get_call_history повертає повні дані рядка).
	const sas_hist_rows = {};

	// Чи призначений поточний користувач клієнту (є рядок Customer Manager). Адмін без рядка — лише історія.
	function has_own_row(frm) {
		return (frm.doc.managers || []).some((r) => r.user === frappe.session.user);
	}

	function esc(value) {
		return frappe.utils.escape_html(value == null ? "" : String(value));
	}

	// ---- запис дзвінка: блоки 2 і 3 «Огляду» (TZ-04 T03, R-1, R-3, R-4, R-8; v1.3 — розкладка) ----

	function submit_call(frm, values, result, text) {
		frappe.call({
			method: "sas_sales_access.call_workflow.record_call",
			args: {
				customer: frm.doc.name,
				result: result,
				text: text || null,
				next_call_date: values.next_call_date || null,
				customer_journey: values.customer_journey || null,
				funnel_stage: values.funnel_stage || null,
				competitor: values.competitor || null,
			},
			freeze: true,
			callback() {
				frm.reload_doc();
				frappe.show_alert({ message: __("Дзвінок записано"), indicator: "green" });
			},
		});
	}

	// Збирає значення всіх груп полів блоків 2 і 3; null, якщо якесь обов'язкове порожнє.
	function collect(groups) {
		const out = {};
		for (const g of groups) {
			const values = g.get_values();
			if (!values) return null;
			Object.assign(out, values);
		}
		return out;
	}

	function resume_phrases() {
		const saved = frappe.get_user_settings("Customer", RESUME_KEY);
		return Array.isArray(saved) && saved.length ? saved : DEFAULT_RESUME_PHRASES;
	}

	function add_resume_phrase(frm, phrase) {
		frappe.model.user_settings.save("Customer", RESUME_KEY, resume_phrases().concat([phrase])).then(() => {
			render_call_forms(frm);
		});
	}

	// Натискання швидкої фрази замінює текст у резюме фразою з кнопки.
	function set_phrase(group, phrase) {
		group.set_value("text", phrase);
	}

	// Блок «Статус дзвінка» (CJ, воронка, конкурент), блок «Резюме» і блок «Завдання» — один стан полів і кнопок.
	function render_call_forms(frm) {
		const status_fields = ["call_fields_html", "call_funnel_html", "call_competitor_html"].map((name) => frm.get_field(name));
		const resume_field = frm.get_field("call_block_html");
		const task_field = frm.get_field("call_task_html");
		if (status_fields.some((f) => !f) || !resume_field || !task_field || frm.is_new()) return;
		load_dicts((d) => {
			const own_row = has_own_row(frm);
			status_fields.forEach((f) => f.$wrapper.empty());
			const resume_wrap = $(`<div class="sas-call-block"></div>`);
			resume_field.$wrapper.empty().append(resume_wrap);
			const task_wrap = $(`<div class="sas-call-block"></div>`);
			task_field.$wrapper.empty().append(task_wrap);

			const groups = [];
			// Кожен статус — окремий HTML-блок на всю ширину «Огляду» (підпис — label самого поля).
			if (own_row) {
				[
					[status_fields[0], "customer_journey", __("Customer Journey"), d.journey],
					[status_fields[1], "funnel_stage", __("Воронка"), d.funnel],
					[status_fields[2], "competitor", __("Конкурент"), d.competitors],
				].forEach(([field, fieldname, label, options]) => {
					const group = new frappe.ui.FieldGroup({
						parent: $("<div></div>").appendTo(field.$wrapper),
						fields: [{ fieldname: fieldname, label: label, fieldtype: "Select", options: [""].concat(options) }],
					});
					group.make();
					// Нативне правило Frappe обмежує select 50% ширини колонки. Перевизначаємо inline лише для цього поля.
					const control = group.fields_dict[fieldname].$wrapper;
					control.css("max-width", "100%").find(".input-max-width").addBack(".input-max-width").css("max-width", "100%");
					groups.push(group);
				});
			} else {
				status_fields[0].$wrapper.append(`<div class="text-muted small">${esc(__("Клієнт не призначений вам: запис історії без зміни статусу і черги."))}</div>`);
			}

			const resume_box = $(`<div style="${BOX_STYLE}"></div>`).appendTo(resume_wrap);
			const text_group = new frappe.ui.FieldGroup({
				parent: $("<div></div>").appendTo(resume_box),
				fields: [{ fieldname: "text", label: __("Резюме"), fieldtype: "Small Text", description: __("Для розмови і «інше» обов'язково.") }],
			});
			text_group.make();
			text_group.fields_dict.text.$wrapper.find("textarea").css("height", "100px");
			groups.push(text_group);

			// Швидкі фрази: вставляють текст у резюме. «+ Своє» додає власну фразу (персонально).
			const phrases = $(`<div class="mb-2"></div>`).appendTo(resume_box);
			resume_phrases().forEach((phrase) => {
				$(`<button class="btn btn-default btn-xs mr-1 mb-1">${esc(phrase)}</button>`)
					.appendTo(phrases)
					.on("click", () => set_phrase(text_group, phrase));
			});
			$(`<button class="btn btn-default btn-xs mb-1">${esc(__("+ Своє"))}</button>`)
				.appendTo(phrases)
				.on("click", () =>
					frappe.prompt(
						[{ fieldname: "phrase", label: __("Швидка фраза"), fieldtype: "Data", reqd: 1 }],
						(values) => add_resume_phrase(frm, values.phrase.trim()),
						__("Нова швидка фраза"),
					),
				);

			if (own_row) {
				const task_box = $(`<div style="${BOX_STYLE}"></div>`).appendTo(task_wrap);
				const date_group = new frappe.ui.FieldGroup({
					parent: $("<div></div>").appendTo(task_box),
					fields: [{ fieldname: "next_call_date", label: __("Завдання (наступний дзвінок)"), fieldtype: "Date", reqd: 1 }],
				});
				date_group.make();
				groups.push(date_group);
				const presets = $(`<div class="mt-2"></div>`).appendTo(task_box);
				presets.append(`<span class="text-muted small mr-2">${esc(__("Швидше завдання:"))}</span>`);
				DATE_PRESETS.forEach(([label, compute]) => {
					$(`<button class="btn btn-default btn-xs mr-1">${esc(label)}</button>`)
						.appendTo(presets)
						.on("click", () => date_group.set_value("next_call_date", compute()));
				});
			}

			// «Зберегти» — внизу блоку «Завдання» (або «Резюме», якщо завдання немає): зберігає обидва блоки разом.
			const actions = $(`<div class="text-right"></div>`).appendTo(own_row ? task_wrap : resume_wrap);
			$(`<button class="btn btn-primary btn-sm">${esc(__("Зберегти"))}</button>`)
				.appendTo(actions)
				.on("click", () => {
					const values = collect(groups);
					if (!values) return;
					submit_call(frm, values, "розмова", values.text);
				});
		});
	}

	// Рекламний канал — персональний: вводить менеджер у своєму рядку «Менеджери клієнта» (TZ-04 v1.5).
	// Поле на Customer приховано; значення зберігає set_my_ad_channel, інші рядки не змінюються.
	function render_ad_channel(frm) {
		const field = frm.get_field("call_ad_channel_html");
		if (!field || frm.is_new()) return;
		const own = (frm.doc.managers || []).find((r) => r.user === frappe.session.user);
		if (!own) {
			field.$wrapper.html(`<div class="text-muted small">${esc(__("Рекламний канал вводить менеджер, якому призначено клієнта."))}</div>`);
			return;
		}
		frappe.model.with_doctype("Customer Manager", () => {
			const df = frappe.get_meta("Customer Manager").fields.find((f) => f.fieldname === "ad_channel");
			const group = new frappe.ui.FieldGroup({
				parent: $("<div></div>").appendTo(field.$wrapper.empty()),
				fields: [
					{
						fieldname: "ad_channel",
						label: __("Рекламний канал"),
						fieldtype: "Select",
						options: df.options,
					},
				],
			});
			group.make();
			// Значення ставимо до підключення обробника: set_values інакше запускає збереження і цикл перезавантажень.
			group.set_values({ ad_channel: own.ad_channel || "" });
			group.fields_dict.ad_channel.$input.on("change", function () {
				const value = $(this).val() || null;
				if (value === (own.ad_channel || null)) return; // без змін — не зберігаємо (запобіжник від циклу)
				frappe.call({
					method: "sas_sales_access.manager_rows.set_my_ad_channel",
					args: { customer: frm.doc.name, value: value },
					callback() {
						frm.reload_doc();
						frappe.show_alert({ message: __("Збережено"), indicator: "green" }, 2);
					},
				});
			});
		});
	}

	// ---- історія дзвінків (TZ-04 T02, T04, T07; v1.2 — першим блоком «Огляд» і колонками таблиці) ----

	// Права на дії з записом (варіант А, рішення власника 2026-12-18): адмін — будь-який,
	// менеджер — лише свій. Кнопки показуємо тільки якщо дію дозволено.
	function can_edit_entry(row) {
		return is_admin() || row.author === frappe.session.user;
	}

	function history_item(row, customer, refresh) {
		// Показуємо дату розмови (entry_date), а не час створення запису (creation):
		// інакше імпортовані записи показували б дату імпорту (рішення власника 2026-12-17).
		const when = row.entry_date
			? row.entry_date.split("-").reverse().join(".")
			: __("без дати");
		// Результат у рядку історії не показуємо (рішення власника 2026-12-18): лише дата · автор · резюме.
		const text = row.text ? ` — ${esc(row.text)}` : "";
		let actions = "";
		if (can_edit_entry(row)) {
			// Менші кнопки; видалення — не насичене (light-danger, світло-червонувата рамка/текст).
			actions =
				`<span class="float-right">` +
				`<button class="btn btn-default sas-hist-btn sas-hist-edit" style="padding:0 5px;font-size:11px;line-height:1.2;" title="${esc(__("Редагувати"))}">✎</button> ` +
				`<button class="btn btn-light-danger sas-hist-btn sas-hist-del" style="padding:0 5px;font-size:11px;line-height:1.2;" title="${esc(__("Видалити"))}">🗑</button></span>`;
		}
		return `<div class="sas-history-item" data-entry="${esc(row.name)}" style="padding:6px 0;border-bottom:1px solid var(--border-color);">` +
			`${actions}<span class="text-muted small">${esc(when)}</span> · ${esc(row.author_name || row.author)}${text}</div>`;
	}

	// Редагування запису: дата розмови і резюме (update_call_log_entry). Поле «результат» не чіпаємо —
	// воно лишається як є (рішення власника 2026-12-18); у діалозі лише швидкі фрази для резюме.
	function open_edit_entry_dialog(customer, row, refresh) {
		const dialog = new frappe.ui.Dialog({
			title: __("Редагувати запис дзвінка"),
			fields: [
				{ fieldname: "entry_date", label: __("Дата розмови"), fieldtype: "Date" },
				{ fieldname: "text", label: __("Резюме"), fieldtype: "Small Text" },
			],
			primary_action_label: __("Зберегти"),
			primary_action(values) {
				frappe.call({
					method: "sas_sales_access.call_workflow.update_call_log_entry",
					args: { name: row.name, entry_date: values.entry_date || null, text: values.text || null },
					freeze: true,
					callback() {
						dialog.hide();
						refresh();
						frappe.show_alert({ message: __("Запис оновлено"), indicator: "green" });
					},
				});
			},
		});
		// Швидкі фрази (як у блоці «Резюме»): натискання вставляє текст у резюме.
		const phrases = $(`<div class="form-group"><label>${esc(__("Швидкі фрази"))}</label></div>`);
		resume_phrases().forEach((phrase) => {
			$(`<button class="btn btn-default btn-xs mr-1 mb-1">${esc(phrase)}</button>`)
				.appendTo(phrases)
				.on("click", () => dialog.set_value("text", phrase));
		});
		// Додаємо блок фраз окремим DOM-вузлом (не jQuery-об'єктом — інакше Frappe вставить [object Object]).
		dialog.body.append(phrases[0]);
		dialog.set_values({ entry_date: row.entry_date || null, text: row.text || null });
		dialog.show();
	}

	// Видалення з підтвердженням; сервер архівує запис у SAS Call Log Archive (архів в UI не показується).
	function delete_entry_with_confirm(customer, row, refresh) {
		frappe.confirm(
			__("Видалити запис історії дзвінків? Запис архівується."),
			() =>
				frappe.call({
					method: "sas_sales_access.call_workflow.delete_call_log_entry",
					args: { name: row.name },
					freeze: true,
					callback() {
						refresh();
						frappe.show_alert({ message: __("Запис видалено (архівовано)"), indicator: "orange" });
					},
				}),
		);
	}

	// Список історії: 5 записів, решта — по «Показати ще». opts.manager — лише рядок цього менеджера.
	// opts.compact — без рамки і заголовка (для клітинки таблиці).
	function render_history(container, customer, opts) {
		opts = opts || {};
		container.empty();
		const box = opts.compact
			? $("<div></div>").appendTo(container)
			: $(`<div class="sas-history" style="${BOX_STYLE}"></div>`).appendTo(container);
		if (!opts.compact) box.append(`<div class="mb-2"><b>${esc(__("Історія дзвінків"))}</b></div>`);
		const list = $("<div></div>").appendTo(box);
		const more = $("<div class=\"mt-2\"></div>").appendTo(box);

		function load(start) {
			frappe.call({
				method: "sas_sales_access.call_workflow.get_call_history",
				args: { customer: customer, start: start, page_length: 5, manager: opts.manager || null },
				callback(r) {
					const res = r.message || { rows: [], has_more: false };
					if (start === 0) list.empty();
					res.rows.forEach((row) => {
						row.customer = customer;
						sas_hist_rows[row.name] = row;
						list.append(history_item(row, customer, () => load(start)));
					});
					if (start === 0 && !res.rows.length) {
						list.append(`<div class="text-muted small">${esc(__("Записів ще немає."))}</div>`);
					}
					more.empty();
					if (res.has_more) {
						$(`<button class="btn btn-default btn-xs">${esc(__("Показати ще"))}</button>`)
							.appendTo(more)
							.on("click", () => load(start + res.rows.length));
					}
				},
			});
		}
		load(0);
	}

	// Делеговані кнопки ✎/🗑 у списку історії (і в «Огляд», і в колонках «По менеджерах»).
	$(document)
		.off("click.sas_hist", ".sas-history-item .sas-hist-edit, .sas-history-item .sas-hist-del")
		.on("click.sas_hist", ".sas-history-item .sas-hist-edit, .sas-history-item .sas-hist-del", function () {
			const item = $(this).closest(".sas-history-item");
			const name = item.attr("data-entry");
			const row = sas_hist_rows[name];
			// Рядок і клієнт беремо з кешу, заповненого при завантаженні списку.
			if (!row || !row.customer) return;
			// Перемалювати саме той список, у якому жив запис: блок «Огляд» (без фільтра по менеджеру)
			// або колонку менеджера у вкладці «По менеджерах».
			const box = item.closest(".sas-history");
			const container = box.length ? box.parent() : item.parent();
			const cell = $(container).closest("td.sas-col-history");
			const opts = cell.length
				? { manager: cell.attr("data-user"), compact: true }
				: { compact: false };
			const refresh = () => render_history(container, row.customer, opts);
			if ($(this).hasClass("sas-hist-edit")) open_edit_entry_dialog(row.customer, row, refresh);
			else delete_entry_with_confirm(row.customer, row, refresh);
		});

	// Блок історії першим у «Огляд» (TZ-04 v1.2): 5 останніх, решта по кнопці.
	function render_call_history_block(frm) {
		const field = frm.get_field("call_history_html");
		if (!field || frm.is_new()) return;
		render_history(field.$wrapper, frm.doc.name);
	}

	// ---- звіт «Продзвін» — інші дії без змін ----

	function open_release_dialog(frm, d) {
		const dialog = new frappe.ui.Dialog({
			title: __("Зняти з продзвону: {0}", [frm.doc.customer_name || frm.doc.name]),
			fields: [
				{
					fieldname: "variant", label: __("Причина"), fieldtype: "Select", reqd: 1,
					options: [
						{ label: __("Закрилися"), value: "closed" },
						{ label: __("Недоступний (не купляв)"), value: "unavailable" },
						{ label: __("Умовна відмова (УВ) — піде на погодження"), value: "uv" },
					],
					default: "closed",
				},
				{
					fieldname: "removal_reason", label: __("Причина зняття (для УВ)"), fieldtype: "Select",
					options: [""].concat(d.reasons), depends_on: "eval:doc.variant=='uv'", mandatory_depends_on: "eval:doc.variant=='uv'",
				},
			],
			primary_action_label: __("Зняти"),
			primary_action(values) {
				frappe.call({
					method: "sas_sales_access.call_workflow.release_from_calls",
					args: { customer: frm.doc.name, variant: values.variant, removal_reason: values.removal_reason || null },
					freeze: true,
					callback() {
						dialog.hide();
						frm.reload_doc();
						frappe.show_alert({ message: __("Знято з продзвону"), indicator: "orange" });
					},
				});
			},
		});
		dialog.show();
	}

	function open_review_dialog(frm, d) {
		frappe.call({
			method: "sas_sales_access.call_workflow.get_uv_rows",
			args: { customer: frm.doc.name },
			callback(r) {
				const rows = r.message || [];
				if (!rows.length) return frappe.msgprint(__("Немає рядків на погодженні УВ."));
				const dialog = new frappe.ui.Dialog({
					title: __("Погодження УВ: {0}", [frm.doc.customer_name || frm.doc.name]),
					fields: [
						{ fieldname: "manager", label: __("Менеджер"), fieldtype: "Select", reqd: 1, options: rows.map((x) => x.user), default: rows[0].user },
						{
							fieldname: "action", label: __("Дія"), fieldtype: "Select", reqd: 1, default: "confirm",
							options: [
								{ label: __("Підтвердити (статус 0, остаточно)"), value: "confirm" },
								{ label: __("Повернути в продзвін"), value: "return" },
							],
						},
						{ fieldname: "new_cj", label: __("Новий статус"), fieldtype: "Select", options: d.return_journey, default: "0.1", depends_on: "eval:doc.action=='return'" },
						{ fieldname: "next_call_date", label: __("Дата наступного дзвінка"), fieldtype: "Date", depends_on: "eval:doc.action=='return'", mandatory_depends_on: "eval:doc.action=='return'" },
						{ fieldname: "comment", label: __("Коментар (в історію)"), fieldtype: "Small Text" },
					],
					primary_action_label: __("Зберегти"),
					primary_action(values) {
						frappe.call({
							method: "sas_sales_access.call_workflow.review_uv",
							args: {
								customer: frm.doc.name,
								manager: values.manager,
								action: values.action,
								new_cj: values.new_cj || null,
								next_call_date: values.next_call_date || null,
								comment: values.comment || null,
							},
							freeze: true,
							callback() {
								dialog.hide();
								frm.reload_doc();
								frappe.show_alert({ message: __("УВ погоджено"), indicator: "green" });
							},
						});
					},
				});
				dialog.show();
			},
		});
	}

	// ---- вкладка «По менеджерах» (TZ-04 T06, T07; v1.2 — історія колонками): тільки адмін ----

	const MANAGER_COLUMNS = [
		["user", "Менеджер"],
		["ad_channel", "Рекламний канал"],
		["acquired_date", "Дата знайомства", "date"],
		["acquired_note", "Знайомство (текст)"],
		["client_type", "Тип клієнта"],
		["abc", "ABC"],
		["ltv", "LTV"],
		["retention", "Retention (покупок)"],
		["last_purchase_date", "Остання покупка", "date"],
		["cluster", "Кластер"],
		["customer_journey", "Customer Journey"],
		["funnel_stage", "Воронка"],
		["competitor", "Конкурент"],
		["last_contact_date", "Останній контакт", "date"],
		["next_call_date", "Завдання", "date"],
		["removal_reason", "Причина зняття"],
	];

	// Поле рядка Customer Manager: тип і варіанти беремо з метаданих, щоб не дублювати списки в JS.
	// cluster — за формулою, тільки читання (TZ-04 R-11).
	const READ_ONLY_FIELDS = ["cluster"];

	function with_row_meta(callback) {
		frappe.model.with_doctype("Customer Manager", () => callback(frappe.get_meta("Customer Manager")));
	}

	function cell_html(df, row, value) {
		if (READ_ONLY_FIELDS.includes(df.fieldname)) return esc(value == null ? "" : value);
		const attrs = `class="sas-mgr-edit form-control input-xs" data-row="${esc(row.name)}" data-field="${esc(df.fieldname)}"`;
		const current = value == null ? "" : value;
		if (df.fieldtype === "Select") {
			const options = (df.options || "").split("\n").map((o) => `<option value="${esc(o)}"${o === String(current) ? " selected" : ""}>${esc(o)}</option>`);
			return `<select ${attrs}>${options.join("")}</select>`;
		}
		if (df.fieldtype === "Small Text") return `<textarea rows="2" ${attrs}>${esc(current)}</textarea>`;
		if (df.fieldtype === "Date") return `<input type="date" ${attrs} value="${esc(current)}">`;
		if (["Int", "Float", "Currency"].includes(df.fieldtype)) return `<input type="number" step="any" ${attrs} value="${esc(current)}">`;
		return `<input type="text" ${attrs} value="${esc(current)}">`;
	}

	let mgr_frm = null; // форма, для якої показано вкладку (делегований обробник зберігає в неї)

	// Вкладка «По менеджерах» (TZ-04 R-9, R-11): адмін бачить і міняє персональні поля кожного менеджера.
	// Внизу таблиці — історія дзвінків по кожному менеджеру у його колонці (5 записів, «Показати ще»).
	function render_managers_tab(frm) {
		if (!is_admin()) return;
		const field = frm.get_field("managers_by_manager");
		if (!field) return;
		mgr_frm = frm;
		with_row_meta((meta) => {
			load_dicts((d) => {
				frappe.call({
					method: "sas_sales_access.manager_rows.get_manager_rows",
					args: { customer: frm.doc.name },
					callback(r) {
						const rows = r.message || [];
						const note = `<p class="text-muted small">${esc(__("Адміністратор змінює будь-яке поле будь-якого менеджера: зміна зберігається одразу. Кластер рахується за формулою."))}</p>`;
						let html = note;
						if (!rows.length) {
							html += `<p>${esc(__("Клієнт ще не призначений менеджерам."))}</p>`;
						} else {
							const head = `<tr><th>${esc(__("Поле"))}</th>` + rows.map((row) => `<th>${esc(row.user)}</th>`).join("") + "</tr>";
							const body = MANAGER_COLUMNS.filter((c) => c[0] !== "user")
								.map((c) => {
									const df = meta.fields.find((f) => f.fieldname === c[0]) || { fieldname: c[0], fieldtype: "Data" };
									const cells = rows.map((row) => `<td>${cell_html(df, row, row[c[0]])}</td>`).join("");
									return `<tr><td><b>${esc(__(c[1]))}</b></td>${cells}</tr>`;
								})
								.join("");
							const history_cells = rows.map((row) => `<td class="sas-col-history" data-user="${esc(row.user)}" style="vertical-align:top;min-width:240px;"></td>`).join("");
							const history_row = `<tr><td><b>${esc(__("Історія дзвінків"))}</b></td>${history_cells}</tr>`;
							html += `<div class="table-responsive"><table class="table table-bordered table-sm"><thead>${head}</thead><tbody>${body}${history_row}</tbody></table></div>`;
						}
						html += `<div id="sas-admin-note" class="mt-3"></div>`;
						field.$wrapper.html(html);
						field.$wrapper.find(".sas-col-history").each(function () {
							render_history($(this), frm.doc.name, { manager: $(this).attr("data-user"), compact: true });
						});
						render_admin_note(frm, rows, d);
					},
				});
			});
		});
	}

	// Адмін додає запис в історію від імені адміна на рядок обраного менеджера (TZ-04 R-11).
	function render_admin_note(frm, rows, d) {
		const box = frm.get_field("managers_by_manager").$wrapper.find("#sas-admin-note");
		if (!rows.length) return;
		box.append(`<div class="mb-1"><b>${esc(__("Додати запис в історію"))}</b> <span class="text-muted small">${esc(__("(від імені адміністратора, менеджер його не бачить)"))}</span></div>`);
		const managerOptions = rows.map((r) => `<option value="${esc(r.user)}">${esc(r.user)}</option>`).join("");
		const resultOptions = (d.results || []).map((x) => `<option value="${esc(x)}">${esc(x)}</option>`).join("");
		const form = $(`<div class="form-inline">
			<select class="form-control input-sm mr-1" data-note="manager">${managerOptions}</select>
			<select class="form-control input-sm mr-1" data-note="result">${resultOptions}</select>
			<input type="text" class="form-control input-sm mr-1" data-note="text" placeholder="${esc(__("Резюме"))}" style="min-width:300px">
			<button class="btn btn-default btn-sm" data-note="save">${esc(__("Додати"))}</button>
		</div>`).appendTo(box);
		form.find("[data-note=save]").on("click", () => {
			frappe.call({
				method: "sas_sales_access.call_workflow.admin_add_note",
				args: {
					customer: frm.doc.name,
					manager: form.find("[data-note=manager]").val(),
					result: form.find("[data-note=result]").val(),
					text: form.find("[data-note=text]").val() || null,
				},
				freeze: true,
				callback() {
					frm.reload_doc();
					frappe.show_alert({ message: __("Запис додано в історію"), indicator: "green" });
				},
			});
		});
	}

	// Правка поля рядка: зберігає сервер (update_manager_row), у разі помилки — перечитати форму.
	$(document)
		.off("change.sas_mgr")
		.on("change.sas_mgr", ".sas-mgr-edit", function () {
			if (!mgr_frm) return;
			const input = $(this);
			frappe.call({
				method: "sas_sales_access.manager_rows.update_manager_row",
				args: { row: input.data("row"), field: input.data("field"), value: input.val() || null },
				freeze: false,
				callback() {
					mgr_frm.reload_doc();
					frappe.show_alert({ message: __("Збережено"), indicator: "green" }, 2);
				},
				error() {
					mgr_frm.reload_doc();
				},
			});
		});

	frappe.ui.form.on("Customer", {
		refresh(frm) {
			if (frm.is_new()) return;
			const group = __("Обдзвін");
			// «Записати дзвінок» — блоки в «Огляді» (TZ-04 R-1, T05).
			frm.add_custom_button(__("Зняти з продзвону"), () => load_dicts((d) => open_release_dialog(frm, d)), group);
			if (is_admin()) {
				frm.add_custom_button(__("Погодження УВ"), () => load_dicts((d) => open_review_dialog(frm, d)), group);
			}
			render_call_history_block(frm);
			render_call_forms(frm);
			render_ad_channel(frm);
			render_managers_tab(frm);
		},
	});
})();
