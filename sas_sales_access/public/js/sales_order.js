// TZ-07 T4.2 (R-44): вигляд замовлення за типом розрахунку напрямку, кнопка «Виписати рахунок»,
// підстановка одержувача з картки клієнта.
const SAS_SAW_BUTTON = "Додати стрічкове полотно";
const SAS_SAW_GROUP = "Стрічкові пили";
const SAS_WINDOW_COLUMNS = ["sas_price_in_usd"];
const SAS_WINDOW_FIELDS = ["sas_window_sec", "sas_batch_no", "sas_batch_profit", "sas_eur_usd", "sas_eur_usd_actual", "sas_transfer_pct_actual"];

// Тип розрахунку напрямку беремо один раз на напрямок (кеш) — кнопка полотна з'являється одразу після вибору напрямку.
const SAS_KIND_CACHE = {};
function sas_kind(cc) {
	if (!cc) return Promise.resolve("стандартний");
	if (!SAS_KIND_CACHE[cc]) {
		SAS_KIND_CACHE[cc] = frappe.db.get_value("Cost Center", cc, "sas_calc_type").then((r) => (r.message || {}).sas_calc_type || "стандартний");
	}
	return SAS_KIND_CACHE[cc];
}

// R-51: замовлення = один напрямок + один постачальник. Поки їх не вибрано, товари недоступні.
function sas_order_locked(frm) {
	return frm.doc.docstatus !== 0 || frm.doc.sas_payment_status === "оплачено";
}

function sas_apply_pick(frm) {
	const ready = !!(frm.doc.sas_direction && frm.doc.sas_supplier);
	// збережені замовлення (у т.ч. старі без постачальника) не ховаємо; вимога діє для нового замовлення
	const open = sas_order_locked(frm) || ready || !frm.is_new();
	const need = !sas_order_locked(frm) && (frm.is_new() || !!frm.doc.sas_supplier);
	frm.toggle_reqd("sas_direction", need);
	frm.toggle_reqd("sas_supplier", need);
	["items", "sec_warehouse"].forEach((f) => frm.toggle_display(f, open));
	frm.set_intro(open ? "" : __("Спершу виберіть напрямок і постачальника — після цього можна додавати товари."), "orange");
}

function sas_apply_calc_type(frm) {
	const cc = frm.doc.sas_direction || frm.doc.cost_center;
	const apply = (kind) => {
		const win = kind === "віконка";
		frm.__sas_kind = kind;
		sas_saw_button(frm);
		frm.fields_dict.items.grid.set_column_disp(SAS_WINDOW_COLUMNS, win);
		SAS_WINDOW_FIELDS.forEach((f) => frm.toggle_display(f, win));
	};
	sas_kind(cc).then(apply);
}

// R-49/R-50: кнопка-помічник «Додати стрічкове полотно». Діалог показує полотна, що вже є в замовленні (працює в обидва боки):
// рядок полотна (кількість = штук × довжина, в метрах) і рядок його спайки (товар зі зв'язку на ціні полотна у постачальника,
// кількість = штук, можна змінити). Пара рядків має спільний ключ sas_pair_key; рядки, додані вручну, діалог не чіпає.
// Ціни з прайсу підставляє сервер при збереженні.
async function sas_saw_rows(frm) {
	const codes = [...new Set((frm.doc.items || []).map((r) => r.item_code).filter(Boolean))];
	if (!codes.length) return [];
	const saws = (await frappe.db.get_list("Item", { filters: { name: ["in", codes], item_group: SAS_SAW_GROUP }, fields: ["name"], limit: 0 })).map((r) => r.name);
	const items = frm.doc.items || [];
	return items.filter((r) => saws.includes(r.item_code)).map((row) => {
		const weld = row.sas_pair_key ? items.find((w) => w.sas_pair_key === row.sas_pair_key && w.name !== row.name) : null;
		const pieces = weld && flt(weld.qty) > 0 ? flt(weld.qty) : 1;
		return {
			row_name: row.name, key: row.sas_pair_key || "", weld_row: weld ? weld.name : "",
			supplier: row.supplier, item_code: row.item_code, pieces, length: flt(row.qty) / pieces,
			weld_item: weld ? weld.item_code : "", weld_qty: weld ? flt(weld.qty) : 0,
		};
	});
}

