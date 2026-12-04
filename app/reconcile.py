"""Сверка с банком: сумма платежей по реестрам банка ↔ сумма, реально поступившая на расчётный счёт.

Поступления на счёт вносятся вручную или загружаются из выписки по расчётному счёту компании.
Для каждого банка можно указать комиссию (% удерживается банком) и сдвиг: через сколько рабочих
дней банк перечисляет деньги за платежи дня.
"""
import json
import re
from datetime import date, datetime, timedelta

from . import db, parser

BANKS = ["Kaspi", "Halyk", "BCC"]
BANK_WORDS = {"Kaspi": ["kaspi", "каспи"], "Halyk": ["halyk", "халык", "народный"],
              "BCC": ["bcc", "центркредит", "center credit", "центр кредит"]}
TOLERANCE = 1.0          # расхождение до 1 ₸ — это округление


def cfg() -> dict:
    try:
        c = json.loads(db.get_setting("reconcile_cfg") or "{}")
    except ValueError:
        c = {}
    return {b: {"commission": float(c.get(b, {}).get("commission", 0) or 0),
                "shift": int(c.get(b, {}).get("shift", 0) or 0)} for b in BANKS}


def _add_business_days(d: date, n: int) -> date:
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def report(date_from: str, date_to: str) -> dict:
    """Строки «дата поступления × банк»: ожидалось по реестрам и поступило на счёт."""
    conf = cfg()
    # реестры берём с запасом назад, чтобы платежи пятницы попали в поступление понедельника
    start = (datetime.strptime(date_from, "%Y-%m-%d").date() - timedelta(days=10)).isoformat()
    pays = db.q("""SELECT pay_date, bank, COUNT(*) n, SUM(amount) s FROM payments
                   WHERE status<>'ignored' AND pay_date BETWEEN ? AND ? GROUP BY pay_date, bank""", (start, date_to))
    rows: dict[tuple, dict] = {}

    def row(d, bank):
        return rows.setdefault((d, bank), {"date": d, "bank": bank, "registry": 0.0, "n": 0, "days": [],
                                           "expected": 0.0, "received": 0.0, "transfers": []})

    for p in pays:
        bc = conf.get(p["bank"], {"commission": 0, "shift": 0})
        d = _add_business_days(datetime.strptime(p["pay_date"], "%Y-%m-%d").date(), bc["shift"]).isoformat()
        if not (date_from <= d <= date_to):
            continue
        r = row(d, p["bank"])
        r["registry"] += p["s"]
        r["n"] += p["n"]
        r["days"].append(p["pay_date"])
        r["expected"] += p["s"] * (1 - bc["commission"] / 100)
    for t in db.q("SELECT * FROM bank_transfers WHERE pay_date BETWEEN ? AND ? ORDER BY id", (date_from, date_to)):
        r = row(t["pay_date"], t["bank"])
        r["received"] += t["amount"]
        r["transfers"].append(t)

    out = []
    for r in rows.values():
        r["registry"], r["expected"], r["received"] = (round(r["registry"], 2), round(r["expected"], 2),
                                                        round(r["received"], 2))
        r["diff"] = round(r["received"] - r["expected"], 2)
        if not r["transfers"]:
            r["state"] = "no_transfer"
        elif not r["n"]:
            r["state"] = "no_registry"
        elif abs(r["diff"]) <= TOLERANCE:
            r["state"] = "ok"
        else:
            r["state"] = "less" if r["diff"] < 0 else "more"
        out.append(r)
    out.sort(key=lambda r: (r["date"], r["bank"]), reverse=True)
    totals = {}
    for b in sorted({r["bank"] for r in out}):
        rs = [r for r in out if r["bank"] == b]
        totals[b] = {k: round(sum(r[k] for r in rs), 2) for k in ("registry", "expected", "received", "diff")}
    return {"rows": out, "totals": totals, "cfg": conf,
            "problems": sum(1 for r in out if r["state"] in ("less", "more", "no_registry"))}


def detect_bank(text: str) -> str | None:
    t = text.lower()
    for bank, words in BANK_WORDS.items():
        if any(w in t for w in words):
            return bank
    return None


ACCOUNT_FIELDS = {
    "date": ["дата операции", "дата документа", "дата", "date"],
    "credit": ["кредит", "поступление", "приход", "зачислено", "сумма по кредиту", "credit"],
    "debit": ["дебет", "списание", "расход", "debit"],
    "amount": ["сумма", "amount"],
    "payer": ["плательщик", "отправитель", "контрагент", "корреспондент", "наименование"],
    "purpose": ["назначение", "описание", "комментарий"],
}


def import_statement(path: str, user_name: str) -> dict:
    """Выписка по расчётному счёту компании: берём только поступления от Kaspi / Halyk / BCC."""
    rows = parser.read_rows(path)
    hi, m = parser.find_header(rows, ACCOUNT_FIELDS, ("date",))
    if hi < 0 or "date" not in m or not ({"credit", "amount"} & m.keys()):
        raise parser.ParseError("В выписке не найдены колонки «Дата» и «Кредит»/«Сумма».")
    added = dup = skipped = 0
    with db.tx() as c:
        for r in rows[hi + 1:]:
            d, _ = parser.to_date(parser.cell(r, m, "date"))
            amount = parser.to_amount(parser.cell(r, m, "credit" if "credit" in m else "amount"))
            if not d or not amount or amount <= 0:
                continue
            if "credit" not in m and "debit" in m and parser.to_amount(parser.cell(r, m, "debit")):
                continue                                  # это списание, не поступление
            text = " ".join(str(parser.cell(r, m, k) or "") for k in ("payer", "purpose"))
            bank = detect_bank(text)
            if not bank:
                skipped += 1
                continue
            h = f"{d}|{bank}|{amount}|{re.sub(r'\s+', ' ', text)[:120]}"
            try:
                c.execute("""INSERT INTO bank_transfers(pay_date, bank, amount, note, source, row_hash, created_at,
                             user_name) VALUES(?,?,?,?,?,?,?,?)""",
                          (d, bank, amount, text.strip()[:200], "import", h, db.now(), user_name))
                added += 1
            except Exception as e:  # noqa: BLE001
                if "UNIQUE" in str(e):
                    dup += 1
                    continue
                raise
    return {"added": added, "dup": dup, "skipped": skipped}
