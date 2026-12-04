"""Сверка с Municipal Service по выгрузке «Отчёт по абонентам контроллера» (Excel).

В отчёте Municipal Service на каждого абонента: код (ЛС), ФИО, квартира, начислено, перерасчёт, оплачено,
«Дебет на начало» и «Дебет текущий» — долг на момент формирования отчёта. Сравниваем «Дебет текущий» с текущим
долгом в программе и для каждого расхождения ищем вероятную причину по операциям после переноса базы.
"""
import re
from . import db, parser

MONTHS = {"январ": 1, "феврал": 2, "март": 3, "апрел": 4, "ма": 5, "июн": 6, "июл": 7, "август": 8,
          "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12}


class CompareError(Exception):
    pass


def _num(v):
    a = parser.to_amount(v)
    return 0.0 if a is None else a


def _report_date(rows) -> str:
    """«Дата формирования: 14 октября 2026» → 2026-10-14."""
    for r in rows[:10]:
        for v in r:
            t = parser.norm(v)
            m = re.search(r"формирования[:\s]*(\d{1,2})\s+([а-я]+)\s+(\d{4})", t)
            if m:
                mon = next((n for k, n in MONTHS.items() if m[2].startswith(k)), None)
                if mon:
                    return f"{m[3]}-{mon:02d}-{int(m[1]):02d}"
            m = re.search(r"формирования[:\s]*(\d{2})\.(\d{2})\.(\d{4})", t)
            if m:
                return f"{m[3]}-{m[2]}-{m[1]}"
    return ""


def parse_ms_report(path: str) -> dict:
    rows = parser.read_rows(path)
    head, cols = None, {}
    out = []
    for r in rows:
        cells = [parser.norm(v) for v in r]
        if any("код абонента" in c for c in cells) and any("дебет текущ" in c or "долг" in c for c in cells):
            cols = {}
            for j, c in enumerate(cells):
                if "код абонента" in c:
                    cols["account"] = j
                elif c.startswith("фио"):
                    cols["fio"] = j
                elif c.startswith("кв"):
                    cols["flat"] = j
                elif "начис" in c:
                    cols["charged"] = j
                elif "перерас" in c:
                    cols["recalc"] = j
                elif "оплач" in c:
                    cols["paid"] = j
                elif "на начало" in c:
                    cols["opening"] = j
                elif "текущ" in c or ("долг" in c and "конец" in c):
                    cols["debt"] = j
            head = cols
            continue
        if not head or "account" not in head or "debt" not in head:
            continue
        acc = parser.clean_account(r[head["account"]] if head["account"] < len(r) else None)
        if not acc or not acc.isdigit():
            continue
        g = lambda k: r[head[k]] if k in head and head[k] < len(r) else None  # noqa: E731
        out.append({"account": acc, "fio": str(g("fio") or "").strip(), "flat": parser.clean_account(g("flat")),
                    "ms_debt": round(_num(g("debt")), 2), "ms_paid": round(_num(g("paid")), 2),
                    "ms_charged": round(_num(g("charged")), 2)})
    if not out:
        raise CompareError("В файле не найден отчёт Municipal Service: нужен «Отчёт по абонентам контроллера» "
                           "с колонками «Код абонента» и «Дебет текущий».")
    return {"rows": out, "report_date": _report_date(rows)}


def compare(path: str) -> dict:
    rep = parse_ms_report(path)
    rd = rep["report_date"]
    # граница переноса: последняя операция, перенесённая из Municipal Service
    r = db.q1("SELECT MAX(pay_date) d FROM payments WHERE row_hash LIKE 'ms:%'")
    cut = (r["d"] if r else "") or ""
    clients = {r["account"]: r for r in db.q("SELECT id, account, fio, address, debt FROM clients")}
    same, diffs, missing = 0, [], []
    for m in rep["rows"]:
        c = clients.get(m["account"])
        if not c:
            missing.append(m)
            continue
        diff = round(m["ms_debt"] - (c["debt"] or 0), 2)
        if abs(diff) < 1:          # копейки округления не считаем
            same += 1
            continue
        diffs.append(_explain(c, m, diff, cut, rd))
    diffs.sort(key=lambda x: -abs(x["diff"]))
    return {"report_date": rd, "cut": cut, "total": len(rep["rows"]), "same": same, "diffs": diffs,
            "missing": missing[:200], "missing_count": len(missing),
            "sum_ms": round(sum(r["ms_debt"] for r in rep["rows"]), 2),
            "sum_app": round(sum((clients[r["account"]]["debt"] or 0) for r in rep["rows"] if r["account"] in clients), 2)}


def _late(cid, rd: str, amt: float) -> bool:
    """Разницу покрывают платежи, внесённые позже даты формирования отчёта (из любого источника)."""
    late = [p["amount"] for p in db.q("""SELECT amount FROM payments WHERE client_id=? AND status='matched'
                                         AND pay_date>=?""", (cid, rd))]
    return bool(late) and (any(abs(a - amt) < 1 for a in late) or abs(sum(late) - amt) < 1)


def _explain(c, m, diff, cut, rd) -> dict:
    """Вероятная причина расхождения. diff = долг в MS − долг в программе."""
    cid = c["id"]
    after = cut or "0000-00-00"
    pays = db.q("""SELECT pay_date, amount, bank FROM payments WHERE client_id=? AND status='matched'
                   AND row_hash NOT LIKE 'ms:%' AND pay_date>=? ORDER BY pay_date""", (cid, after))
    ch = db.q("""SELECT month, kind, amount FROM charges WHERE client_id=? AND source='app' ORDER BY op_date""", (cid,))
    reason = ""
    amt = abs(diff)
    paid_new = round(sum(p["amount"] for p in pays), 2)
    if diff > 0:
        # в программе долг меньше: есть оплата/перерасчёт, которых нет в Municipal Service
        dup = db.q("""SELECT p.amount FROM payments p WHERE p.client_id=? AND p.row_hash NOT LIKE 'ms:%'
                      AND p.row_hash NOT LIKE 'cash:%' AND p.pay_date<=? AND EXISTS(SELECT 1 FROM payments m
                      WHERE m.client_id=p.client_id AND m.row_hash LIKE 'ms:%' AND m.pay_date=p.pay_date
                      AND abs(m.amount-p.amount)<0.01)""", (cid, cut or "0000-00-00"))
        if dup:
            reason = "Платёж учтён дважды: он уже был в Municipal Service и пришёл ещё раз реестром банка " \
                     "— нажмите «Убрать двойные платежи»"
            rest = round(amt - sum(x["amount"] for x in dup), 2)
            if rest >= 1:
                reason += f". Остальные {rest:,.0f} ₸ — ".replace(",", " ") + (
                    "оплата в день формирования отчёта или позже" if rd and _late(cid, rd, rest) else "проверьте выписку абонента")
        elif rd and _late(cid, rd, amt):
            reason = "Оплата пришла в день формирования отчёта Municipal Service или позже — сформируйте отчёт заново"
        elif pays and (abs(paid_new - amt) < 1 or any(abs(p["amount"] - amt) < 1 for p in pays)):
            reason = "Оплата есть в программе (пришла от банка), но в Municipal Service не внесена"
        elif any(x["kind"] == "recalc" and abs(x["amount"] - amt) < 1 for x in ch):
            reason = "Перерасчёт сделан в программе, в Municipal Service его нет"
    else:
        # в программе долг больше: в Municipal Service что-то внесено, а в программе нет
        r = db.q1("""SELECT COUNT(*) n FROM payments WHERE status='unmatched' AND abs(amount-?)<1""", (amt,))
        unm = r["n"] if r else 0
        if any(x["kind"] == "charge" and abs(x["amount"] - amt) < 1 for x in ch):
            reason = "Начисление сделано в программе, в Municipal Service его нет (или за другой месяц)"
        elif unm:
            reason = f"Похоже на нераспознанный платёж на {amt:,.0f} ₸ — проверьте «Нераспознанные»".replace(",", " ")
        else:
            reason = "В Municipal Service внесена оплата или перерасчёт, которых нет в программе (наличные, реестр не загружен?)"
    return {"account": c["account"], "fio": c["fio"], "address": c["address"], "ms_debt": m["ms_debt"],
            "app_debt": round(c["debt"] or 0, 2), "diff": diff, "reason": reason or "Причину определить не удалось — откройте выписку абонента",
            "new_payments": [{"date": p["pay_date"], "amount": p["amount"], "bank": p["bank"]} for p in pays[-5:]]}


DUP_SQL = """SELECT p.id, p.client_id, p.import_id, p.pay_date, p.amount, p.bank, cl.account, cl.fio
             FROM payments p JOIN clients cl ON cl.id=p.client_id
             WHERE p.row_hash NOT LIKE 'ms:%' AND p.row_hash NOT LIKE 'cash:%'
             AND p.pay_date<=? AND p.pay_date>=date(?, '-60 day')
             AND EXISTS(SELECT 1 FROM payments m WHERE m.client_id=p.client_id AND m.row_hash LIKE 'ms:%'
                        AND m.pay_date=p.pay_date AND abs(m.amount-p.amount)<0.01)
             ORDER BY p.client_id, p.pay_date, p.amount, p.id"""


def ms_duplicates() -> list[dict]:
    """Платежи из реестров банков, которые уже были перенесены из Municipal Service (учтены дважды).

    Для каждого абонента/даты/суммы лишними считаются только столько строк банка, сколько таких же платежей
    есть в MS: если человек реально заплатил дважды, а в MS — один раз, второй платёж останется.
    """
    r = db.q1("SELECT MAX(pay_date) d FROM payments WHERE row_hash LIKE 'ms:%'")
    cut = (r["d"] if r else "") or ""
    if not cut:
        return []
    ms = {}
    for x in db.q("""SELECT client_id, pay_date, round(amount,2) a, COUNT(*) n FROM payments
                     WHERE row_hash LIKE 'ms:%' AND pay_date>=date(?, '-60 day') GROUP BY 1,2,3""", (cut,)):
        ms[(x["client_id"], x["pay_date"], x["a"])] = x["n"]
    out, used = [], {}
    for p in db.q(DUP_SQL, (cut, cut)):
        k = (p["client_id"], p["pay_date"], round(p["amount"], 2))
        if used.get(k, 0) < ms.get(k, 0):
            used[k] = used.get(k, 0) + 1
            out.append(dict(p))
    return out


def remove_ms_duplicates() -> dict:
    from . import services
    dups = ms_duplicates()
    if not dups:
        return {"removed": 0, "sum": 0.0}
    ids = [d["id"] for d in dups]
    with db.tx() as c:
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            c.execute(f"DELETE FROM payments WHERE id IN ({','.join('?' * len(part))})", part)
        # в журнале загрузок эти строки теперь считаются повторами, а не добавленными
        per: dict = {}
        for d in dups:
            a = per.setdefault(d["import_id"], [0, 0.0])
            a[0] += 1
            a[1] += d["amount"]
        for iid, (n, s) in per.items():
            c.execute("""UPDATE imports SET rows_added=max(rows_added-?,0), rows_dup=rows_dup+?,
                         sum_added=round(sum_added-?,2) WHERE id=?""", (n, n, s, iid))
        services.refresh_stats({d["client_id"] for d in dups}, c)
    return {"removed": len(dups), "sum": round(sum(d["amount"] for d in dups), 2)}
