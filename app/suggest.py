"""Подсказки для нераспознанных платежей: кто из абонентов это скорее всего.

Признаки (чем больше совпало, тем выше уверенность):
  • платёж с этим же «неправильным» ЛС раньше уже привязывали вручную к абоненту;
  • этот же плательщик (ФИО из банка) раньше платил за абонента;
  • ЛС отличается от ЛС абонента одной цифрой (опечатка, пропущенная/лишняя цифра, перестановка);
  • ФИО плательщика совпадает с ФИО абонента (полностью или фамилия + инициалы).
"""
import re

from . import db

HIGH, MEDIUM = 90, 45


def _norm_acc(a: str) -> str:
    return re.sub(r"\D", "", str(a or "")).lstrip("0")


def _variants(acc: str) -> dict[str, str]:
    """Все ЛС на расстоянии одной ошибки -> описание ошибки."""
    out = {}
    digits = "0123456789"
    for i in range(len(acc)):
        for d in digits:
            if d != acc[i]:
                out.setdefault(acc[:i] + d + acc[i + 1:], "ЛС отличается одной цифрой")
        out.setdefault(acc[:i] + acc[i + 1:], "в ЛС лишняя цифра")
        if i < len(acc) - 1 and acc[i] != acc[i + 1]:
            out.setdefault(acc[:i] + acc[i + 1] + acc[i] + acc[i + 2:], "в ЛС переставлены две цифры")
    for i in range(len(acc) + 1):
        for d in digits:
            out.setdefault(acc[:i] + d + acc[i:], "в ЛС пропущена цифра")
    out.pop(acc, None)
    return {k.lstrip("0"): v for k, v in out.items() if k.lstrip("0")}


def _words(s: str) -> list[str]:
    return re.findall(r"[а-яa-zәғқңөұүһі]+", str(s or "").lower().replace("ё", "е"))


def fio_match(payer: str, client: str) -> tuple[int, str]:
    """(баллы, причина). Учитывает форматы банков: «ИВАНОВ АЛЕКСЕЙ», «Иванов А.С.», «Алексей И.»."""
    p, c = _words(payer), _words(client)
    if not p or not c:
        return 0, ""
    full_p = [w for w in p if len(w) > 1]
    init_p = [w for w in p if len(w) == 1]
    full_c = [w for w in c if len(w) > 1]
    init_c = [w for w in c if len(w) == 1]
    common = [w for w in full_p if w in full_c]
    if not common:
        return 0, ""
    # инициалы с любой стороны: «Баранова Любовь З.» ↔ «БАРАНОВА Л.»
    rest_c = [w for w in full_c if w not in common]
    rest_p = [w for w in full_p if w not in common]
    by_init = 0
    for w in rest_p:
        i = next((x for x in init_c if w.startswith(x)), None)
        if i:
            init_c.remove(i)
            by_init += 1
        elif rest_c:
            return 0, ""      # у абонента полное имя, и оно другое: «Иванов Петр» ≠ «Иванов Сергей»
        # иначе в базе ФИО сокращено («БАРАНОВА Л.»), отчество плательщика сравнить не с чем
    for i in init_p:
        if not any(r.startswith(i) for r in rest_c):
            return 0, ""
        by_init += 1
    if len(common) >= 2:
        return 45, "ФИО совпадает"
    if by_init:
        return 30, "совпадают фамилия и инициалы"
    return 12, "совпадает фамилия"


# только целыми словами: «им» в «ХИМЕНКО» или «ско» в «ПАРКОВСКОЙ» — часть названия улицы, а не сокращение
_ADDR_NOISE = re.compile(r"(?<![а-яёәіңғүұқөһa-z])(г\.?\s*петропавловск|петропавловск|ско|ул\.?|улица|пр-т|пр\.?|"
                         r"проспект|мкр\.?|д\.|дом|н\.\s*|им\.?)(?![а-яёәіңғүұқөһa-z])", re.I)
