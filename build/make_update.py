"""Готовит файлы обновления после сборки (build\\build.bat):
  dist\\update\\PlatezhiServer-<версия>.zip
  dist\\update\\version.json

Использование:
  python build\\make_update.py "Что нового в этой версии" [базовый адрес]

Базовый адрес — где будут лежать файлы, например для GitHub:
  https://github.com/<логин>/platezhi-updates/releases/latest/download
Оба файла загружаются туда, а в программе (Настройки → Обновления) указывается
<базовый адрес>/version.json — один раз, при установке.
"""
import hashlib
import json
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app.version import VERSION  # noqa: E402

notes = sys.argv[1] if len(sys.argv) > 1 else ""
base = (sys.argv[2] if len(sys.argv) > 2 else os.environ.get("PLATEZHI_UPDATE_BASE", "")).rstrip("/")
src = os.path.join(ROOT, "dist", "PlatezhiServer")
out = os.path.join(ROOT, "dist", "update")
os.makedirs(out, exist_ok=True)
name = f"PlatezhiServer-{VERSION}.zip"
zpath = os.path.join(out, name)
with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
    for folder, _, files in os.walk(src):
        for f in files:
            full = os.path.join(folder, f)
            z.write(full, os.path.join("PlatezhiServer", os.path.relpath(full, src)))
h = hashlib.sha256(open(zpath, "rb").read()).hexdigest()
info = {"version": VERSION, "url": f"{base}/{name}" if base else name, "sha256": h, "notes": notes}
with open(os.path.join(out, "version.json"), "w", encoding="utf-8") as f:
    json.dump(info, f, ensure_ascii=False, indent=2)
print(f"Обновление {VERSION}: {zpath} ({os.path.getsize(zpath) / 1e6:.0f} МБ)")
print(json.dumps(info, ensure_ascii=False, indent=2))
if not base:
    print("ВНИМАНИЕ: не указан базовый адрес — впишите полный адрес zip в поле url файла version.json.")
