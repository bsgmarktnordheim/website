import json
import time
from datetime import datetime
from rwk_fetcher import collect_rwk_report_data

now = datetime.now()
hv_year = now.year + (1 if now.month >= 10 else 0)

for versuch in range(2):
    try:
        data = collect_rwk_report_data(hv_year)
        data["updated_at"] = now.strftime("%d.%m.%Y, %H:%M Uhr")
        with open("rwk_data.json", "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        break
    except Exception as e:
        print(f"Versuch {versuch + 1} fehlgeschlagen: {e}")
        if versuch == 0:
            time.sleep(30)
