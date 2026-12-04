"""Бизнес-логика: загрузка платежей, привязка к абонентам, долги, выгрузки."""
import io
import os
import re
import shutil
import tempfile

from . import db, parser

# Абоненты с текущим долгом. Долг = сальдо из Municipal Service на дату debt_date
# минус все платежи, пришедшие после этой даты. Итоги (paid_after, paid_total, last_pay, debt)
# хранятся в самой таблице clients и пересчитываются через refresh_stats().
CLIENTS_SQL = "SELECT * FROM clients"


def refresh_stats(client_ids=None, conn=None):
    """Пересчитывает итоги оплат и долг. client_ids=None — у всех абонентов."""
    if client_ids is not None:
        client_ids = sorted({i for i in client_ids if i})
        if not client_ids:
            return
    sql = """UPDATE clients SET
        paid_total = COALESCE((SELECT SUM(amount) FROM payments p WHERE p.client_id=clients.id AND p.status='matched'), 0),
        paid_after = COALESCE((SELECT SUM(amount) FROM payments p WHERE p.client_id=clients.id AND p.status='matched'
                               AND (clients.debt_date IS NULL OR p.pay_date > clients.debt_date)), 0),
        last_pay   = (SELECT MAX(pay_date) FROM payments p WHERE p.client_id=clients.id AND p.status='matched'),
        charged_after = COALESCE((SELECT SUM(CASE WHEN g.kind='charge' THEN g.amount ELSE -g.amount END)
                                  FROM charges g WHERE g.client_id=clients.id
                                  AND (clients.debt_date IS NULL OR g.op_date > clients.debt_date)), 0)"""
    # долг = сальдо на дату сверки + начисления − перерасчёты − оплаты после неё
    fin = "UPDATE clients SET debt = ROUND(debt_start + charged_after - paid_after, 2)"

    def run(c):
        if client_ids is None:
            c.execute(sql)
            c.execute(fin)
            return
        for i in range(0, len(client_ids), 500):
            part = client_ids[i:i + 500]
            marks = ",".join("?" * len(part))
            c.execute(f"{sql} WHERE id IN ({marks})", part)
            c.execute(f"{fin} WHERE id IN ({marks})", part)

    if conn is not None:
        run(conn)
    else:
        with db.tx() as c:
            run(c)


def client_search(account, fio, address, phone, ske="") -> str:
    return db.client_search_text(account, fio, address, phone, ske)


def payment_search(account, fio, purpose) -> str:
    return db.search_text(account, fio, db.norm_words(purpose))


def norm_acc(a: str) -> str:
    return (a or "").strip().lstrip("0")


def _account_index(conn) -> dict:
    """ЛС из банка → абонент. Подходит и наш ЛС, и ЛС СевКазЭнерго (если он не совпадает с чьим-то нашим ЛС)."""
    rows = conn.execute("SELECT id, account, ske_account FROM clients").fetchall()
    idx = {norm_acc(r["account"]): r["id"] for r in rows}
    for r in rows:
        k = norm_acc(r["ske_account"])
        if k and k not in idx:
            idx[k] = r["id"]
    return idx


