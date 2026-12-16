def dump():
    import frappe
    u = frappe.db.get_value("User", "okt1ua.manager@gmail.com", ["name","enabled","user_type"], as_dict=True)
    roles = frappe.get_all("Has Role", filters={"parent":"okt1ua.manager@gmail.com"}, pluck="role")
    return {"user": u, "roles": roles}
