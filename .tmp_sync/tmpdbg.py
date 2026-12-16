def dbg():
    import frappe
    from unittest.mock import patch
    frappe.set_user("Administrator")
    cust = "SAS Test Personal Import"
    if not frappe.db.exists("Customer", cust):
        return "no customer (test data cleaned up)"
    entries = frappe.get_all("SAS Call Log Entry", filters={"customer": cust}, fields=["name","entry_date","text","manager","author"], limit=10)
    return {"entries": [dict(e) for e in entries], "types": {type(e.entry_date).__name__ for e in entries}}