_ADDR_RE = re.compile(r"([а-яёәіңғүұқөһa-z][а-яёәіңғүұқөһa-z.\-\s]*?)[\s,]*(\d+)\s*[\"«']?([а-яa-z](?![а-яa-z\d]))?[\"»']?"
                      r"(?:\s*(?:кв\.?|квартира|к\.)\s*|\s*[,\-/.\\]\s*|\s+)+(\d+)", re.I)


# дом с корпусом, как в базе Чистого Петропавловска «ул.Уалиханова 1"4"»: в оплатах пишут «уалиханова 1-/4 кв 12»,
# «1/4, 12», «1"4" кв. 12», «1 корп 4 кв 12» — три числа подряд: дом, корпус, квартира
_ADDR_KORP = re.compile(r"([а-яёәіңғүұқөһa-z][а-яёәіңғүұқөһa-z.\-\s]*?)[\s,]*(\d{1,4})\s*"
                        r"(?:-\s*/|/|-|[\"«']|корп(?:ус)?\.?|к\.)\s*(\d{1,2})\s*[\"»']?"
                        r"(?:\s*(?:кв\.?|квартира)\s*|\s*[,\-/.\\]\s*|\s+)+(\d{1,4})(?!\d)", re.I)


def parse_address(text: str):
    """«победы 3 , 93», «Уалиханова 19.260», «жамбыла 298"А" кв 22», «уалиханова 1-/4 кв 12»
    → (слово улицы, дом, литера/корпус, квартира)."""
    t = (text or "").lower().replace("ё", "е")
    t = re.sub(r"^.*?адрес:\s*", "", t)
    t = _ADDR_NOISE.sub(" ", t)
    for m in _ADDR_KORP.finditer(t):
        words = re.findall(r"[а-яәіңғүұқөһa-z]{4,}", m[1])
        if words:
            return max(words, key=len), m[2], m[3], m[4]
    best = None
    for m in _ADDR_RE.finditer(t):
        words = [w for w in re.findall(r"[а-яәіңғүұқөһa-z]{4,}", m[1])]
        if words:
            best = (max(words, key=len), m[2], (m[3] or "").upper(), m[4])
    return best


def _street_score(word: str, street: str) -> float:
    import difflib
    best = 0.0
    for w in re.findall(r"[а-яёәіңғүұқөһa-z]{3,}", street.lower().replace("ё", "е")):
        if w.startswith(word[:5]) or word.startswith(w[:5]):
            best = max(best, 0.9)
        best = max(best, difflib.SequenceMatcher(None, word, w).ratio())
    return best


class Context:
    """Загружается один раз на список платежей — чтобы не читать базу абонентов для каждой строки."""

    def __init__(self):
        self.by_acc = {}
        for r in db.q("SELECT id, account, fio, address, debt FROM clients"):
            self.by_acc.setdefault(_norm_acc(r["account"]), r)
        self.by_id = {r["id"]: r for r in self.by_acc.values()}
        self.fio_cache: dict[str, list] = {}
        self._streets = None

    def by_address(self, word, house, letter, flat) -> list[dict]:
        """Абоненты по адресу: улица (с учётом опечаток), дом, литера, квартира."""
        if self._streets is None:
            self._streets = db.q("SELECT id, name FROM streets")
        sids = [s["id"] for s in self._streets if _street_score(word, s["name"]) >= 0.75]
        if not sids:
            return []
        marks = ",".join("?" * len(sids))
        rows = db.q(f"""SELECT c.id, c.account, c.fio, c.address, c.debt, h.letter FROM clients c
                        JOIN houses h ON h.id=c.house_id
                        WHERE h.street_id IN ({marks}) AND h.number=? AND c.flat=?""", (*sids, house, flat))
        exact = [r for r in rows if (r["letter"] or "").upper() == letter]
        return exact or rows

    def namesakes(self, key: str) -> list:
        if key not in self.fio_cache:
            self.fio_cache[key] = db.q("SELECT id, fio FROM clients WHERE search LIKE ? LIMIT 300", (f"%{key}%",))
        return self.fio_cache[key]

    def client(self, cid):
        if cid not in self.by_id:
            r = db.q1("SELECT id, account, fio, address, debt FROM clients WHERE id=?", (cid,))
            if r:
                self.by_id[cid] = r
        return self.by_id.get(cid)


