"""Биллинг как в Municipal Service: начисления «проживающие × тариф», перерасчёты, история проживающих,
выписка лицевого счёта, отчёт контролёра, данные для квитанций.

Правила (сверены с базой Municipal Service):
  • начисление за месяц = проживающие × тариф; если число проживающих менялось внутри месяца —
    месяц делится на отрезки, каждый считается пропорционально дням (как 929,03 + 30,97 вместо 960);
  • тариф t0 — обычный дом, t1 — дом с евроконтейнером;
  • перерасчёт с положительной суммой уменьшает долг, с отрицательной — доначисляет;
  • операции начисления датируются 1-м числом месяца, оплаты — датой оплаты;
  • оплата учитывается в том месяце, когда её внесли.
"""
import calendar
import uuid
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from . import db, services

MONTHS = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь",
          "ноябрь", "декабрь"]
MONTHS_GEN = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
              "ноября", "декабря"]


class BillingError(Exception):
    pass


def r0(x) -> int:
    """Целые тенге: 1439,68 → 1440 (по правилам округления)."""
    return int(Decimal(str(x or 0)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def month_title(ym: str) -> str:
    return f"{MONTHS[int(ym[5:7]) - 1].capitalize()} {ym[:4]} г."


def month_bounds(ym: str) -> tuple[date, date]:
    y, m = int(ym[:4]), int(ym[5:7])
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def next_month(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    return f"{y + (m == 12)}-{(m % 12) + 1:02d}"


# ---------- закрытие отчётного периода ----------

def closed_until() -> str:
    """Последний закрытый месяц (YYYY-MM) или ''. Операции, датированные закрытым месяцем, менять нельзя."""
    return db.get_setting("closed_until") or ""


def check_open(d: str, what: str = "Операция") -> None:
    c = closed_until()
    if c and d and d[:7] <= c:
        raise BillingError(f"{what}: отчётный период по {month_title(c)} включительно закрыт. "
                           "Изменять операции закрытых месяцев нельзя (открыть период может администратор в «Начисления»).")


def close_period(ym: str, user_name: str) -> None:
    db.set_setting("closed_until", ym)
    db.audit(user_name, "Закрытие отчётного периода", f"закрыт по {month_title(ym)} включительно")


def reopen_period(user_name: str) -> None:
    old = closed_until()
    db.set_setting("closed_until", "")
    db.audit(user_name, "Открытие отчётного периода", f"было закрыто по {old}")


# ---------- тарифы и проживающие ----------

def tariffs() -> list[dict]:
    return db.q("SELECT * FROM tariffs ORDER BY date_from")


def tariff_on(d: date, evro: bool, tlist: list[dict] | None = None) -> float:
    tlist = tlist if tlist is not None else tariffs()
    cur = None
    for t in tlist:
        if t["date_from"] <= d.isoformat():
            cur = t
    if not cur:
        raise BillingError(f"Нет тарифа на {d:%d.%m.%Y}. Добавьте тариф в разделе «Начисления».")
    return float(cur["t1"] if evro else cur["t0"])


def history_by_client(conn=None) -> dict[int, list[tuple[str, int]]]:
    rows = (conn.execute if conn else lambda s: db.q(s))(
        "SELECT client_id, change_date, new_value FROM residents_history ORDER BY client_id, change_date, id")
    out: dict[int, list] = {}
    for r in rows:
        out.setdefault(r["client_id"], []).append((r["change_date"][:10], int(r["new_value"])))
    return out


def residents_on(hist: list[tuple[str, int]] | None, d: date, default: int) -> int:
    """Сколько проживало на дату d. Нет истории — текущее значение абонента; дата раньше первой
    записи истории — 0 (в Municipal Service первая запись всегда «с 0 на N»)."""
    if not hist:
        return default
    val = 0
    for cd, v in hist:
        if cd <= d.isoformat():
            val = v
    return val


def segments(hist, ym: str, default: int) -> list[tuple[date, date, int]]:
    """Отрезки месяца с постоянным числом проживающих: [(с, по включительно, сколько)]."""
    start, end = month_bounds(ym)
    cuts = sorted({date.fromisoformat(cd) for cd, _ in (hist or []) if start < date.fromisoformat(cd) <= end})
    out, cur = [], start
    for c in cuts + [end + timedelta(days=1)]:
        if c > cur:
            out.append((cur, c - timedelta(days=1), residents_on(hist, cur, default)))
        cur = c
    return out


def sync_current_residents(conn):
    """clients.residents = число проживающих на сегодня по истории изменений."""
    today = date.today().isoformat()
    conn.execute("""UPDATE clients SET residents = (
        SELECT h.new_value FROM residents_history h WHERE h.client_id=clients.id AND h.change_date<=?
        ORDER BY h.change_date DESC, h.id DESC LIMIT 1)
        WHERE EXISTS (SELECT 1 FROM residents_history h WHERE h.client_id=clients.id AND h.change_date<=?)""",
                 (today, today))


def compute_month(client: dict, hist, ym: str, tlist, evro: bool) -> list[dict]:
    """Какие начисления положены абоненту за месяц (без записи в базу)."""
    start, end = month_bounds(ym)
    days = (end - start).days + 1
    out = []
    for a, b, res in segments(hist, ym, client["residents"] or 0):
        if res <= 0:
            continue
        t = tariff_on(a, evro, tlist)
        part = (b - a).days + 1
        amount = round(res * t * part / days, 2)
        if amount:
            out.append({"amount": amount, "residents": res, "tariff": t, "days_from": a.isoformat(),
                        "days_to": b.isoformat(),
                        "comment": f"{res} чел × {t:.0f} ₸" + ("" if part == days else
                                                               f", {a:%d.%m}–{b:%d.%m} ({part} дн.)")})
    return out


# ---------- ежемесячное начисление ----------

def month_status(limit: int = 24) -> list[dict]:
    return db.q("""SELECT month, COUNT(DISTINCT client_id) clients,
                   SUM(CASE WHEN kind='charge' THEN amount ELSE 0 END) charged,
                   SUM(CASE WHEN kind='recalc' THEN amount ELSE 0 END) recalc,
                   MAX(CASE WHEN kind='charge' THEN source END) source,
                   MAX(CASE WHEN kind='charge' THEN created_at END) created_at
                   FROM charges GROUP BY month ORDER BY month DESC LIMIT ?""", (limit,))


def next_month_to_charge() -> str:
    last = db.q1("SELECT MAX(month) m FROM charges WHERE kind='charge'")
    if last and last["m"]:
        return next_month(last["m"])
    return date.today().strftime("%Y-%m")


def run_month(ym: str, user_name: str, preview: bool = False) -> dict:
    """Начисление за месяц всем абонентам. preview=True — только посчитать, ничего не записывать."""
    if db.q1("SELECT 1 FROM charges WHERE month=? AND kind='charge' LIMIT 1", (ym,)):
        raise BillingError(f"За {month_title(ym)} начисление уже сделано. Чтобы пересчитать, сначала отмените его.")
    check_open(ym, "Начисление")
    tlist = tariffs()
    hist = history_by_client()
    clients = db.q("""SELECT c.id, c.residents, COALESCE(h.evro, 0) evro, COALESCE(h.closed, 0) closed
                      FROM clients c LEFT JOIN houses h ON h.id=c.house_id""")
    rows, total, n = [], 0.0, 0
    for c in clients:
        if c["closed"]:
            continue
        items = compute_month(c, hist.get(c["id"]), ym, tlist, bool(c["evro"]))
        for it in items:
            rows.append((c["id"], it))
            total += it["amount"]
        n += bool(items)
    result = {"month": ym, "title": month_title(ym), "clients": n, "rows": len(rows), "total": round(total, 2)}
    if preview:
        return result
    batch = f"charge-{ym}-{uuid.uuid4().hex[:6]}"
    now = db.now()
    with db.tx() as conn:
        conn.executemany("""INSERT INTO charges(client_id, month, op_date, kind, amount, residents, tariff, days_from,
                            days_to, comment, source, batch, user_name, created_at)
                            VALUES(?,?,?,'charge',?,?,?,?,?,?,'app',?,?,?)""",
                         [(cid, ym, f"{ym}-01", it["amount"], it["residents"], it["tariff"], it["days_from"],
                           it["days_to"], it["comment"], batch, user_name, now) for cid, it in rows])
        services.refresh_stats(None, conn)
    db.audit(user_name, "Начисление за месяц", f"{month_title(ym)}: {n} абонентов, {total:.2f} ₸")
    return result


def cancel_month(ym: str, user_name: str) -> int:
    """Отмена начисления месяца, сделанного в этой программе (перенесённые из Municipal Service не трогаются)."""
    check_open(ym, "Отмена начисления")
    with db.tx() as conn:
        n = conn.execute("DELETE FROM charges WHERE month=? AND kind='charge' AND source='app'", (ym,)).rowcount
        services.refresh_stats(None, conn)
    db.audit(user_name, "Отмена начисления за месяц", f"{month_title(ym)}: удалено {n} строк")
    return n


# ---------- перерасчёты ----------

def add_recalc(client_id: int, ym: str, amount: float, comment: str, user_name: str, batch: str = "", conn=None) -> None:
    def run(c):
        c.execute("""INSERT INTO charges(client_id, month, op_date, kind, amount, comment, source, batch, user_name,
                     created_at) VALUES(?,?,?,'recalc',?,?,'app',?,?,?)""",
                  (client_id, ym, date.today().isoformat(), round(amount, 2), comment, batch, user_name, db.now()))
    if conn is not None:
        run(conn)
    else:
        with db.tx() as c:
            run(c)
            services.refresh_stats([client_id], c)


def net_charged(conn, client_id: int, ym: str) -> float:
    r = conn.execute("""SELECT COALESCE(SUM(CASE WHEN kind='charge' THEN amount ELSE -amount END), 0) s
                        FROM charges WHERE client_id=? AND month=?""", (client_id, ym)).fetchone()
    return float(r[0] or 0)


def house_recalc(house_id: int, ym: str, client_ids: list[int] | None, comment: str, user_name: str) -> dict:
    """Снять начисления за месяц по дому (всем или выбранным квартирам) — перерасчётом на остаток начисленного."""
    batch = f"house-recalc-{ym}-{uuid.uuid4().hex[:6]}"
    done, total, touched = 0, 0.0, []
    with db.tx() as conn:
        ids = [r["id"] for r in conn.execute("SELECT id FROM clients WHERE house_id=?", (house_id,))]
        if client_ids:
            ids = [i for i in ids if i in set(client_ids)]
        for cid in ids:
            left = net_charged(conn, cid, ym)
            if abs(left) < 0.005:
                continue
            add_recalc(cid, ym, left, comment or f"Снятие начисления за {month_title(ym)} по дому", user_name,
                       batch, conn)
            done += 1
            total += left
            touched.append(cid)
        services.refresh_stats(touched, conn)
    db.audit(user_name, "Перерасчёт по дому", f"дом #{house_id}, {month_title(ym)}: {done} абонентов, {total:.2f} ₸")
    return {"clients": done, "total": round(total, 2), "batch": batch}


def undo_batch(batch: str, user_name: str) -> int:
    first = db.q1("SELECT MIN(op_date) d FROM charges WHERE batch=?", (batch,))
    check_open(first["d"] if first else "", "Отмена операции")
    with db.tx() as conn:
        ids = [r[0] for r in conn.execute("SELECT DISTINCT client_id FROM charges WHERE batch=? AND source='app'", (batch,))]
        n = conn.execute("DELETE FROM charges WHERE batch=? AND source='app'", (batch,)).rowcount
        services.refresh_stats(ids, conn)
    db.audit(user_name, "Отмена операции", f"{batch}: {n} строк")
    return n


# ---------- изменение числа проживающих ----------

def change_residents(client_id: int, new_value: int, change_date: str, comment: str, user_name: str,
                     auto_recalc: bool = True) -> dict:
    """Новое число проживающих с даты. Если дата в уже начисленном месяце — пересчитывает эти месяцы."""
    if new_value < 0 or new_value > 50:
        raise BillingError("Неверное число проживающих")
    d = date.fromisoformat(change_date)
    c = db.q1("""SELECT c.id, c.residents, COALESCE(h.evro,0) evro FROM clients c LEFT JOIN houses h ON h.id=c.house_id
                 WHERE c.id=?""", (client_id,))
    if not c:
        raise BillingError("Абонент не найден")
    hist = history_by_client().get(client_id)
    old = residents_on(hist, d, c["residents"] or 0) if hist else (c["residents"] or 0)
    recalcs = []
    with db.tx() as conn:
        if not hist:
            # первая запись истории: фиксируем, сколько было до этого
            conn.execute("""INSERT INTO residents_history(client_id, change_date, old_value, new_value, comment, user_name,
                            created_at) VALUES(?,?,?,?,?,?,?)""",
                         (client_id, "2000-01-01", None, c["residents"] or 0, "начальное значение", user_name, db.now()))
        conn.execute("""INSERT INTO residents_history(client_id, change_date, old_value, new_value, comment, user_name,
                        created_at) VALUES(?,?,?,?,?,?,?)""",
                     (client_id, change_date, old, new_value, comment, user_name, db.now()))
        sync_current_residents(conn)
        if auto_recalc:
            # уже начисленные месяцы начиная с месяца изменения
            months = [r[0] for r in conn.execute("""SELECT DISTINCT month FROM charges WHERE client_id=? AND kind='charge'
                                                     AND month>=? ORDER BY month""", (client_id, change_date[:7]))]
            new_hist = history_by_client(conn).get(client_id)
            tlist = [dict(r) for r in conn.execute("SELECT * FROM tariffs ORDER BY date_from")]
            for ym in months:
                should = sum(i["amount"] for i in compute_month(dict(c), new_hist, ym, tlist, bool(c["evro"])))
                fact = net_charged(conn, client_id, ym)
                delta = round(fact - should, 2)
                if abs(delta) >= 0.01:
                    add_recalc(client_id, ym, delta,
                               f"Изменение проживающих с {d:%d.%m.%Y}: {old} → {new_value}"
                               + (f" ({comment})" if comment else ""), user_name, f"residents-{client_id}", conn)
                    recalcs.append({"month": ym, "amount": delta})
        services.refresh_stats([client_id], conn)
    db.audit(user_name, "Изменение проживающих", f"абонент #{client_id}: {old} → {new_value} с {change_date}")
    return {"old": old, "new": new_value, "recalcs": recalcs}


# ---------- остатки и выписка ----------

def _debt_base(c: dict) -> tuple[float, str | None]:
    return float(c.get("debt_start") or 0), c.get("debt_date")


def balance_before(client_id: int, d: str) -> float:
    """Долг на начало дня d (YYYY-MM-DD)."""
    c = db.q1("SELECT debt_start, debt_date FROM clients WHERE id=?", (client_id,))
    base, bd = _debt_base(c)
    lo = bd or "0000-00-00"
    if bd and d <= bd:
        return base               # до даты сверки движения не знаем
    ch = db.q1("""SELECT COALESCE(SUM(CASE WHEN kind='charge' THEN amount ELSE -amount END),0) s FROM charges
                  WHERE client_id=? AND op_date>? AND op_date<?""", (client_id, lo, d))["s"]
    pa = db.q1("""SELECT COALESCE(SUM(amount),0) s FROM payments WHERE client_id=? AND status='matched'
                  AND pay_date>? AND pay_date<?""", (client_id, lo, d))["s"]
    return round(base + ch - pa, 2)


def statement(client_id: int, date_from: str, date_to: str) -> dict:
    """Выписка лицевого счёта: долг на начало, помесячно начислено / перерасчёт / оплачено (с источником), долг на конец."""
    c = db.q1("SELECT * FROM clients WHERE id=?", (client_id,))
    if not c:
        raise BillingError("Абонент не найден")
    if c.get("debt_date") and date_from <= c["debt_date"]:
        date_from = (date.fromisoformat(c["debt_date"]) + timedelta(days=1)).isoformat()
    opening = balance_before(client_id, date_from)
    end_next = (date.fromisoformat(date_to) + timedelta(days=1)).isoformat()
    ops = []
    for g in db.q("""SELECT month, op_date, kind, amount, residents, tariff, comment FROM charges
                     WHERE client_id=? AND op_date>=? AND op_date<? ORDER BY op_date, id""", (client_id, date_from, end_next)):
        ops.append({"date": g["op_date"], "month": g["month"], "type": g["kind"], "amount": g["amount"],
                    "residents": g["residents"], "tariff": g["tariff"], "comment": g["comment"]})
    for p in db.q("""SELECT pay_date, amount, bank, fio, purpose FROM payments WHERE client_id=? AND status='matched'
                     AND pay_date>=? AND pay_date<? ORDER BY pay_date, id""", (client_id, date_from, end_next)):
        ops.append({"date": p["pay_date"], "month": p["pay_date"][:7], "type": "payment", "amount": p["amount"],
                    "comment": p["bank"]})
    order = {"charge": 0, "recalc": 1, "payment": 2}
    ops.sort(key=lambda o: (o["month"], order[o["type"]], o["date"]))
    months: dict[str, dict] = {}
    for o in ops:
        m = months.setdefault(o["month"], {"month": o["month"], "title": month_title(o["month"]), "charged": 0.0,
                                            "recalc": 0.0, "paid": 0.0, "rows": []})
        key = {"charge": "charged", "recalc": "recalc", "payment": "paid"}[o["type"]]
        m[key] = round(m[key] + o["amount"], 2)
        m["rows"].append(o)
    charged = sum(m["charged"] for m in months.values())
    recalc = sum(m["recalc"] for m in months.values())
    paid = sum(m["paid"] for m in months.values())
    hist = history_by_client().get(client_id)
    return {"client": c, "date_from": date_from, "date_to": date_to, "opening": opening,
            "months": list(months.values()), "charged": round(charged, 2), "recalc": round(recalc, 2),
            "paid": round(paid, 2), "closing": round(opening + charged - recalc - paid, 2),
            "residents_end": residents_on(hist, date.fromisoformat(date_to), c["residents"] or 0) if hist
            else c["residents"]}


def month_rows(ym: str, house_id: int | None = None, controller_id: int | None = None,
               client_ids: list[int] | None = None, to_now: bool = False) -> list[dict]:
    """По каждому абоненту за месяц: долг на начало, начислено, перерасчёт, оплачено, долг на конец.
    to_now — как отчёт контролёра в Municipal Service: с 1-го числа месяца по сегодня, долг на конец = текущий."""
    start, end = month_bounds(ym)
    s, e = start.isoformat(), (end + timedelta(days=1)).isoformat()
    if to_now:
        e = "9999-12-31"
    where, params = ["1=1"], []
    if house_id:
        where.append("c.house_id=?"); params.append(house_id)
    if controller_id:
        where.append("h.controller_id=?"); params.append(controller_id)
    if client_ids:
        where.append(f"c.id IN ({','.join('?' * len(client_ids))})"); params += client_ids
    sql = f"""
    SELECT c.id, c.account, c.fio, c.flat, c.residents, c.house_id, c.debt_start, c.debt_date, c.address,
           h.number, h.letter, s.name street, h.evro,
           COALESCE((SELECT SUM(CASE WHEN g.kind='charge' THEN g.amount ELSE -g.amount END) FROM charges g
                     WHERE g.client_id=c.id AND g.op_date < :s AND (c.debt_date IS NULL OR g.op_date > c.debt_date)),0) ch_before,
           COALESCE((SELECT SUM(p.amount) FROM payments p WHERE p.client_id=c.id AND p.status='matched'
                     AND p.pay_date < :s AND (c.debt_date IS NULL OR p.pay_date > c.debt_date)),0) pay_before,
           COALESCE((SELECT SUM(g.amount) FROM charges g WHERE g.client_id=c.id AND g.kind='charge'
                     AND g.op_date >= :s AND g.op_date < :e),0) charged,
           COALESCE((SELECT SUM(g.amount) FROM charges g WHERE g.client_id=c.id AND g.kind='recalc'
                     AND g.op_date >= :s AND g.op_date < :e),0) recalc,
           COALESCE((SELECT SUM(p.amount) FROM payments p WHERE p.client_id=c.id AND p.status='matched'
                     AND p.pay_date >= :s AND p.pay_date < :e),0) paid,
           (SELECT g.residents FROM charges g WHERE g.client_id=c.id AND g.kind='charge' AND g.month=:m
            ORDER BY g.days_to DESC LIMIT 1) res_charged,
           (SELECT g.tariff FROM charges g WHERE g.client_id=c.id AND g.kind='charge' AND g.month=:m
            ORDER BY g.days_to DESC LIMIT 1) tariff_charged
    FROM clients c LEFT JOIN houses h ON h.id=c.house_id LEFT JOIN streets s ON s.id=h.street_id
    WHERE {' AND '.join(where).replace('?', '{}')}"""
    # именованные параметры + позиционные фильтры
    named = {"s": s, "e": e, "m": ym}
    for i, p in enumerate(params):
        named[f"p{i}"] = p
    sql = sql.format(*[f":p{i}" for i in range(len(params))])
    rows = db.q(sql + " ORDER BY s.name, h.number, h.letter, CAST(c.flat AS INTEGER), c.flat, c.account", named)
    for r in rows:
        r["opening"] = round((r["debt_start"] or 0) + r["ch_before"] - r["pay_before"], 2)
        r["closing"] = round(r["opening"] + r["charged"] - r["recalc"] - r["paid"], 2)
    return rows


def house_title(h: dict) -> str:
    letter = f"\"{h['letter']}\"" if h.get("letter") else ""
    return f"{h.get('street') or ''} {h.get('number') or ''}{letter}".strip()


def last_day(ym: str) -> date:
    return month_bounds(ym)[1]


def parse_month(s: str) -> str:
    s = (s or "").strip()[:7]
    try:
        datetime.strptime(s, "%Y-%m")
    except ValueError:
        raise BillingError("Выберите месяц") from None
    return s
