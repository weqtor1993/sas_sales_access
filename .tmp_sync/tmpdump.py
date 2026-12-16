import json, traceback

def dump():
    try:
        from sas_sales_access.personal_sync import get_personal_sync_config
        from sas_sales_access.sheets_export import _get_client
        cfg = get_personal_sync_config("okt1ua.manager@gmail.com")
        sheet = _get_client().open_by_key(cfg.spreadsheet_id)
        ws = sheet.worksheet(cfg.sheet_name)
        vals = ws.get_all_values()
        with open("/tmp/personal_sheet.json", "w", encoding="utf-8") as f:
            json.dump(vals, f, ensure_ascii=False, indent=1)
        return {"rows": len(vals)}
    except Exception:
        return {"error": traceback.format_exc()[-2000:]}