def suggest(p: dict, ctx: Context | None = None, limit: int = 5) -> list[dict]:
    ctx = ctx or Context()
    cand: dict[int, dict] = {}

    def add(cid, score, reason):
        if not cid or not ctx.client(cid):
            return
        c = cand.setdefault(cid, {"score": 0, "reasons": []})
        if reason not in c["reasons"]:
            c["score"] += score
            c["reasons"].append(reason)

    acc = _norm_acc(p.get("account"))
    fio = (p.get("fio") or "").strip()

    # 1. история: этот же ЛС уже привязывали вручную
    if p.get("account"):
        for r in db.q("""SELECT client_id, COUNT(*) n FROM payments WHERE account=? AND status='matched'
                         AND client_id IS NOT NULL AND id<>? GROUP BY client_id ORDER BY n DESC LIMIT 3""",
                      (p["account"], p.get("id") or 0)):
            add(r["client_id"], 100, f"платёж с этим ЛС уже привязывали к этому абоненту ({r['n']} раз)")
    # 2. история: этот же плательщик платил за абонента
    if fio:
        for r in db.q("""SELECT client_id, COUNT(*) n FROM payments WHERE fio=? AND status='matched'
                         AND client_id IS NOT NULL AND id<>? GROUP BY client_id ORDER BY n DESC LIMIT 3""",
                      (fio, p.get("id") or 0)):
            add(r["client_id"], 60, f"этот плательщик раньше платил за этого абонента ({r['n']} раз)")
    # 3. ЛС с одной ошибкой
    if len(acc) >= 4:
        for v, why in _variants(acc).items():
            c = ctx.by_acc.get(v)
            if c:
                add(c["id"], 50, f"{why}: {p['account']} → {c['account']}")
    # 3б. адрес из назначения платежа (Казпочта, Halyk: «победы 3 , 93»)
    addr = parse_address(p.get("purpose") or "")
    if addr:
        found = ctx.by_address(*addr)
        for r in found[:3]:
            ctx.by_id.setdefault(r["id"], r)
            add(r["id"], 55 if len(found) == 1 else 35, f"совпадает адрес: дом {addr[1]}{addr[2]}, кв. {addr[3]}")

    # 4. совпадение ФИО
    words = [w for w in _words(fio) if len(w) > 2]
    if words:
        key = max(words, key=len)
        rows = ctx.namesakes(key)
        scored = [(fio_match(fio, r["fio"]), r["id"]) for r in rows]
        scored = [(s, cid) for s, cid in scored if s[0]]
        strong = [x for x in scored if x[0][0] >= 30]
        for (score, why), cid in scored:
            # одна фамилия без имени — только если однофамильцев мало
            if score >= 30 or len(scored) <= 3:
                add(cid, score if len(strong) <= 3 else score // 2, why)

    # два независимых признака сразу (ЛС почти совпал И ФИО совпало) — это уже уверенность
    for v in cand.values():
        acc_hit = any(r.startswith(("ЛС отличается", "в ЛС", "совпадает адрес")) for r in v["reasons"])
        fio_hit = any(r in ("ФИО совпадает", "совпадают фамилия и инициалы") for r in v["reasons"])
        if acc_hit and fio_hit:
            v["score"] += 15

    out = []
    for cid, v in cand.items():
        c = ctx.client(cid)
        level = "high" if v["score"] >= HIGH else "medium" if v["score"] >= MEDIUM else "low"
        out.append({"client_id": cid, "account": c["account"], "fio": c["fio"], "address": c["address"],
                    "debt": c["debt"], "score": v["score"], "level": level, "reasons": v["reasons"]})
    out.sort(key=lambda x: -x["score"])
    # если два кандидата одинаково сильные — это не «уверенно»
    if len(out) > 1 and out[0]["level"] == "high" and out[1]["score"] >= out[0]["score"] - 20:
        out[0]["level"] = "medium"
    return out[:limit]
