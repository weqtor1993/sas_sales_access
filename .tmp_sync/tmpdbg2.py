def dbg():
    import frappe
    from unittest.mock import patch
    from sas_sales_access import personal_sync as ps
    from sas_sales_access.personal_sync import PERSONAL_TITLES

    frappe.set_user("Administrator")
    cust = "SAS Test Dedup Dbg"
    mgr = "okt1ua.manager@gmail.com"
    if not frappe.db.exists("User", mgr):
        return "no user"
    if frappe.db.exists("Customer", cust):
        frappe.delete_doc("Customer", cust, force=1, ignore_permissions=True)
    customer = frappe.get_doc({"doctype": "Customer", "customer_name": cust, "customer_type": "Individual",
                               "customer_group": "ФО", "territory": "All Territories"}).insert(ignore_permissions=True)
    from sas_sales_access.customer_assignment import assign_customer_to_managers
    assign_customer_to_managers(cust, [mgr])

    class FakeWS:
        def __init__(self, values): self.values = values
        def get_all_values(self): return self.values
    class FakeSheet:
        def __init__(self, s): self.sheets = {"personal": FakeWS(s)}
        def worksheet(self, t): return self.sheets[t]
    class FakeClient:
        def __init__(self, s): self.s = s
        def open_by_key(self, k): return self.s

    row = {t: "" for t in PERSONAL_TITLES}
    row["ID клієнта"] = cust
    row["Резюме"] = "6.05.2026 привіт\nічого"
    sheet_rows = [list(PERSONAL_TITLES), [row[t] for t in PERSONAL_TITLES]]

    with patch.object(frappe.db, "commit"):
        ps._get_client = lambda: FakeClient(FakeSheet(sheet_rows))
        r1 = ps.import_personal(manager_email=mgr, sheet_id="x", sheet_name="personal", dry_run=False)
        entries = frappe.get_all("SAS Call Log Entry", filters={"customer": cust}, fields=["name","entry_date","text","manager"])
        state1 = [dict(e) for e in entries]
        r2 = ps.import_personal(manager_email=mgr, sheet_id="x", sheet_name="personal", dry_run=False)
    frappe.db.delete("SAS Call Log Entry", {"customer": cust})
    frappe.delete_doc("Customer", cust, force=1, ignore_permissions=True)
    return {"r1_resume": r1["resume"], "state_after_r1": state1, "r2_resume": r2["resume"]}
