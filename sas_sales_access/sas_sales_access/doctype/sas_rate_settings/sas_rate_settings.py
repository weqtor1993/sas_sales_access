import frappe
from frappe import _
from frappe.model.document import Document


class SASRateSettings(Document):
	"""Ваги джерел курсу і година автооновлення (TZ-07 T3.1a). Доступ — System Manager."""

	def validate(self):
		weights = (self.weight_privat, self.weight_minfin, self.weight_google)
		if any((w or 0) < 0 for w in weights):
			frappe.throw(_("Вага не може бути від'ємною"))
		if not any((w or 0) > 0 for w in weights):
			frappe.throw(_("Хоча б одна вага має бути більшою за нуль"))
		if not 0 <= (self.update_hour or 0) <= 23:
			frappe.throw(_("Година має бути від 0 до 23"))
