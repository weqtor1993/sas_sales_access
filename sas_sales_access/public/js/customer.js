// Призначення клієнта менеджерам (див. Migration Octools.md).
// Кнопка і діалог доступні тільки ролі System Manager; сервер перевіряє те саме.

frappe.ui.form.on("Customer", {
	refresh(frm) {
		if (frm.is_new() || !frappe.user_roles.includes("System Manager")) {
			return;
		}

		frm.add_custom_button(__("Призначити менеджерам"), () => open_assign_dialog(frm), __("Призначення"));
		show_assignments(frm);
	},
});

function show_assignments(frm) {
	frappe.call({
		method: "sas_sales_access.customer_assignment.get_assignments",
		args: { customer: frm.doc.name },
		callback(r) {
			const rows = r.message || [];
			if (!rows.length) {
				frm.dashboard.add_indicator(__("Не призначено жодному менеджеру"), "orange");
				return;
			}
			const names = rows.map((row) => row.lead_owner).join(", ");
			frm.dashboard.add_indicator(__("Менеджери: {0}", [names]), "blue");
		},
	});
}

function open_assign_dialog(frm) {
	frappe.call({
		method: "sas_sales_access.customer_assignment.get_managers",
		callback(r) {
			const managers = r.message || [];
			if (!managers.length) {
				frappe.msgprint(__("Немає користувачів з роллю SAS Sales Manager"));
				return;
			}

			const dialog = new frappe.ui.Dialog({
				title: __("Призначити клієнта менеджерам"),
				fields: [
					{
						fieldname: "managers",
						label: __("Менеджери"),
						fieldtype: "MultiSelectPills",
						get_data: () => managers,
						reqd: 1,
					},
				],
				primary_action_label: __("Призначити"),
				primary_action(values) {
					const raw = values.managers || [];
					const selected = Array.isArray(raw) ? raw : String(raw).split(",").map((s) => s.trim()).filter(Boolean);
					if (!selected.length) {
						frappe.msgprint(__("Оберіть хоча б одного менеджера"));
						return;
					}
					frappe.call({
						method: "sas_sales_access.customer_assignment.assign_customer",
						args: { customer: frm.doc.name, managers: JSON.stringify(selected) },
						freeze: true,
						callback() {
							dialog.hide();
							frappe.show_alert({ message: __("Призначено"), indicator: "green" });
							show_assignments(frm);
						},
					});
				},
			});
			dialog.show();
		},
	});
}
