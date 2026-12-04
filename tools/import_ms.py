"""Перенос базы Municipal Service в программу «Платежи».

Запуск (на компьютере разработчика, где копия .bak восстановлена в SQL Server / LocalDB):
    python tools\\import_ms.py "<сервер SQL>" "<папка данных программы>" [--keep-controllers]

  <сервер SQL>      например  np:\\\\.\\pipe\\LOCALDB#XXXX\\tsql\\query   или   (localdb)\\MSImport
  <папка данных>    куда положить готовую базу (base.db). Должна быть пустой.

Что переносится: улицы, дома, контролёры, абоненты, тарифы, история проживающих, все начисления,
перерасчёты и оплаты с 2014 года. В конце долг каждого абонента сверяется с Municipal Service.
По пожеланию клиента все дома закрепляются за одним контролёром (Бейсембаева);
--keep-controllers оставляет контролёров как было.
"""
import os
import re
import sys
import time
from datetime import timedelta

import pyodbc

SERVER, TARGET = sys.argv[1], sys.argv[2]
KEEP_CONTROLLERS = "--keep-controllers" in sys.argv
os.environ["PLATEZHI_DATA"] = TARGET
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

from app import db, services  # noqa: E402

# Источник оплаты в Municipal Service → название в программе
CHANNELS = {
    "Каспий Банк": "Kaspi", "Народный банк": "Halyk", "Банк ЦентрКредит": "BCC",
    "Почта от населения": "Казпочта", "По приходным": "Наличные (1С)", "СЕВКАЗЭНЕРГО": "СевКазЭнерго",
    "Наличка от населения ч/з предприятия": "Наличные (предприятие)",
}
COMMENT_RE = re.compile(r"^\s*(\d+)\s+([\d.]+)\s+(\d\d)\.(\d\d)\.(\d{4})-(\d\d)\.(\d\d)\.(\d{4})")


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


ms = pyodbc.connect(f"DRIVER={{SQL Server}};SERVER={SERVER};DATABASE=MSCopy;Trusted_Connection=yes")
mc = ms.cursor()

os.makedirs(TARGET, exist_ok=True)
if os.path.exists(os.path.join(TARGET, "base.db")):
    sys.exit("В папке уже есть base.db — укажите пустую папку.")
db.init()
now = db.now()

