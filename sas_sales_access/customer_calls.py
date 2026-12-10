"""Обдзвін: дата наступного дзвінка, результати дзвінків і резюме в картці клієнта.

Правила (повний опис — «Логіка обдзвону.md» у корені проєкту):
- Після кожного дзвінка менеджер ставить дату наступного дзвінка.
  Якщо дати немає, клієнт знімається з обдзвону з причиною.
- last_call_date оновлюється тільки при результаті «Розмова». НБ і ПЗ її не чіпають.
- Кожен коментар на Customer отримує дату занесення на початку: «дд.мм.рр · текст».

Усе, що міняє стан обдзвону, іде через log_call, щоб правила діяли однаково з будь-якого екрана.
"""

import html
import re

import frappe
from frappe import _
from frappe.utils import getdate, nowdate

RESULT_TALK = "Розмова"
RESULT_NO_ANSWER = "НБ"
RESULT_OUT_OF_ZONE = "ПЗ"
CALL_RESULTS = (RESULT_TALK, RESULT_NO_ANSWER, RESULT_OUT_OF_ZONE)

REMOVED_REASONS = (
    "Відмова",
    "Немає потреби",
    "Помилковий номер",
    "Переїхав / закрився",
    "Купив у конкурента",
    "Інше",
)

STAMP_SEP = " · "
SUMMARY_MAX_LENGTH = 500

_TAG_RE = re.compile(r"<[^>]+>")
_STAMP_RE = re.compile(r"^\d{2}\.\d{2}\.\d{2}(?:\d{2})? · ")


def _plain(content):
    return html.unescape(_TAG_RE.sub("", content or "")).strip()


def _date_stamp():
    return getdate(nowdate()).strftime("%d.%m.%y") + STAMP_SEP


def stamp_customer_comment(doc, method=None):
    """Hook Comment.before_insert: додає дату занесення до коментаря на Customer."""
    if doc.comment_type != "Comment" or doc.reference_doctype != "Customer":
        return
    content = doc.content or ""
    plain = _plain(content)
    if not plain or _STAMP_RE.match(plain):
        return
    stamp = _date_stamp()
    if content.lstrip().startswith("<p>"):
        # Дата всередині першого абзацу, щоб редактор і таймлайн показували її разом із текстом.
        doc.content = content.replace("<p>", "<p>" + stamp, 1)
    else:
        doc.content = stamp + content


@frappe.whitelist(methods=["POST"])
def log_call(customer, result, comment=None, next_call_date=None, removed_reason=None):
    """Записує дзвінок: результат, резюме, дату наступного дзвінка або причину зняття з обдзвону."""
    if result not in CALL_RESULTS:
        frappe.throw(_("Невідомий результат дзвінка: {0}").format(result))

    comment = (comment or "").strip()
    if result == RESULT_TALK and not comment:
        frappe.throw(_("Для розмови опишіть резюме."))

    if removed_reason and removed_reason not in REMOVED_REASONS:
        frappe.throw(_("Невідома причина зняття з обдзвону: {0}").format(removed_reason))

    next_date = getdate(next_call_date) if next_call_date else None
    if not next_date and not removed_reason:
        frappe.throw(_("Вкажіть дату наступного дзвінка або причину зняття з обдзвону."))

    doc = frappe.get_doc("Customer", customer)
    doc.check_permission("write")

    text = result + (f": {comment}" if comment else "")
    note = frappe.get_doc(
        {
            "doctype": "Comment",
            "comment_type": "Comment",
            "reference_doctype": "Customer",
            "reference_name": doc.name,
            "content": frappe.utils.escape_html(text),
        }
    ).insert(ignore_permissions=True)

    if result == RESULT_TALK:
        doc.last_call_date = nowdate()
    doc.last_call_result = result
    doc.call_summary = _plain(note.content)[:SUMMARY_MAX_LENGTH]
    doc.next_call_date = next_date
    # Дата має пріоритет: клієнт з датою завжди в обдзвоні.
    doc.call_removed_reason = None if next_date else removed_reason
    doc.save()

    return {
        "customer": doc.name,
        "last_call_date": doc.last_call_date,
        "next_call_date": doc.next_call_date,
        "call_removed_reason": doc.call_removed_reason,
        "call_summary": doc.call_summary,
    }


@frappe.whitelist()
def get_call_counts():
    """Лічильники для кнопок списку клієнтів. Враховують права поточного користувача."""
    today = nowdate()

    def count(filters):
        # get_list застосовує права користувача (фільтр менеджера). Рядкові SQL-функції у fields заборонені в Frappe 16.
        return len(frappe.get_list("Customer", filters=filters, pluck="name", limit_page_length=0))

    # Фільтр «<» у Frappe пропускає порожні дати (NULL), тому додаємо explicit «is set».
    return {
        "overdue": count([["next_call_date", "is", "set"], ["next_call_date", "<", today]]),
        "today": count({"next_call_date": today}),
        "due": count([["next_call_date", "is", "set"], ["next_call_date", "<=", today]]),
        "no_date": count({"next_call_date": ["is", "not set"], "call_removed_reason": ["is", "not set"]}),
        "removed": count({"call_removed_reason": ["is", "set"]}),
    }