def import_payments_file(path: str, source: str, filename: str, bank_hint: str = "",
                         mail_from: str = "", mail_subject: str = "", user_name: str = "") -> dict:
    """Разбирает выписку банка и добавляет новые платежи. Повторные строки пропускаются."""
    stored = _store_file(path, filename)
    try:
        res = parser.parse_payments(stored, bank_hint)
    except parser.SkipFile as e:
        # не оплаты жителей (сводка, дубликат, выписка по счёту) — в журнале отмечается, но это не ошибка
        bank = parser.detect_bank(stored, [], bank_hint) if bank_hint else ""
        with db.tx() as c:
            c.execute("""INSERT INTO imports(source,filename,bank,mail_from,mail_subject,received_at,
                         status,error,file_path,user_name) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                      (source, filename, bank, mail_from, mail_subject, db.now(), "skip", str(e), stored, user_name))
        return {"ok": True, "skipped": True, "reason": str(e), "bank": bank, "total": 0, "added": 0, "dup": 0,
                "unmatched": 0, "sum": 0.0, "import_id": None}
    except Exception as e:  # noqa: BLE001 — любую ошибку показываем в журнале
        msg = parser.human_error(e)
        with db.tx() as c:
            c.execute("""INSERT INTO imports(source,filename,bank,mail_from,mail_subject,received_at,
                         status,error,file_path,user_name) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                      (source, filename, bank_hint, mail_from, mail_subject, db.now(), "error", msg,
                       stored, user_name))
        return {"ok": False, "error": msg}

    rows = res["rows"]
    added = dup = unmatched = 0
    total_sum = 0.0
    with db.tx() as c:
        cur = c.execute("""INSERT INTO imports(source,filename,bank,mail_from,mail_subject,received_at,
                           rows_total,status,file_path,user_name) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                        (source, filename, res["bank"], mail_from, mail_subject, db.now(), len(rows), "ok",
                         stored, user_name))
        import_id = cur.lastrowid
        idx = _account_index(c)
        touched = set()
        cut = _ms_cut(c)
        for p in rows:
            cid = idx.get(norm_acc(p["account"])) if p["account"] else None
            if cid and cut and p["pay_date"] <= cut and _in_ms(c, cid, p["pay_date"], p["amount"]):
                dup += 1          # этот платёж уже перенесён из Municipal Service — второй раз не считаем
                continue
            try:
                c.execute("""INSERT INTO payments(account,fio,pay_date,pay_time,amount,bank,purpose,client_id,
                             status,import_id,row_hash,created_at,search,period) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                          (p["account"], p["fio"], p["pay_date"], p["pay_time"], p["amount"], p["bank"],
                           p["purpose"], cid, "matched" if cid else "unmatched", import_id, p["row_hash"],
                           db.now(), payment_search(p["account"], p["fio"], p["purpose"]),
                           parser.detect_period(p["purpose"], p["pay_date"])))
            except Exception as e:  # noqa: BLE001
                if "UNIQUE" in str(e):
                    dup += 1
                    continue
                raise
            added += 1
            total_sum += p["amount"]
            touched.add(cid)
            if not cid:
                unmatched += 1
        c.execute("UPDATE imports SET rows_added=?, rows_dup=?, rows_unmatched=?, sum_added=? WHERE id=?",
                  (added, dup, unmatched, round(total_sum, 2), import_id))
        refresh_stats(touched, c)
    return {"ok": True, "bank": res["bank"], "total": len(rows), "added": added, "dup": dup,
            "unmatched": unmatched, "sum": round(total_sum, 2), "import_id": import_id}


def _ms_cut(c) -> str:
    """Дата последнего платежа, перенесённого из Municipal Service ('' — переноса не было)."""
    r = c.execute("SELECT MAX(pay_date) d FROM payments WHERE row_hash LIKE 'ms:%'").fetchone()
    return (r["d"] if r else "") or ""


def _in_ms(c, cid, pay_date: str, amount: float) -> bool:
    """Есть ли в перенесённых из MS такой же платёж, ещё не «занятый» строкой банковского реестра."""
    ms = c.execute("""SELECT COUNT(*) n FROM payments WHERE client_id=? AND pay_date=? AND abs(amount-?)<0.01
                      AND row_hash LIKE 'ms:%'""", (cid, pay_date, amount)).fetchone()["n"]
    if not ms:
        return False
    bank = c.execute("""SELECT COUNT(*) n FROM payments WHERE client_id=? AND pay_date=? AND abs(amount-?)<0.01
                        AND row_hash NOT LIKE 'ms:%' AND row_hash NOT LIKE 'cash:%' AND status!='excluded'""",
                     (cid, pay_date, amount)).fetchone()["n"]
    return bank < ms


def log_import_error(source: str, filename: str, bank: str, msg: str, mail_from: str = "",
                     mail_subject: str = "", user_name: str = "") -> dict:
    """Запись в журнал загрузок о файле, который не удалось обработать (например, битый архив)."""
    with db.tx() as c:
        c.execute("""INSERT INTO imports(source,filename,bank,mail_from,mail_subject,received_at,
                     status,error,user_name) VALUES(?,?,?,?,?,?,?,?,?)""",
                  (source, filename, bank, mail_from, mail_subject, db.now(), "error", msg, user_name))
    return {"ok": False, "error": msg}


