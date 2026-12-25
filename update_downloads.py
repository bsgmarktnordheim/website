import json
import os
from datetime import datetime
from urllib.parse import quote

DOWNLOAD_DIR = "downloads"
OUTPUT_FILE = "downloads.json"
IGNORE_FILES = {".gitkeep", ".ds_store", "thumbs.db", "readme.md"}


def format_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    kb = num_bytes / 1024
    if kb < 1024:
        return f"{round(kb)} KB"
    mb = kb / 1024
    return f"{mb:.1f}".replace(".", ",") + " MB"


def format_title(filename: str) -> str:
    stem, _ = os.path.splitext(filename)
    title = stem.replace("_", " ").replace("-", " ")
    return " ".join(title.split())


def main():
    files = []
    if os.path.isdir(DOWNLOAD_DIR):
        for entry in os.listdir(DOWNLOAD_DIR):
            if entry.startswith(".") or entry.lower() in IGNORE_FILES:
                continue
            full_path = os.path.join(DOWNLOAD_DIR, entry)
            if not os.path.isfile(full_path):
                continue

            _, ext = os.path.splitext(entry)
            size_bytes = os.path.getsize(full_path)
            files.append({
                "filename": entry,
                "title": format_title(entry),
                "ext": ext.lstrip(".").upper() or "DATEI",
                "size": format_size(size_bytes),
                "url": f"{DOWNLOAD_DIR}/{quote(entry)}"
            })

    files.sort(key=lambda x: x["title"].lower())

    data = {
        "updated_at": datetime.now().strftime("%d.%m.%Y, %H:%M Uhr"),
        "files": files
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print(f"{len(files)} Datei(en) in {OUTPUT_FILE} geschrieben.")


if __name__ == "__main__":
    main()