async function sas_fill_row(row, vals) {
	const set = (field, value) => frappe.model.set_value(row.doctype, row.name, field, value);
	if (vals.item_code !== undefined && row.item_code !== vals.item_code) await set("item_code", vals.item_code);
	if (vals.supplier !== undefined && row.supplier !== vals.supplier) await set("supplier", vals.supplier);
	if (vals.qty !== undefined && flt(row.qty) !== flt(vals.qty)) await set("qty", vals.qty);
	if (vals.key !== undefined && row.sas_pair_key !== vals.key) await set("sas_pair_key", vals.key);
}

function sas_remove_row(frm, name) {
	const grid_row = frm.fields_dict.items.grid.grid_rows_by_docname[name];
	if (grid_row) grid_row.remove();
	else frappe.model.clear_doc("Sales Order Item", name);
}

async function sas_apply_saw_rows(frm, existing, rows, keep) {
	// прибрані в діалозі полотна разом зі спайкою
	for (const old of existing) {
		if (keep.has(old.row_name)) continue;
		if (old.weld_row) sas_remove_row(frm, old.weld_row);
		sas_remove_row(frm, old.row_name);
	}
	(frm.doc.items || []).filter((r) => !r.item_code).forEach((r) => frappe.model.clear_doc(r.doctype, r.name));
	for (const r of rows) {
		const key = r.key || frappe.utils.get_random(10);
		const saw_qty = flt(r.pieces) * flt(r.length);
		const saw = r.row_name ? locals["Sales Order Item"][r.row_name] : frm.add_child("items");
		await sas_fill_row(saw, { item_code: r.item_code, supplier: r.supplier, qty: saw_qty, key });
		if (r.weld_item && flt(r.weld_qty) > 0) {
			const weld = r.weld_row ? locals["Sales Order Item"][r.weld_row] : frm.add_child("items");
			await sas_fill_row(weld, { item_code: r.weld_item, supplier: r.supplier, qty: flt(r.weld_qty), key });
		} else if (r.weld_row) {
			sas_remove_row(frm, r.weld_row);
		}
	}
	frm.refresh_field("items");
}

