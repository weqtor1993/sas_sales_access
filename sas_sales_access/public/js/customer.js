// Картка клієнта: дії обдзвону (TZ-01 §6.4, §4.4, §6.5; TZ-04). Логіка — у call_workflow.py, тут тільки форми.
frappe.provide("sas.calls");

(function () {
	let dicts = null;

	// Підписи швидких кнопок (TZ-04 R-5). Значення в базі — ті самі, що в dictionaries.md.
	const QUICK_LABELS = {
		"НБ": __("Не взяв трубку"),
		"поза зоною": __("Поза зоною"),
		"збив": __("Збив дзвінок"),
	};
	// Швидкі дати завдання (TZ-04 §3): [підпис, місяців, днів].
	const DATE_PRESETS = [
		[__("+7 днів"), 0, 7],
		[__("+1 міс"), 1, 0],
		[__("+3 міс"), 3, 0],
		[__("+6 міс"), 6, 0],
	];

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

	function is_admin() {
		return frappe.user.has_role("System Manager");
	}

	// Чи призначений поточний користувач клієнту (є рядок Customer Manager). Адмін без рядка — лише історія.
	function has_own_row(frm) {
		return (frm.doc.managers || []).some((r) => r.user === frappe.session.user);
	}

	function esc(value) {
		return frappe.utils.escape_html(value == null ? "" : String(value));
	}

	// ---- запис дзвінка: блок у «Огляд» (TZ-04 T03, R-1, R-3, R-4, R-8) ----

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

	function render_call_block(frm) {
		const field = frm.get_field("call_block_html");
		if (!field || frm.is_new()) return;
		load_dicts((d) => {
			const own_row = has_own_row(frm);
			const wrap = $(`<div class="sas-call-block" style="border:1px solid var(--border-color);border-radius:var(--border-radius);padding:12px;margin-bottom:12px;"></div>`);
			field.$wrapper.empty().append(wrap);
			wrap.append(`<div class="mb-2"><b>${esc(__("Записати дзвінок"))}</b></div>`);

			const fields = [
				{ fieldname: "text", label: __("Резюме"), fieldtype: "Small Text", description: __("Для розмови і «інше» обов'язково.") },
			];
			if (own_row) {
				fields.push(
					{ fieldname: "next_call_date", label: __("Завдання (наступний дзвінок)"), fieldtype: "Date", reqd: 1 },
					{ fieldtype: "Column Break" },
					{ fieldname: "customer_journey", label: __("Customer Journey"), fieldtype: "Select", options: [""].concat(d.journey) },
					{ fieldname: "funnel_stage", label: __("Воронка"), fieldtype: "Select", options: [""].concat(d.funnel) },
					{ fieldname: "competitor", label: __("Конкурент"), fieldtype: "Select", options: [""].concat(d.competitors) },
				);
			} else {
				wrap.append(`<div class="text-muted small mb-2">${esc(__("Клієнт не призначений вам: запис історії без зміни статусу і черги."))}</div>`);
			}

			const body = $("<div></div>").appendTo(wrap);
			const group = new frappe.ui.FieldGroup({ parent: body, fields: fields });
			group.make();

			if (own_row) {
				const presets = $(`<div class="mb-2"></div>`).appendTo(wrap);
				presets.append(`<span class="text-muted small mr-2">${esc(__("Швидко (завдання):"))}</span>`);
				DATE_PRESETS.forEach(([label, months, days]) => {
					$(`<button class="btn btn-default btn-xs mr-1">${esc(label)}</button>`)
						.appendTo(presets)
						.on("click", () => group.set_value("next_call_date", preset_date(months, days)));
				});
			}

			// Швидкі результати: запис без тексту (TZ-01 §6.4). Дата — з поля вище, якщо є.
			const quick = $(`<div class="mb-2"></div>`).appendTo(wrap);
			(d.quick_results || []).forEach((result) => {
				$(`<button class="btn btn-default btn-sm mr-1">${esc(QUICK_LABELS[result] || result)}</button>`)
					.appendTo(quick)
					.on("click", () => {
						const values = group.get_values();
						if (!values) return; // get_values уже показав, яке поле порожнє
						submit_call(frm, values, result, null);
					});
			});

			const actions = $(`<div class="text-right"></div>`).appendTo(wrap);
			$(`<button class="btn btn-primary btn-sm">${esc(__("Зберегти"))}</button>`)
				.appendTo(actions)
				.on("click", () => {
					const values = group.get_values();
					if (!values) return;
					submit_call(frm, values, "розмова", values.text);
				});
		});
	}

	// ---- історія дзвінків (TZ-04 T02, T04, T07, R-6, R-7) ----

	function history_item(row) {
		const when = row.creation ? frappe.datetime.str_to_user(row.creation) : "";
		const text = row.text ? ` — ${esc(row.text)}` : "";
		return `<div class="sas-history-item" style="padding:6px 0;border-bottom:1px solid var(--border-color);">` +
			`<span class="text-muted small">${esc(when)}</span> · ${esc(row.author_name || row.author)} · <b>${esc(row.result)}</b>${text}</div>`;
	}

	// Блок історії з «Показати ще» (5 записів на сторінку). Сервер сам фільтрує за правами.
	function render_history(container, customer) {
		container.empty();
		const box = $(`<div class="sas-history" style="border:1px solid var(--border-color);border-radius:var(--border-radius);padding:12px;background:var(--subtle-fg, #f8f9fa);"></div>`).appendTo(container);
		box.append(`<div class="mb-2"><b>${esc(__("Історія дзвінків"))}</b></div>`);
		const list = $("<div></div>").appendTo(box);
		const more = $("<div class=\"mt-2\"></div>").appendTo(box);

		function load(start) {
			frappe.call({
				method: "sas_sales_access.call_workflow.get_call_history",
				args: { customer: customer, start: start, page_length: 5 },
				callback(r) {
					const res = r.message || { rows: [], has_more: false };
					if (start === 0) list.empty();
					res.rows.forEach((row) => list.append(history_item(row)));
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

	// Історія під формою, на місці стрічки коментарів (TZ-04 T04). Стрічку Frappe не чіпаємо.
	function render_footer_history(frm) {
		if (!frm.footer || !frm.footer.wrapper) return;
		frm.footer.wrapper.find(".sas-history-wrap").remove();
		const holder = $('<div class="sas-history-wrap mb-3"></div>');
		const anchor = frm.footer.wrapper.find(".comment-box");
		if (anchor.length) holder.insertBefore(anchor);
		else frm.footer.wrapper.prepend(holder);
		render_history(holder, frm.doc.name);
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

	// ---- вкладка «По менеджерах» (TZ-04 T06, T07): тільки адмін ----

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

	function cell_text(row, col) {
		const value = row[col[0]];
		if (value === null || value === undefined || value === "") return "";
		return col[2] === "date" ? frappe.datetime.str_to_user(value) : String(value);
	}

	// Транспонована таблиця: зліва назви полів, далі по стовпцю на менеджера (TZ-04 R-9).
	function render_managers_tab(frm) {
		if (!is_admin()) return;
		const field = frm.get_field("managers_by_manager");
		if (!field) return;
		frappe.call({
			method: "sas_sales_access.manager_rows.get_manager_rows",
			args: { customer: frm.doc.name },
			callback(r) {
				const rows = r.message || [];
				let html = `<p class="text-muted small">${esc(__("Тільки читання: значення змінюють через дзвінок, зняття і погодження УВ."))}</p>`;
				if (!rows.length) {
					html += `<p>${esc(__("Клієнт ще не призначений менеджерам."))}</p>`;
				} else {
					const head = `<tr><th>${esc(__("Поле"))}</th>` + rows.map((row) => `<th>${esc(row.user)}</th>`).join("") + "</tr>";
					const body = MANAGER_COLUMNS.filter((c) => c[0] !== "user")
						.map((c) => `<tr><td><b>${esc(__(c[1]))}</b></td>` + rows.map((row) => `<td>${esc(cell_text(row, c))}</td>`).join("") + "</tr>")
						.join("");
					html += `<div class="table-responsive"><table class="table table-bordered table-sm"><thead>${head}</thead><tbody>${body}</tbody></table></div>`;
				}
				field.$wrapper.html(html);
				// Історія останнім блоком (TZ-04 T07): 5 записів, «Показати ще».
				const holder = $("<div class=\"mt-3\"></div>").appendTo(field.$wrapper);
				render_history(holder, frm.doc.name);
			},
		});
	}

	frappe.ui.form.on("Customer", {
		refresh(frm) {
			if (frm.is_new()) return;
			const group = __("Обдзвін");
			// «Записати дзвінок» — тепер блок у «Огляді» (TZ-04 R-1, T05).
			frm.add_custom_button(__("Зняти з продзвону"), () => load_dicts((d) => open_release_dialog(frm, d)), group);
			if (is_admin()) {
				frm.add_custom_button(__("Погодження УВ"), () => load_dicts((d) => open_review_dialog(frm, d)), group);
			}
			render_call_block(frm);
			render_managers_tab(frm);
			render_footer_history(frm);
		},
	});
})();
