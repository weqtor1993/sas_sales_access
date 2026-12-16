import frappe, json
from sas_sales_access.personal_sync import get_personal_sync_config
from sas_sales_access.sheets_export import _get_client
cfg = get_personal_sync_config("okt1ua.manager@gmail.com")
print("CFG:", cfg)
sheet = _get_client().open_by_key(cfg.spreadsheet_id)
ws = sheet.worksheet(cfg.sheet_name)
vals = ws.get_all_values()
print("ROWS:", len(vals))
hdr = vals[0]
print("HDR:", json.dumps(hdr, ensure_ascii=False))
ri = hdr.index("Резюме") if "Резюме" in hdr else None
print("RESUME_COL_IDX:", ri)
for i, r in enumerate(vals[1:4], start=2):
    print(f"--- row {i} ID={r[0]!r}")
    print(repr(r[ri])[:2500] if ri is not None and ri < len(r) else "N/A")