async function sas_saw_dialog(frm) {
	const existing = await sas_saw_rows(frm);
	const dialog = new frappe.ui.Dialog({
		title: __(SAS_SAW_BUTTON),
		size: "extra-large",
		fields: [
			{
				fieldname: "saws", fieldtype: "Table", label: __("Полотно"), cannot_add_rows: false, in_place_edit: true,
				data: existing,
				fields: [
					// постачальник береться із замовлення (R-51), у діалозі його не вибирають
					{ fieldname: "supplier", fieldtype: "Link", options: "Supplier", hidden: 1, default: frm.doc.sas_supplier },
					{
						fieldname: "item_code", fieldtype: "Link", options: "Item", label: __("Полотно"), in_list_view: 1, reqd: 1, columns: 3,
						// лише полотна постачальника замовлення
						get_query: () => ({ query: "sas_sales_access.order_logic.saw_item_query", filters: { supplier: frm.doc.sas_supplier || "" } }),
						onchange() {
							const doc = this.doc, grid_row = this.grid_row;
							if (!doc || !doc.item_code) return;
							// спайка зі зв'язку на ціні полотна у цього постачальника
							frappe.call({
								method: "sas_sales_access.order_logic.get_saw_weld",
								args: { item_code: doc.item_code, supplier: frm.doc.sas_supplier },
							}).then((r) => {
								doc.weld_item = r.message || "";
								doc.weld_qty = doc.weld_item ? flt(doc.pieces) : 0;
								grid_row.refresh_field("weld_item");
								grid_row.refresh_field("weld_qty");
							});
						},
					},
					{
						fieldname: "pieces", fieldtype: "Int", label: __("Штук"), in_list_view: 1, reqd: 1, columns: 1, default: 1,
						onchange() {
							if (this.doc && this.doc.weld_item) {
								this.doc.weld_qty = flt(this.doc.pieces);
								this.grid_row.refresh_field("weld_qty");
							}
						},
					},
					{ fieldname: "length", fieldtype: "Float", label: __("Довжина, м"), in_list_view: 1, reqd: 1, columns: 1 },
					{
						fieldname: "weld_item", fieldtype: "Link", options: "Item", label: __("Спайка"), in_list_view: 1, columns: 2,
						get_query: () => ({ query: "sas_sales_access.order_logic.saw_weld_query", filters: { supplier: frm.doc.sas_supplier || "" } }),
					},
					{ fieldname: "weld_qty", fieldtype: "Float", label: __("К-сть спайок"), in_list_view: 1, columns: 1 },
					{ fieldname: "row_name", fieldtype: "Data", hidden: 1 },
					{ fieldname: "key", fieldtype: "Data", hidden: 1 },
					{ fieldname: "weld_row", fieldtype: "Data", hidden: 1 },
				],
			},
			{ fieldname: "hint", fieldtype: "HTML", options: `<p class="text-muted">${__("Кількість полотна = штук × довжина (метри). Спайка підставляється зі зв'язку на ціні полотна, її можна змінити чи прибрати; її кількість за замовчуванням дорівнює кількості штук. Рядки, додані в замовлення вручну, діалог не змінює.")}</p>` },
		],
		primary_action_label: __("Застосувати до замовлення"),
		async primary_action(values) {
			const rows = (values.saws || []).filter((r) => r.item_code && flt(r.pieces) > 0 && flt(r.length) > 0).map((r) => ({ ...r, supplier: frm.doc.sas_supplier }));
			if (!rows.length && !existing.length) {
				frappe.msgprint(__("Додайте хоча б один рядок: полотно, штук і довжина."));
				return;
			}
			dialog.hide();
			// рядок, який у діалозі лишили неповним, не чіпаємо (видаляється лише прибраний з таблиці)
			await sas_apply_saw_rows(frm, existing, rows, new Set((values.saws || []).map((r) => r.row_name).filter(Boolean)));
		},
	});
	dialog.show();
}

// Кнопка у блоці кнопок таблиці «Товари» — одразу після «Додати рядок» / «Додати кілька». Бачать усі, але лише в напрямку з типом «пили».
function sas_saw_button(frm) {
	const grid = frm.fields_dict.items.grid;
	grid.clear_custom_buttons();
	if (sas_order_locked(frm) || frm.__sas_kind !== "пили") return;
	grid.add_custom_button(SAS_SAW_BUTTON, () => sas_saw_dialog(frm)).appendTo(grid.grid_buttons);
}

// R-55: витрати, дохід і маржа по рядках та підсумок замовлення перераховуються одразу при зміні кількості, цін, способу оплати
// (сервер рахує за тими самими правилами, що й при збереженні; у форму записуються лише розраховані поля).
let SAS_PREVIEW_TIMER = null;
function sas_schedule_preview(frm) {
	if (sas_order_locked(frm) || frm.doc.sas_cost_fixed) return;
	clearTimeout(SAS_PREVIEW_TIMER);
	SAS_PREVIEW_TIMER = setTimeout(() => sas_preview_costs(frm), 700);
}

async function sas_preview_costs(frm) {
	if (!frm.doc.sas_direction || !(frm.doc.items || []).some((r) => r.item_code)) return;
	const r = await frappe.call({ method: "sas_sales_access.order_logic.preview_costs", args: { doc: JSON.stringify(frm.doc) }, freeze: false });
	const out = r.message || {};
	(out.rows || []).forEach((row) => {
		const local = locals["Sales Order Item"][row.name];
		if (!local) return;
		["sas_row_cost", "sas_row_profit", "sas_row_margin"].forEach((f) => {
			if (flt(local[f]) !== flt(row[f])) frappe.model.set_value("Sales Order Item", row.name, f, row[f]);
		});
	});
	["sas_cost_total", "sas_profit", "sas_margin"].forEach((f) => {
		if (out[f] !== undefined && out[f] !== null && flt(frm.doc[f]) !== flt(out[f])) frm.set_value(f, out[f]);
	});
}