with db.tx() as c:
    # --- контролёры
    ctrls = mc.execute("SELECT Id, ShortName, Value, DelRec FROM rControllers").fetchall()
    main_ctrl = next((x.Id for x in ctrls if x.ShortName.strip().lower().startswith("бейсембаева")), None)
    names = {x.Id: x.ShortName for x in ctrls}
    for x in ctrls:
        active = 0 if x.DelRec else 1
        if not KEEP_CONTROLLERS and x.Id != main_ctrl:
            active = 0
        c.execute("INSERT INTO controllers(id, name, short, active) VALUES(?,?,?,?)",
                  (x.Id, x.Value.strip(), x.ShortName.strip(), active))
    log(f"контролёров: {len(ctrls)}; основной — #{main_ctrl}")

    # --- улицы и дома
    streets = {r.Id: r.Value.strip() for r in mc.execute("SELECT Id, Value FROM rStreets")}
    c.executemany("INSERT INTO streets(id, name) VALUES(?,?)", list(streets.items()))
    houses = mc.execute("SELECT Id, CloseCard, ControllerId, EvroContainer, Hostel, StreetId, House, Letter, Comment FROM rHouses").fetchall()
    house_addr = {}
    for h in houses:
        ctrl = h.ControllerId if KEEP_CONTROLLERS or not main_ctrl else main_ctrl
        note = (h.Comment or "").strip()
        if not KEEP_CONTROLLERS and h.ControllerId and h.ControllerId != main_ctrl:
            note = (note + f" (ранее контролёр: {names.get(h.ControllerId, h.ControllerId)})").strip()
        letter = (h.Letter or "").strip()
        c.execute("""INSERT INTO houses(id, street_id, number, letter, controller_id, evro, closed, hostel, note)
                     VALUES(?,?,?,?,?,?,?,?,?)""",
                  (h.Id, h.StreetId, str(h.House), letter, ctrl, int(bool(h.EvroContainer)), int(bool(h.CloseCard)),
                   int(bool(h.Hostel)), note))
        house_addr[h.Id] = f"{streets.get(h.StreetId, '')} {h.House}" + (f"\"{letter}\"" if letter else "")
    log(f"улиц: {len(streets)}, домов: {len(houses)}")

    # --- тарифы
    for t in mc.execute("SELECT FromDate, Tariff0, Tariff1 FROM rTariffs ORDER BY FromDate"):
        c.execute("INSERT INTO tariffs(date_from, t0, t1) VALUES(?,?,?)",
                  (t.FromDate.strftime("%Y-%m-%d"), float(t.Tariff0), float(t.Tariff1)))

    # --- абоненты (лицевой счёт = код абонента Municipal Service)
    cons = mc.execute("SELECT Id, ConsName, HouseId, Flat, Common, Phone, Comment, Saldo FROM tConsumers").fetchall()
    ms_saldo = {}
    rows = []
    for x in cons:
        addr = house_addr.get(x.HouseId, "") + (f" кв. {x.Flat}" if x.Flat else "")
        fio, phone = (x.ConsName or "").strip(), (x.Phone or "").strip()
        rows.append((x.Id, str(x.Id), fio, addr, phone, x.Common or 0, "", 0, None, (x.Comment or "").strip(), now, now,
                     services.client_search(str(x.Id), fio, addr, phone), x.HouseId, str(x.Flat or "")))
        ms_saldo[x.Id] = float(x.Saldo or 0)
    c.executemany("""INSERT INTO clients(id, account, fio, address, phone, residents, tariff, debt_start, debt_date, note,
                     created_at, updated_at, search, house_id, flat) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
    log(f"абонентов: {len(rows)}")

    # --- история проживающих
    hist = mc.execute("SELECT Id, ChangeDate, OldCommon, NewCommon, Comment FROM iChangeCommon ORDER BY Id, ChangeDate, ChangeNo").fetchall()
    c.executemany("""INSERT INTO residents_history(client_id, change_date, old_value, new_value, comment, user_name, created_at)
                     VALUES(?,?,?,?,?,?,?)""",
                  [(h.Id, h.ChangeDate.strftime("%Y-%m-%d"), h.OldCommon, h.NewCommon, (h.Comment or "").strip(),
                    "Municipal Service", now) for h in hist if h.Id in ms_saldo])
    log(f"изменений проживающих: {len(hist)}")

    # --- операции: начисления, перерасчёты, оплаты
    cur = c.execute("""INSERT INTO imports(source, filename, bank, received_at, rows_total, status, user_name)
                       VALUES('manual','Перенос из Municipal Service','Municipal Service',?,0,'ok','перенос')""", (now,))
    import_id = cur.lastrowid
    cond = {r.Id: (r.Value.strip(), r.AccountTypeId) for r in mc.execute("SELECT Id, Value, AccountTypeId FROM rConductings")}
    n_ch = n_pay = 0
    for table in ("tAccountsOld", "tAccounts"):
        mc.execute(f"SELECT Id, AccDate, ConductingId, AccSum, Comment FROM {table} ORDER BY AccDate")
        k = 0
        while True:
            batch = mc.fetchmany(20000)
            if not batch:
                break
            charges, pays = [], []
            for a in batch:
                k += 1
                if a.Id not in ms_saldo:
                    continue
                name, typ = cond.get(a.ConductingId, ("?", 0))
                d = a.AccDate.strftime("%Y-%m-%d")
                amount = float(a.AccSum or 0)
                comment = (a.Comment or "").strip()
                if typ in (1, 2):
                    res = tar = df = dt = None
                    m = COMMENT_RE.match(a.Comment or "")
                    if m and typ == 1:
                        res, tar = int(m[1]), float(m[2])
                        df = f"{m[5]}-{m[4]}-{m[3]}"
                        to = a.AccDate.__class__(int(m[8]), int(m[7]), int(m[6])) - timedelta(days=1)
                        dt = to.strftime("%Y-%m-%d")
                        comment = f"{res} чел × {tar:.0f} ₸"
                    elif typ == 2:
                        comment = (name + (": " + re.sub(r"\s+", " ", comment) if comment else "")).strip()
                    charges.append((a.Id, d[:7], d, "charge" if typ == 1 else "recalc", amount, res, tar, df, dt,
                                    comment, "ms", f"ms-{table}", "Municipal Service", now))
                    n_ch += 1
                elif typ == 3:
                    bank = CHANNELS.get(name, name or "Оплата")
                    pays.append((str(a.Id), "", d, "", amount, bank, comment, a.Id, "matched", import_id,
                                 f"ms:{table}:{k}", now, now, services.payment_search(str(a.Id), "", comment), ""))
                    n_pay += 1
            if charges:
                c.executemany("""INSERT INTO charges(client_id, month, op_date, kind, amount, residents, tariff, days_from,
                                 days_to, comment, source, batch, user_name, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                              charges)
            if pays:
                c.executemany("""INSERT INTO payments(account, fio, pay_date, pay_time, amount, bank, purpose, client_id,
                                 status, import_id, row_hash, created_at, exported_at, search, period)
                                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", pays)
            log(f"  {table}: {k} строк, начислений/перерасчётов {n_ch}, оплат {n_pay}")
    c.execute("UPDATE imports SET rows_total=?, rows_added=?, sum_added=(SELECT COALESCE(SUM(amount),0) FROM payments WHERE import_id=?) WHERE id=?",
              (n_pay, n_pay, import_id, import_id))

    # --- настройки компании из Municipal Service
    st = {r.Id: (r.Value or "").strip() for r in mc.execute("SELECT Id, Value FROM iProgrammSetting")}
    for key, sid in (("company_name", 1), ("company_bin", 2), ("company_bank", 3), ("company_iban", 4),
                     ("company_director_title", 6), ("company_director", 7), ("receipt_note1", 8),
                     ("receipt_deadline", 10), ("receipt_note2", 12)):
        if st.get(sid):
            c.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      (key, st[sid]))
    log("настройки компании перенесены")

log("пересчёт долгов…")
with db.tx() as c:
    from app import billing
    billing.sync_current_residents(c)
    services.refresh_stats(None, c)

# --- сверка с Municipal Service
bad = []
for r in db.q("SELECT id, debt FROM clients"):
    if abs(r["debt"] - ms_saldo.get(r["id"], 0)) > 0.01:
        bad.append((r["id"], r["debt"], ms_saldo.get(r["id"])))
total_ms = round(sum(ms_saldo.values()), 2)
total_app = db.q1("SELECT ROUND(SUM(debt), 2) s FROM clients")["s"]
log(f"СВЕРКА: абонентов {len(ms_saldo)}, расхождений {len(bad)}; общий долг MS {total_ms:,.2f} / программа {total_app:,.2f}")
for b in bad[:20]:
    log(f"  расхождение: ЛС {b[0]}: программа {b[1]:.2f}, MS {b[2]:.2f}")

# база — одним файлом, без журнала WAL рядом: её копируют в установщик и на другой компьютер
import sqlite3  # noqa: E402

con = sqlite3.connect(db.DB_PATH)
con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
con.execute("VACUUM")
con.execute("PRAGMA journal_mode=DELETE")
con.close()
log(f"Готово. База: {db.DB_PATH} ({os.path.getsize(db.DB_PATH) / 1e6:.0f} МБ)")
if bad:
    sys.exit(2)       # долги разошлись — такую базу клиенту не отдавать
