import frappe
from frappe import _
from frappe.model.document import Document


class SASCostRule(Document):
	"""Правило витрат (TZ-07 R-44): одна складова витрат рядка замовлення, область, «діє з», формула або відсоток.

	Доступ — System Manager. Розрахунок — `sas_sales_access.cost_rules`."""

	def validate(self):
		from sas_sales_access import cost_rules

		if self.scope_type == "Напрямок" and not self.direction:
			frappe.throw(_("Вкажіть напрямок"))
		if self.scope_type == "Постачальник" and not self.supplier:
			frappe.throw(_("Вкажіть постачальника"))
		if self.scope_type != "Напрямок":
			self.direction = None
		if self.scope_type != "Постачальник":
			self.supplier = None
		self.component = (self.component or "").strip()
		if self.mode == "Формула":
			self.pct = None
			cost_rules.check_formula(self.formula, self.level or cost_rules.LEVEL_ROW)
		else:
			self.formula = None
			if self.pct is None:
				frappe.throw(_("Вкажіть відсоток"))
		duplicate = frappe.db.exists(
			"SAS Cost Rule",
			{
				"component": self.component,
				"level": self.level or cost_rules.LEVEL_ROW,
				"valid_from": self.valid_from,
				"scope_type": self.scope_type,
				"direction": self.direction or ["is", "not set"],
				"supplier": self.supplier or ["is", "not set"],
				"payment_method": self.payment_method or ["is", "not set"],
				"name": ["!=", self.name],
			},
		)
		if duplicate:
			frappe.throw(_("Таке правило на цю дату вже є: {0}").format(duplicate))
