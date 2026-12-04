"""Перенос свежей копии Municipal Service (.bak) в базу программы — одной командой.

    python tools\\go_live.py "<путь к .bak>"

1. Восстанавливает .bak в SQL Server LocalDB (экземпляр MSImport) как базу MSCopy — старая копия заменяется.
2. Переносит всё в новую базу программы: build\\golive\\base.db (старая папка удаляется).
3. Сверяет долг каждого абонента с Municipal Service (это делает tools\\import_ms.py) и выводит итог.

Готовая base.db потом встраивается в установщик: build\\build.bat with-base
"""
import os
import re
import shutil
import subprocess
import sys

import pyodbc

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "build", "golive")
SQLDATA = r"C:\sqltmp\db"
LOCALDB = r"C:\Program Files\Microsoft SQL Server\160\Tools\Binn\SqlLocalDB.exe"
sys.stdout.reconfigure(encoding="utf-8")


def localdb_pipe() -> str:
    subprocess.run([LOCALDB, "start", "MSImport"], capture_output=True)
    info = subprocess.run([LOCALDB, "info", "MSImport"], capture_output=True).stdout.decode("cp866", "replace")
    m = re.search(r"(np:\\\\\.\\pipe\\LOCALDB#\w+\\tsql\\query)", info)
    if not m:
        sys.exit("Не удалось запустить SQL Server LocalDB (экземпляр MSImport):\n" + info)
    return m[1]


def restore(pipe: str, bak: str):
    cn = pyodbc.connect(f"DRIVER={{SQL Server}};SERVER={pipe};Trusted_Connection=yes", autocommit=True)
    cur = cn.cursor()
    h = dict(zip([d[0] for d in cur.execute(f"RESTORE HEADERONLY FROM DISK = N'{bak}'").description],
                 cur.fetchone()))
    print(f"Копия базы «{h.get('DatabaseName')}», сделана {h.get('BackupFinishDate')}", flush=True)
    os.makedirs(SQLDATA, exist_ok=True)
    moves = []
    for f in cur.execute(f"RESTORE FILELISTONLY FROM DISK = N'{bak}'").fetchall():
        ext = ".mdf" if f.Type == "D" else ".ldf"
        moves.append(f"MOVE N'{f.LogicalName}' TO N'{SQLDATA}\\MS_{f.LogicalName}{ext}'")
    if cur.execute("SELECT 1 FROM sys.databases WHERE name='MSCopy'").fetchone():
        cur.execute("ALTER DATABASE MSCopy SET SINGLE_USER WITH ROLLBACK IMMEDIATE")
    cur.execute(f"RESTORE DATABASE MSCopy FROM DISK = N'{bak}' WITH {', '.join(moves)}, REPLACE, RECOVERY")
    while cur.nextset():
        pass
    cur.execute("ALTER DATABASE MSCopy SET MULTI_USER")
    cur.execute("ALTER DATABASE MSCopy SET RECOVERY SIMPLE")
    print("Копия восстановлена в SQL Server", flush=True)


def main():
    if len(sys.argv) < 2 or not os.path.isfile(sys.argv[1]):
        sys.exit("Укажите путь к файлу .bak")
    bak = os.path.abspath(sys.argv[1])
    pipe = localdb_pipe()
    restore(pipe, bak)
    shutil.rmtree(OUT, ignore_errors=True)
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "import_ms.py"), pipe, OUT])
    if r.returncode != 0:
        sys.exit("Перенос завершился с ошибкой — установщик не собирать")
    size = os.path.getsize(os.path.join(OUT, "base.db")) / 1e6
    print(f"\nГотово: {os.path.join(OUT, 'base.db')} ({size:.0f} МБ)")


if __name__ == "__main__":
    main()
