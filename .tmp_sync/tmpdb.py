import json, traceback

def dump():
    try:
        import frappe
        ids = ["1","10","100","1000","1001","1002","1003","1004","1005","1006"]
        rows = frappe.get_all("Customer Manager", filters={"user":"okt1ua.manager@gmail.com","parent":["in",ids]},
            fields=["parent","ad_channel","acquired_date","last_purchase_date","client_type","abc","ltv","retention","cluster","customer_journey","funnel_stage","competitor","last_contact_date","next_call_date","removal_reason"], order_by="parent asc")
        logs = frappe.get_all("SAS Call Log Entry", filters={"manager":"okt1ua.manager@gmail.com"}, fields=["name","customer","entry_date","result","text","author","created_at"], limit=20)
        return {"rows": [dict(r) for r in rows], "log_count_total": frappe.db.count("SAS Call Log Entry", {"manager":"okt1ua.manager@gmail.com"}), "logs_sample": [dict(r) for r in logs]}
    except Exception:
        return {"error": traceback.format_exc()[-2000:]}
