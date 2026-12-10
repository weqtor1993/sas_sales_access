// Список клієнтів: статус обдзвону в індикаторі, швидкі фільтри з лічильниками, сортування за датою дзвінка.
(function () {
	const settings = (frappe.listview_settings["Customer"] = frappe.listview_settings["Customer"] || {});

	settings.add_fields = [...new Set([...(settings.add_fields || []), "next_call_date", "call_removed_reason"])];

	// ERPNext показує «On Hold» для заблокованих клієнтів: зберігаємо цей статус, якщо він є.
	const base_indicator = settings.get_indicator;
	settings.get_indicator = function (doc) {
		const hold = base_indicator ? base_indicator(doc) : null;
		if (hold) return hold;
		return frappe.sas_calls.call_indicator(doc);
	};

	const base_onload = settings.onload;
	settings.onload = function (listview) {
		if (base_onload) base_onload(listview);
		add_call_filters(listview);
	};

	function call_filters(today) {
		return {
			// «is set» обов'язковий: фільтр «<» пропускає порожні дати.
			overdue: {
				label: __("Прострочені"),
				filters: [
					["next_call_date", "is", "set"],
					["next_call_date", "<", today],
				],
			},
			today: { label: __("Сьогодні"), filters: [["next_call_date", "=", today]] },
			due: {
				label: __("Сьогодні і прострочені"),
				filters: [
					["next_call_date", "is", "set"],
					["next_call_date", "<=", today],
				],
			},
			no_date: {
				label: __("Без дати"),
				filters: [
					["next_call_date", "is", "not set"],
					["call_removed_reason", "is", "not set"],
				],
			},
			removed: { label: __("Знято з обдзвону"), filters: [["call_removed_reason", "is", "set"]] },
		};
	}

	function apply(listview, filters) {
		listview.sort_by = "next_call_date";
		listview.sort_order = "asc";
		listview.filter_area.clear(false);
		listview.filter_area.add(filters.map((f) => ["Customer", ...f]), true);
	}

	function add_call_filters(listview) {
		const today = frappe.datetime.get_today();
		const groups = call_filters(today);
		const group = __("Обдзвін");

		listview.page.add_inner_button(
			__("Вся база"),
			() => {
				listview.filter_area.clear(false);
				listview.sort_by = "modified";
				listview.sort_order = "desc";
				listview.refresh();
			},
			group
		);

		frappe.call({
			method: "sas_sales_access.customer_calls.get_call_counts",
			callback(r) {
				const counts = r.message || {};
				Object.entries(groups).forEach(([key, g]) => {
					const count = counts[key] != null ? ` (${counts[key]})` : "";
					listview.page.add_inner_button(g.label + count, () => apply(listview, g.filters), group);
				});
			},
		});
	}
})();