def log_import_skip(source: str, filename: str, bank: str, reason: str, mail_from: str = "",
                    mail_subject: str = "", user_name: str = "", data: bytes | None = None) -> None:
    """Запись в журнал о файле, который сознательно не загружен (не ошибка). data — сам файл: сохраняется,
    чтобы его можно было открыть из журнала и понять, нужен ли он."""
    stored = ""
    if data is not None:
        fd, tmp = tempfile.mkstemp(suffix=os.path.splitext(filename)[1])
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        try:
            stored = _store_file(tmp, filename)
        finally:
            os.remove(tmp)
    with db.tx() as c:
        c.execute("""INSERT INTO imports(source,filename,bank,mail_from,mail_subject,received_at,
                     status,error,file_path,user_name) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                  (source, filename, bank, mail_from, mail_subject, db.now(), "skip", reason, stored, user_name))


def _store_file(path: str, filename: str) -> str:
    """Копия каждого полученного файла хранится в data/inbox/ГГГГ-ММ/."""
    folder = os.path.join(db.INBOX_DIR, db.now()[:7])
    os.makedirs(folder, exist_ok=True)
    base = "".join(ch for ch in filename if ch not in '<>:"/\\|?*') or "file.xlsx"
    dest = os.path.join(folder, f"{db.now().replace(':', '').replace(' ', '_')}_{base}")
    if os.path.abspath(path) != os.path.abspath(dest):
        shutil.copyfile(path, dest)
    return dest


def import_clients(rows: list[dict], debt_date: str | None, update_existing: bool) -> dict:
    added = updated = skipped = 0
    with db.tx() as c:
        existing = {r["account"]: r["id"] for r in c.execute("SELECT id, account FROM clients")}
        for r in rows:
            cid = existing.get(r["account"])
            if cid and not update_existing:
                skipped += 1
                continue
            ske = (r.get("ske_account") or "").strip()
            search = client_search(r["account"], r["fio"], r["address"], r["phone"], ske)
            if cid:
                cols = r.get("_cols") or {"fio", "address", "phone", "residents", "tariff", "note"}
                sets, vals = ["updated_at=?"], [db.now()]
                for k in ("fio", "address", "phone", "residents", "tariff", "note"):
                    if k in cols:
                        sets.append(f"{k}=?")
                        vals.append(r[k])
                if ske:
                    sets.append("ske_account=?")
                    vals.append(ske)
                if r["debt_start"] is not None:
                    sets += ["debt_start=?", "debt_date=?"]
                    vals += [r["debt_start"], debt_date]
                c.execute(f"UPDATE clients SET {', '.join(sets)} WHERE id=?", (*vals, cid))
                cur = c.execute("SELECT account, fio, address, phone, ske_account FROM clients WHERE id=?", (cid,)).fetchone()
                c.execute("UPDATE clients SET search=? WHERE id=?", (client_search(*cur), cid))
                updated += 1
            else:
                c.execute("""INSERT INTO clients(account,fio,address,phone,residents,tariff,debt_start,debt_date,
                             note,created_at,updated_at,search,ske_account) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                          (r["account"], r["fio"], r["address"], r["phone"], r["residents"], r["tariff"],
                           r["debt_start"] or 0, debt_date if r["debt_start"] is not None else None,
                           r["note"], db.now(), db.now(), search, ske))
                existing[r["account"]] = True
                added += 1
        refresh_stats(None, c)
    matched = rematch_unmatched()
    return {"added": added, "updated": updated, "skipped": skipped, "matched": matched}


def rematch_unmatched() -> int:
    """Пробует привязать нераспознанные платежи к абонентам (например, после загрузки базы)."""
    n = 0
    touched = set()
    with db.tx() as c:
        idx = _account_index(c)
        for p in c.execute("SELECT id, account FROM payments WHERE status='unmatched' AND account<>''").fetchall():
            cid = idx.get(norm_acc(p["account"]))
            if cid:
                c.execute("UPDATE payments SET client_id=?, status='matched' WHERE id=?", (cid, p["id"]))
                touched.add(cid)
                n += 1
        refresh_stats(touched, c)
    return n


# ---------- Excel-выгрузки ----------