function sas_toggle_address(frm) {
	const pickup = frm.doc.sas_carrier === "Самовивіз";
	["shipping_address_name", "contact_person"].forEach((f) => {
		frm.toggle_reqd(f, !!frm.doc.sas_carrier && !pickup);
	});
}

// R-64: «Дата доставки» не використовується. ERPNext (sales_order.js, toggle_delivery_date) робить її обов'язковою в кожному рядку
// для типу «Sales», а зміна дати замовлення ще й очищає її в рядках — тож знімаємо вимогу і підставляємо дату замовлення.
function sas_relax_delivery_date(frm) {
	const relax = () => {
		const grid = frm.fields_dict.items && frm.fields_dict.items.grid;
		if (grid) grid.toggle_reqd("delivery_date", false);
	};
	relax();
	setTimeout(relax, 0); // після обробників самого ERPNext
	const date = frm.doc.transaction_date || frappe.datetime.get_today();
	if (frm.doc.docstatus === 0) {
		if (!frm.doc.delivery_date) frm.doc.delivery_date = date;
		(frm.doc.items || []).forEach((row) => { if (!row.delivery_date) row.delivery_date = frm.doc.delivery_date; });
	}
}

frappe.ui.form.on("Sales Order", {
	onload(frm) { sas_relax_delivery_date(frm); },
	order_type(frm) { sas_relax_delivery_date(frm); },
	skip_delivery_note(frm) { sas_relax_delivery_date(frm); },
	transaction_date(frm) { setTimeout(() => sas_relax_delivery_date(frm), 100); },
	validate(frm) { sas_relax_delivery_date(frm); },
	before_save(frm) { sas_relax_delivery_date(frm); },
	refresh(frm) {
		sas_relax_delivery_date(frm);
		frm.set_query("sas_supplier", () => ({
			query: "sas_sales_access.order_logic.order_supplier_query", filters: { direction: frm.doc.sas_direction || "" },
		}));
		// лише позиції вибраного постачальника (R-53)
		frm.set_query("item_code", "items", () => ({
			query: "sas_sales_access.order_logic.supplier_item_query", filters: { supplier: frm.doc.sas_supplier || "" },
		}));
		// R-58: менеджер нового замовлення — поточний користувач (змінювати може лише директор), рекламний канал за замовчуванням — «База»
		if (frm.is_new() && !frm.doc.sas_manager) frm.set_value("sas_manager", frappe.session.user);
		frm.set_query("sas_fop", () => ({ filters: { sas_is_fop: 1, disabled: 0 } }));
		sas_apply_pick(frm);
		sas_apply_calc_type(frm);
		sas_toggle_address(frm);
		if (frm.doc.customer && !sas_order_locked(frm)) {
			// нова адреса чи контактна особа саме цього клієнта (потім її можна вибрати у вкладці «Адреса та контакт»)
			const link = (doctype, label) => frm.add_custom_button(__(label), () => {
				frappe.new_doc(doctype, { [doctype === "Address" ? "address_title" : "first_name"]: frm.doc.customer_name || frm.doc.customer }, (doc) => {
					const row = frappe.model.add_child(doc, "Dynamic Link", "links");
					row.link_doctype = "Customer";
					row.link_name = frm.doc.customer;
				});
			}, __("Створити"));
			link("Address", "Нова адреса клієнта");
			link("Contact", "Нова контактна особа клієнта");
		}
		if (!frm.is_new() && frm.doc.sas_fop && !frm.doc.sas_invoice_no) {
			frm.add_custom_button(__("Виписати рахунок"), () => {
				frappe.call({
					method: "sas_sales_access.order_logic.issue_invoice",
					args: { order: frm.doc.name },
					freeze: true,
				}).then((r) => {
					frappe.show_alert({ message: __("Рахунок № {0}", [r.message]), indicator: "green" });
					frm.reload_doc();
				});
			});
		}
	},
	sas_direction(frm) {
		if (frm.doc.sas_direction) frm.set_value("cost_center", frm.doc.sas_direction);
		sas_apply_pick(frm);
		sas_apply_calc_type(frm);
	},
	sas_supplier(frm) {
		sas_apply_pick(frm);
	},
	sas_carrier(frm) {
		sas_toggle_address(frm);
	},
	sas_payment_method(frm) {
		sas_schedule_preview(frm);
	},
	// R-57: ФОП = склад-джерело (рядки отримують його від ERPNext, сервер підтверджує при збереженні)
	sas_fop(frm) {
		if (frm.doc.sas_fop) frm.set_value("set_warehouse", frm.doc.sas_fop);
	},
});

