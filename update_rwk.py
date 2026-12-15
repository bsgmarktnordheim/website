import json
from datetime import datetime
from rwk_fetcher import collect_rwk_report_data

now = datetime.now()
hv_year = now.year + (1 if now.month >= 10 else 0)
data = collect_rwk_report_data(hv_year)
data["updated_at"] = now.strftime("%d.%m.%Y, %H:%M Uhr")

with open("rwk_data.json", "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