def make_xlsx(title: str, columns: list[tuple[str, str, str]], rows: list[dict], subtitle: str = "",
              total_cols: tuple = ()) -> bytes:
    """columns: (ключ, заголовок, тип: text|money|date|int)."""
    import openpyxl
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Alignment, Border, Font, NamedStyle, PatternFill, Side
    from openpyxl.utils import get_column_letter

    # потоковая запись: на 15 000 строк в разы быстрее, чем оформлять каждую ячейку отдельно
    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet(re.sub(r"[:\\/?*\[\]]", " ", title)[:31].strip() or "Лист1")   # Excel запрещает эти символы
    thin = Side(style="thin", color="CCCCCC")
    border = Border(top=thin, bottom=thin, left=thin, right=thin)
    st_text = NamedStyle("t", border=border)
    st_money = NamedStyle("m", border=border, number_format="#,##0.00")
    st_head = NamedStyle("h", border=border, font=Font(bold=True, color="FFFFFF"),
                         fill=PatternFill("solid", fgColor="1F6F5C"), alignment=Alignment(vertical="center", wrap_text=True))
    st_int = NamedStyle("i", border=border, number_format="#,##0")
    st_date = NamedStyle("d", border=border, number_format="DD.MM.YYYY")
    st_total = NamedStyle("s", border=border, font=Font(bold=True), number_format="#,##0.00")
    st_total_int = NamedStyle("si", border=border, font=Font(bold=True), number_format="#,##0")
    for stl in (st_text, st_money, st_head, st_total, st_int, st_date, st_total_int):
        wb.add_named_style(stl)

    from datetime import date as _date

    def as_date(v):
        """Дата — настоящей датой Excel (сортируется и считается), а не текстом."""
        if not v:
            return None
        try:
            return _date.fromisoformat(str(v)[:10])
        except ValueError:
            return v

    tot = None
    if total_cols and rows:
        tot = [round(sum(float(r.get(key) or 0) for r in rows), 2) if key in total_cols else None for key, _, _ in columns]

    # ширина колонки — по самому длинному значению В ТОМ ВИДЕ, как его покажет Excel («2 138 789,85»),
    # включая строку ИТОГО: иначе Excel рисует «####»
    def shown(v, typ):
        if v is None or v == "":
            return ""
        if typ == "money":
            try:
                return f"{float(v):,.2f}"
            except (TypeError, ValueError):
                return str(v)
        if typ == "int":
            try:
                return f"{float(v):,.0f}"
            except (TypeError, ValueError):
                return str(v)
        if typ == "date":
            return "00.00.0000"
        return str(v)

    sample = rows if len(rows) <= 3000 else rows[:1500] + rows[-1500:]
    for j, (key, head, typ) in enumerate(columns, start=1):
        vals = [shown(r.get(key), typ) for r in sample]
        if tot and tot[j - 1] is not None:
            vals.append(shown(tot[j - 1], typ))
        width = max([len(str(head)) * (0.9 if typ in ("money", "int") else 1)] + [len(x) for x in vals]) + 3
        ws.column_dimensions[get_column_letter(j)].width = min(max(width, 12 if typ == "money" else 8), 60)
    ws.freeze_panes = "A5"

    def cell(v, style):
        c = WriteOnlyCell(ws, value=v)
        c.style = style
        return c

    t = WriteOnlyCell(ws, value=title)
    t.font = Font(bold=True, size=14)
    ws.append([t])
    ws.append([subtitle or db.get_setting("company_name")])
    ws.append([])
    ws.append([cell(h, "h") for _, h, _ in columns])
    style_of = {"money": "m", "int": "i", "date": "d"}
    for r in rows:
        vals = []
        for key, _, typ in columns:
            v = r.get(key)
            if typ == "date":
                v = as_date(v)
            elif typ in ("money", "int") and isinstance(v, str):
                try:
                    v = float(v.replace(" ", "").replace(",", "."))   # число — числом, чтобы Excel мог считать
                except ValueError:
                    pass
            vals.append(cell(v, style_of.get(typ, "t")))
        ws.append(vals)
    if tot:
        tot[0] = "ИТОГО"
        ws.append([cell(v, "si" if typ == "int" else "s") for v, (_, _, typ) in zip(tot, columns)])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