// Нові рядки одразу отримують напрямок і постачальника замовлення.
frappe.ui.form.on("Sales Order Item", {
	qty(frm) { sas_schedule_preview(frm); },
	rate(frm) { sas_schedule_preview(frm); },
	sas_price_supplier(frm) { sas_schedule_preview(frm); },
	sas_price_currency(frm) { sas_schedule_preview(frm); },
	sas_rate_manager(frm) { sas_schedule_preview(frm); },
	sas_delivery_amount(frm) { sas_schedule_preview(frm); },
	items_remove(frm) { sas_schedule_preview(frm); },
	// R-53: вибрана позиція одразу отримує ціни, валюти і курси (сервер при збереженні рахує те саме).
	// ERPNext після вибору позиції ще кілька разів перераховує рядок (ціна з прайс-листа = 0, одиниці виміру, склад),
	// тож наші значення застосовуємо кілька разів — доки ERPNext не закінчить і числа не «встануть».
	item_code(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (!row.item_code || !frm.doc.sas_supplier) return;
		const code = row.item_code;
		frappe.call({
			method: "sas_sales_access.order_logic.row_defaults",
			args: { item_code: code, supplier: frm.doc.sas_supplier, direction: frm.doc.sas_direction, on_date: frm.doc.transaction_date },
			error: () => frappe.show_alert({ message: __("Не вдалося підтягнути ціни позиції"), indicator: "orange" }),
		}).then((r) => {
			const vals = r.message || {};
			const apply = () => {
				const cur = locals[cdt] && locals[cdt][cdn];
				if (!cur || cur.item_code !== code) return;
				Object.entries(vals).forEach(([field, value]) => {
					if (value === null || value === undefined) return;
					if (cur[field] !== value) frappe.model.set_value(cdt, cdn, field, value);
				});
			};
			frappe.after_ajax(() => [150, 700, 1600].forEach((ms) => setTimeout(apply, ms)));
		});
	},
	// змінили РРЦ — автоціна для клієнта перераховується, якщо її не правили вручну
	sas_price_client(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		const factor = ["EUR", "USD"].includes(row.sas_price_client_currency) ? flt(row.sas_rate_client) : 1;
		if (!factor || !flt(row.sas_price_client)) return;
		if (!flt(row.rate) || flt(row.rate) === flt(row.sas_rate_auto)) {
			const auto = flt(flt(row.sas_price_client) * factor, 2);
			frappe.model.set_value(cdt, cdn, "rate", auto);
			frappe.model.set_value(cdt, cdn, "sas_rate_auto", auto);
		}
	},
	items_add(frm, cdt, cdn) {
		if (frm.doc.sas_supplier) frappe.model.set_value(cdt, cdn, "supplier", frm.doc.sas_supplier);
		if (frm.doc.sas_direction) frappe.model.set_value(cdt, cdn, "cost_center", frm.doc.sas_direction);
	},
});
