// Картка клієнта: дії обдзвону (TZ-01 §6.4, §4.4, §6.5). Логіка — у call_workflow.py, тут тільки форми.
frappe.provide("sas.calls");

(function () {
	let dicts = null;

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

	function open_call_dialog(frm, d) {
		const dialog = new frappe.ui.Dialog({
			title: __("Записати дзвінок: {0}", [frm.doc.customer_name || frm.doc.name]),
			fields: [
				{ fieldname: "result", label: __("Результат"), fieldtype: "Select", options: d.results, default: "розмова", reqd: 1 },
				{ fieldname: "text", label: __("Резюме"), fieldtype: "Small Text", description: __("Для розмови і «інше» обов'язково.") },
				{ fieldtype: "Section Break", label: __("Наступний дзвінок (завдання)") },
				{
					fieldname: "preset", label: __("Через"), fieldtype: "Select", default: "",
					options: ["", "1 тиждень", "1 місяць", "3 місяці", "6 місяців"],
					onchange() {
						const v = dialog.get_value("preset");
						const map = { "1 тиждень": [0, 7], "1 місяць": [1, 0], "3 місяці": [3, 0], "6 місяців": [6, 0] };
						if (map[v]) dialog.set_value("next_call_date", preset_date(map[v][0], map[v][1]));
					},
				},
				{ fieldname: "next_call_date", label: __("Дата наступного дзвінка"), fieldtype: "Date", reqd: 1 },
				{ fieldtype: "Column Break" },
				{ fieldname: "customer_journey", label: __("Customer Journey"), fieldtype: "Select", options: [""].concat(d.journey) },
				{ fieldname: "funnel_stage", label: __("Воронка"), fieldtype: "Select", options: [""].concat(d.funnel) },
				{ fieldname: "competitor", label: __("Конкурент"), fieldtype: "Select", options: [""].concat(d.competitors) },
			],
			primary_action_label: __("Зберегти"),
			primary_action(values) {
				submit_call(frm, dialog, values);
			},
		});
		// Швидкі кнопки (TZ-01 §6.4): запис без тексту, дата наступного дзвінка — з поля вище.
		(d.quick_results || []).forEach((result) => {
			dialog.add_custom_action(__(result), () => {
				const values = dialog.get_values();
				if (!values) return; // get_values уже показав, яке поле порожнє
				submit_call(frm, dialog, Object.assign({}, values, { result: result, text: null }));
			});
		});
		dialog.show();
	}

	function submit_call(frm, dialog, values) {
		frappe.call({
			method: "sas_sales_access.call_workflow.record_call",
			args: {
				customer: frm.doc.name,
				result: values.result,
				text: values.text || null,
				next_call_date: values.next_call_date,
				customer_journey: values.customer_journey || null,
				funnel_stage: values.funnel_stage || null,
				competitor: values.competitor || null,
			},
			freeze: true,
			callback() {
				dialog.hide();
				frm.reload_doc();
				frappe.show_alert({ message: __("Дзвінок записано"), indicator: "green" });
			},
		});
	}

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
		const uv_managers = (frm.doc.managers || []).map((r) => r.user);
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

	// Вкладка «По менеджерах» (TZ-01 §6.3). Тільки читання; сервер віддає не-адміну лише його рядок.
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

	function render_managers_tab(frm) {
		const field = frm.get_field("managers_by_manager");
		if (!field) return;
		frappe.call({
			method: "sas_sales_access.manager_rows.get_manager_rows",
			args: { customer: frm.doc.name },
			callback(r) {
				const rows = r.message || [];
				const is_admin = frappe.user.has_role("System Manager");
				const note = is_admin
					? __("Адміністратор бачить рядки всіх менеджерів. Тільки читання: змінюють через дзвінок, зняття і погодження УВ.")
					: __("Показано тільки ваш рядок.");
				let html = `<p class="text-muted small">${frappe.utils.escape_html(note)}</p>`;
				if (!rows.length) {
					html += `<p>${frappe.utils.escape_html(__("Клієнт ще не призначений менеджерам."))}</p>`;
				} else {
					const head = MANAGER_COLUMNS.map((c) => `<th>${frappe.utils.escape_html(__(c[1]))}</th>`).join("");
					const body = rows
						.map((row) => {
							const cells = MANAGER_COLUMNS.map((c) => `<td>${frappe.utils.escape_html(cell_text(row, c))}</td>`).join("");
							return `<tr>${cells}</tr>`;
						})
						.join("");
					html += `<div class="table-responsive"><table class="table table-bordered table-sm"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
				}
				field.$wrapper.html(html);
			},
		});
	}

	frappe.ui.form.on("Customer", {
		refresh(frm) {
			if (frm.is_new()) return;
			const group = __("Обдзвін");
			frm.add_custom_button(__("Записати дзвінок"), () => load_dicts((d) => open_call_dialog(frm, d)), group);
			frm.add_custom_button(__("Зняти з продзвону"), () => load_dicts((d) => open_release_dialog(frm, d)), group);
			render_managers_tab(frm);
			if (frappe.user.has_role("System Manager")) {
				frm.add_custom_button(__("Погодження УВ"), () => load_dicts((d) => open_review_dialog(frm, d)), group);
			}
		},
	});
})();
