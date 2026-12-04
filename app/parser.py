"""Чтение Excel-файлов банков и базы абонентов.

Формат у каждого банка свой, поэтому колонки ищутся по словам в заголовке
(«лицевой счёт», «ФИО», «дата», «сумма»...). Когда будут настоящие выписки
Kaspi / Halyk / BCC, синонимы ниже дополняются под их точные заголовки.
"""
import os
import re
from datetime import date, datetime, timedelta

# Поле -> слова, по которым узнаём колонку (в нижнем регистре, «ё» -> «е»).
PAYMENT_FIELDS = {
    "account": ["лицевой", "л/с", "л.с", "лс", "номер абонента", "код абонента", "абонент №",
                "идентификатор плательщика", "account", "лиц. сч", "лиц.сч"],
    "fio": ["фио", "ф.и.о", "плательщик", "отправитель", "наименование плательщика", "payer",
            "клиент", "абонент"],
    "date": ["дата платежа", "дата оплаты", "дата операции", "дата и время", "дата", "date"],
    "time": ["время"],
    "amount": ["сумма платежа", "сумма оплаты", "сумма", "amount", "к зачислению"],
    "purpose": ["назначение", "комментарий", "примечание", "описание", "purpose", "услуга"],
    "address": ["адрес"],
}

CLIENT_FIELDS = {
    "account": PAYMENT_FIELDS["account"],
    "fio": ["фио", "ф.и.о", "абонент", "наименование", "потребитель", "владелец"],
    "address": ["адрес", "улица"],
    "phone": ["телефон", "тел.", "моб"],
    "residents": ["кол-во проживающих", "проживающих", "жильцов", "кол. чел", "человек"],
    "tariff": ["тариф", "услуга"],
    "debt_start": ["сальдо", "долг", "задолженность", "остаток"],
    "note": ["примечание", "комментарий"],
    "ske_account": ["севказэнерго", "сев.каз", "скэ", "ske", "лс ске", "ск энерго"],
}

CLIENT_FIELD_NAMES = {
    "account": "Лицевой счёт", "fio": "ФИО", "address": "Адрес", "phone": "Телефон",
    "residents": "Кол-во проживающих", "tariff": "Тариф / услуга",
    "debt_start": "Долг (сальдо)", "note": "Примечание", "ske_account": "ЛС СевКазЭнерго",
}

# полное название месяца (в любом падеже) или сокращение отдельным словом: «янв», «окт.» — но не «Марат»
_E = "[ьяеюё]"   # падежные окончания: октябрь, октября, октябре, октябрю
_MONTHS_RE = {f"январ{_E}|янв": 1, f"феврал{_E}|фев": 2, "март[аеу]?|мар": 3, f"апрел{_E}|апр": 4, "ма[йяею]": 5,
              f"июн{_E}|июн": 6, f"июл{_E}|июл": 7, "август[аеу]?|авг": 8, f"сентябр{_E}|сен|сент": 9,
              f"октябр{_E}|окт": 10, f"ноябр{_E}|ноя": 11, f"декабр{_E}|дек": 12}
_MONTH_WORD = re.compile(r"(?<![а-я])(" + "|".join(f"(?:{k})" for k in _MONTHS_RE) + r")(?![а-я])\.?\s*(\d{4}|\d{2})?(?!\d)",
                         re.I)
_MONTH_NUM = re.compile(r"(?<![\d.])(0?[1-9]|1[0-2])[./](20\d{2})(?![\d.])|(?<!\d)(20\d{2})-(0[1-9]|1[0-2])(?![\d-])")


def detect_period(purpose: str, pay_date: str) -> str:
    """Месяц, ЗА который оплата, из назначения платежа: «за октябрь», «окт 2026», «10.2026» -> «2026-10».
    Пустая строка — если месяц не указан (тогда платёж считается за месяц оплаты)."""
    text = str(purpose or "").lower().replace("ё", "е")
    if not text or not pay_date:
        return ""
    py, pm = int(pay_date[:4]), int(pay_date[5:7])
    m = _MONTH_NUM.search(text)
    if m:
        month, year = (int(m[1]), int(m[2])) if m[1] else (int(m[4]), int(m[3]))
        return f"{year}-{month:02d}"
    m = _MONTH_WORD.search(text)
    if not m:
        return ""
    month = next(v for k, v in _MONTHS_RE.items() if re.fullmatch(k, m[1], re.I))
    if m[2]:
        year = int(m[2]) + (2000 if len(m[2]) == 2 else 0)
    else:
        # год не указан: ближайший к дате оплаты (от 11 месяцев назад до месяца вперёд — предоплата)
        year = py if month <= pm + 1 else py - 1
        if pm == 12 and month == 1:
            year = py + 1
    return f"{year}-{month:02d}"


ACCOUNT_IN_TEXT = re.compile(r"(?:л\s*/\s*с|л\.?\s*с\.?|лиц\.?\s*сч[её]т\w*|лс)\s*[:№#]?\s*(\d{4,15})", re.I)
SKIP_ROW = re.compile(r"^\s*(итого|всего|total|итог)", re.I)


class ParseError(Exception):
    pass


class SkipFile(ParseError):
    """Файл не с оплатами жителей (сводка, дубликат, выписка по расчётному счёту) — пропускается без ошибки."""


def _skip_reason(path: str, rows: list[list]) -> str | None:
    head = " | ".join(norm(v) for r in rows[:15] for v in r if v not in (None, ""))
    name = os.path.basename(path).lower()
    # Halyk Homebank (код платежа 9002809): те же оплаты, что в реестре PETROPAVL…7z — сверено по 4 дням
    if "zformnew" in name or ("zformnew" in head and "код платежа" in head):
        return ("Дубликат: те же оплаты Halyk приходят в реестре PETROPAVL… (архив .7z). "
                "Чтобы не посчитать их дважды, этот файл не загружается.")
    # выписка по расчётному счёту компании: общие переводы от банков и организаций, лицевых счетов нет
    if ("входящее сальдо" in head or "движения по счету" in head or "есепшот" in head) and "дебет" in head:
        return ("Выписка по расчётному счёту компании — общие поступления от банков и организаций, "
                "а не оплаты жителей. Оплаты жителей загружаются из реестров банков.")
    # Kaspi «для организаций»: платят ИП и фирмы по ИИН/БИН, лицевых счетов нет (в Municipal Service юрлиц не было)
    if "иин/бин организации" in head or "для организаций" in head or "для орг" in head:
        return ("Оплаты организаций (ИП, фирмы) через Kaspi — по ИИН/БИН, без лицевых счетов жителей. "
                "В программе абонентов-организаций нет, эти оплаты учитываются в 1С.")
    # дневная сводка Kaspi: только «Общая сумма / Комиссия / Сумма к перечислению / Количество»
    if "сумма к перечислению" in head and len(rows) <= 10 and not re.search(r"\d{2}[./]\d{2}[./]\d{2,4}", head):
        return "Сводка за день (только итоги, без платежей). Сами оплаты — в реестре этого банка."
    return None


def norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().lower().replace("ё", "е")


# ---------- чтение файла в список строк ----------

def human_error(e: Exception) -> str:
    """Техническая ошибка чтения → понятная фраза для бухгалтера."""
    if isinstance(e, ParseError):
        return str(e)
    t = str(e).lower()
    if "zip" in t or "not supported" in t or "unsupported format" in t or "expected bof" in t or "corrupt" in t:
        return "Файл повреждён или это не таблица Excel. Откройте его в Excel и сохраните заново, либо попросите банк прислать ещё раз."
    if "password" in t or "encrypt" in t:
        return "Файл защищён паролем. Откройте его в Excel, снимите пароль и загрузите снова."
    if isinstance(e, (OSError, PermissionError)):
        return "Файл не открывается (занят другой программой или нет доступа). Закройте его в Excel и попробуйте снова."
    return f"Не удалось прочитать файл ({e}). Пришлите его разработчику."


def _real_ext(path: str, ext: str) -> str:
    """Формат по содержимому, а не по имени: «файл.xlsx» бывает старым .xls (так сохраняют выписки)."""
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return ext
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return ".xls"
    if head.startswith(b"PK"):
        return ".xlsx"
    if head.startswith(b"%PDF"):
        return ".pdf"
    # «файл.xlsx», который на деле XML-таблица Excel 2003 или HTML (так выгружает Halyk Homebank)
    if head.lstrip(b"\xef\xbb\xbf \r\n\t").lower().startswith((b"<?xml", b"<html", b"<table", b"<!doc")):
        return ".xls"
    return ext


_SIMPLE_FORMULA = re.compile(r'^=\s*(?:"([^"]*)"|(-?\d+(?:\.\d+)?))\s*$')


def _fill_formulas(path: str, sheet: int, rows: list[list]) -> list[list]:
    """Aplat пишет лицевой счёт формулой ="201057" без сохранённого значения — Excel вычисляет её при открытии,
    а в файле ячейка пустая. Такие простые формулы (строка или число) вычисляем сами."""
    if not any(v is None for r in rows for v in r):
        return rows
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=False)
    try:
        ws = wb.worksheets[sheet]
        ws.reset_dimensions()
        for i, frow in enumerate(ws.iter_rows(values_only=True)):
            if i >= len(rows):
                break
            for j, f in enumerate(frow):
                if j < len(rows[i]) and rows[i][j] is None and isinstance(f, str):
                    m = _SIMPLE_FORMULA.match(f)
                    if m:
                        rows[i][j] = m[1] if m[1] is not None else m[2]
    finally:
        wb.close()
    return rows


def read_rows(path: str) -> list[list]:
    ext = _real_ext(path, os.path.splitext(path)[1].lower())
    if ext in (".xlsx", ".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        rows, idx = [], 0
        for idx, ws in enumerate(wb.worksheets):   # берём первый непустой лист
            ws.reset_dimensions()          # некоторые банки пишут размер листа «A1» — без этого видна одна ячейка
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            if any(any(v not in (None, "") for v in r) for r in rows):
                break
        wb.close()
        return _fill_formulas(path, idx, rows)
    if ext in (".xls", ".xml"):
        with open(path, "rb") as f:
            head = f.read(512).lstrip()
        if head.startswith(b"<?xml") or b"urn:schemas-microsoft-com:office:spreadsheet" in head:
            return read_spreadsheetml(path)          # Excel 2003 XML (так выгружает Halyk / Homebank)
        if head[:6].lower().startswith((b"<html", b"<table", b"<!doc")):
            return read_html_table(path)             # «xls», который на самом деле HTML-таблица
        import xlrd
        book = xlrd.open_workbook(path)
        sh = book.sheet_by_index(0)
        out = []
        for i in range(sh.nrows):
            row = []
            for j in range(sh.ncols):
                cell = sh.cell(i, j)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    row.append(xlrd.xldate.xldate_as_datetime(cell.value, book.datemode))
                else:
                    row.append(cell.value)
            out.append(row)
        return out
    if ext == ".pdf":
        return read_pdf_rows(path)
    if ext == ".csv":
        import csv
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            sample = f.read(4096)
            f.seek(0)
            dialect = csv.Sniffer().sniff(sample, delimiters=";,\t")
            return [list(r) for r in csv.reader(f, dialect)]
    raise ParseError(f"Неподдерживаемый формат файла: {ext}")


def read_spreadsheetml(path: str) -> list[list]:
    """Excel 2003 XML (SpreadsheetML). Учитывает ss:Index — пропущенные пустые ячейки."""
    from defusedxml import ElementTree as ET
    ns = "{urn:schemas-microsoft-com:office:spreadsheet}"
    root = ET.parse(path).getroot()
    ws = root.find(f"{ns}Worksheet")
    if ws is None:
        raise ParseError("Пустой файл Excel (XML)")
    rows = []
    for row in ws.iter(f"{ns}Row"):
        out, col = [], 0
        for cell in row.findall(f"{ns}Cell"):
            idx = cell.get(f"{ns}Index")
            if idx:
                while col < int(idx) - 1:
                    out.append(None)
                    col += 1
            d = cell.find(f"{ns}Data")
            v = None if d is None else (d.text or "")
            if d is not None and d.get(f"{ns}Type") == "Number":
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    pass
            out.append(v)
            col += 1
        rows.append(out)
    return rows


def read_html_table(path: str) -> list[list]:
    """HTML-таблица, сохранённая с расширением .xls."""
    from html.parser import HTMLParser

    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.rows, self.row, self.cell = [], None, None

        def handle_starttag(self, tag, attrs):
            if tag == "tr":
                self.row = []
            elif tag in ("td", "th"):
                self.cell = ""

        def handle_endtag(self, tag):
            if tag in ("td", "th") and self.row is not None:
                self.row.append((self.cell or "").strip())
                self.cell = None
            elif tag == "tr" and self.row is not None:
                self.rows.append(self.row)
                self.row = None

        def handle_data(self, data):
            if self.cell is not None:
                self.cell += data

    raw = open(path, "rb").read()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1251", errors="replace")
    p = P()
    p.feed(text)
    return p.rows


def read_pdf_rows(path: str) -> list[list]:
    """Таблицы из PDF, сформированного программой банка. Сканы (картинки) не поддерживаются."""
    import pdfplumber

    def clean(row):
        return [re.sub(r"\s+", " ", str(c)).strip() if c is not None else None for c in row]

    rows, has_text = [], False
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            if (page.extract_text() or "").strip():
                has_text = True
            # 1) таблица с линиями-рамками  2) таблица без рамок — колонки по положению текста
            tables = [t for t in page.extract_tables() if len(t) > 1]
            if tables:
                for t in tables:
                    rows += [clean(r) for r in t if r and any(c not in (None, "") for c in r)]
            else:
                rows += _pdf_layout_rows(page)
    if not has_text:
        raise ParseError("Этот PDF — скан или фотография (в нём нет текста, только картинка). "
                         "Попросите банк прислать выписку в Excel или в PDF, сформированном программой банка.")
    if not rows:
        raise ParseError("В PDF не найдено таблицы с платежами.")
    return rows


def _pdf_layout_rows(page) -> list[list]:
    """Таблица без рамок: строки — по высоте текста, колонки — по положению слов из строки заголовка."""
    words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
    lines: list[list[dict]] = []
    for w in sorted(words, key=lambda w: (round(w["top"]), w["x0"])):
        if lines and abs(lines[-1][0]["top"] - w["top"]) < 3:
            lines[-1].append(w)
        else:
            lines.append([w])

    def phrases(line):
        """Слова, стоящие рядом, склеиваются во фразы; большой промежуток — граница колонки."""
        out = []
        for w in sorted(line, key=lambda w: w["x0"]):
            gap_limit = (w["bottom"] - w["top"]) * 0.45     # обычный пробел ≈ 0.3 высоты шрифта
            if out and w["x0"] - out[-1]["x1"] <= gap_limit:
                out[-1] = {"text": out[-1]["text"] + " " + w["text"], "x0": out[-1]["x0"], "x1": w["x1"]}
            else:
                out.append({"text": w["text"], "x0": w["x0"], "x1": w["x1"]})
        return out

    plines = [phrases(l) for l in lines]
    # строка заголовка — та, где больше всего узнанных названий колонок
    best, header = 0, None
    for pl in plines[:40]:
        score = len(guess_mapping([p["text"] for p in pl], PAYMENT_FIELDS))
        if score > best and len(pl) >= 2:
            best, header = score, pl
    if not header or best < 2:
        return [[p["text"] for p in pl] for pl in plines]
    centers = [(p["x0"] + p["x1"]) / 2 for p in header]
    bounds = [(a + b) / 2 for a, b in zip(centers, centers[1:])]

    def col(p):
        mid = (p["x0"] + p["x1"]) / 2
        return sum(mid > b for b in bounds)

    out = []
    for pl in plines:
        row = [""] * len(header)
        for p in pl:
            j = col(p)
            row[j] = (row[j] + " " + p["text"]).strip()
        out.append(row)
    return out


# ---------- поиск заголовка и колонок ----------

# Если в заголовке есть эти слова — колонка точно не для этого поля.
EXCLUDE = {"time": ["дата"], "account": ["iban", "получат", "бик", "корр"],
           "fio": ["банк", "получат", "адрес"], "amount": ["комисс"]}


def _match(header_cell: str, words: list[str], field: str = "") -> int:
    """Насколько хорошо заголовок подходит под поле (0 = не подходит)."""
    h = norm(header_cell)
    if not h or any(x in h for x in EXCLUDE.get(field, [])):
        return 0
    best = 0
    for i, w in enumerate(words):
        if h == w:
            best = max(best, 100 - i)
        elif w in h and (len(w) > 2 or re.search(rf"(^|[^а-яa-z]){re.escape(w)}([^а-яa-z]|$)", h)):
            best = max(best, 50 - i)
    return best


def guess_mapping(header: list, fields: dict) -> dict:
    """Возвращает {поле: индекс колонки}. Каждая колонка достаётся одному полю."""
    scores = []
    for f, words in fields.items():
        for j, cell in enumerate(header):
            s = _match(cell, words, f)
            if s:
                scores.append((s, f, j))
    scores.sort(reverse=True)
    mapping, used = {}, set()
    for s, f, j in scores:
        if f not in mapping and j not in used:
            mapping[f] = j
            used.add(j)
    # «счёт» без уточнений — только если ЛС не нашли и это не банковский счёт/IBAN
    if "account" not in mapping:
        for j, cell in enumerate(header):
            h = norm(cell)
            if j not in used and "счет" in h and not any(x in h for x in ("получат", "iban", "банк", "корр", "бик")):
                mapping["account"] = j
                break
    return mapping


def find_header(rows: list[list], fields: dict, required: tuple) -> tuple[int, dict]:
    best = (-1, {}, 0)
    for i, row in enumerate(rows[:40]):
        m = guess_mapping(row, fields)
        score = len(m) + sum(2 for r in required if r in m)
        if score > best[2]:
            best = (i, m, score)
    return best[0], best[1]


# ---------- преобразование значений ----------

def to_amount(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return round(float(v), 2)
    s = str(v).replace("\xa0", "").replace(" ", "").replace("₸", "").replace("тг", "").replace("KZT", "")
    if s.count(",") == 1 and s.count(".") == 0:
        s = s.replace(",", ".")
    elif s.count(",") >= 1 and s.count(".") == 1:
        s = s.replace(",", "")
    try:
        return round(float(s), 2)
    except ValueError:
        return None


def to_date(v):
    """-> (YYYY-MM-DD, HH:MM) или (None, '')."""
    if v is None or v == "":
        return None, ""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d"), (v.strftime("%H:%M") if (v.hour or v.minute) else "")
    if isinstance(v, date):
        return v.strftime("%Y-%m-%d"), ""
    if isinstance(v, (int, float)) and 30000 < v < 80000:     # дата-число Excel
        d = datetime(1899, 12, 30) + timedelta(days=float(v))
        return to_date(d)
    s = str(v).strip()
    s = re.sub(r"(\d{2}:\d{2}:\d{2})[.,]\d+", r"\1", s)        # Kaspi: «2026-10-13 00:09:29.220000»
    for fmt in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y", "%d.%m.%y %H:%M:%S", "%d.%m.%y",
                "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%d/%m/%Y",
                "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M", "%d-%m-%Y"):        # ЦентрКредит: «25-09-2026 05:56»
        try:
            return to_date(datetime.strptime(s[:len(fmt) + 4].strip(), fmt))
        except ValueError:
            continue
    m = re.search(r"(\d{2})[.\-/](\d{2})[.\-/](\d{4})", s)
    if m:
        t = re.search(r"\b(\d{1,2}):(\d{2})", s[m.end():])
        return f"{m[3]}-{m[2]}-{m[1]}", (f"{int(t[1]):02d}:{t[2]}" if t else "")
    return None, ""


def clean_account(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return re.sub(r"\s+", "", str(v)).strip()


def cell(row, mapping, field):
    j = mapping.get(field)
    return row[j] if j is not None and j < len(row) else None


# ---------- выписки банков ----------

# Источники оплат. Порядок важен: сначала более точные признаки.
BANK_RULES = [
    ("Kaspi", ("kaspi", "каспи")),
    ("Halyk", ("halyk", "халык", "народный", "homebank")),
    ("BCC", ("bcc", "центркредит", "center credit", "бцк")),
    ("Касса24", ("kassa24", "касса24", "касса 24", "kassa 24")),
    ("Aplat", ("astanaplat", "aplat", "астана-плат", "астанаплат")),
    # реестр Казпочты: файл «6847_ДДММГГГГ.xls», в шапке колонка «Номер сметы»
    ("Казпочта", ("kazpost", "казпочта", "казпочты", "почта", "номер сметы", "6847_")),
]
SOURCES = [b for b, _ in BANK_RULES] + ["СевКазЭнерго", "Север Телеком"]


def detect_bank(path: str, rows: list[list], hint: str = "") -> str:
    if hint and hint in SOURCES:
        return hint
    for bank, words in BANK_RULES:           # в списке банков написали по-своему: «БЦК», «Каспи», «Халык»
        if hint and any(w in hint.lower() for w in words):
            return bank
    text = " ".join([hint, os.path.basename(path)] +
                    [" ".join(str(c) for c in r if c) for r in rows[:15]] +
                    [" ".join(str(c) for c in r[-2:] if c) for r in rows[15:40]]).lower()
    for bank, words in BANK_RULES:
        if any(w in text for w in words):
            return bank
    return hint or "Неизвестный источник"


def _digit_share(rows, j, start) -> float:
    vals = [clean_account(r[j]) for r in rows[start:start + 60] if j < len(r) and r[j] not in (None, "")]
    return sum(bool(re.fullmatch(r"\d{4,12}", v)) for v in vals) / len(vals) if vals else 0


def _fix_account_column(rows, hi, mapping):
    """Если в колонке «Лицевой счёт» не номера (а, например, адрес) — ищем колонку с номерами.
    У Halyk/Homebank две колонки «Лицевой счет»: в первой адрес, во второй номер."""
    header = [norm(c) for c in rows[hi]]
    j = mapping.get("account")
    if j is not None and _digit_share(rows, j, hi + 1) >= 0.6:
        return
    cands = [k for k, h in enumerate(header) if any(w in h for w in ("лицев", "л/с", "договор"))]
    best = max(cands, key=lambda k: _digit_share(rows, k, hi + 1), default=None)
    if best is not None and _digit_share(rows, best, hi + 1) >= 0.6:
        if j is not None and j != best and "address" not in mapping:
            mapping["address"] = j                       # первая колонка была адресом
        mapping["account"] = best


def _doc_date(rows, hi) -> str | None:
    """Дата реестра из шапки: «на дату: 13.10.2026», «за 13.10.2026»."""
    for r in rows[:max(hi, 1) + 1]:
        for v in r:
            if v and (m := re.search(r"(\d{2})[./](\d{2})[./](\d{4})", str(v))):
                return f"{m[3]}-{m[2]}-{m[1]}"
    return None


def parse_payments(path: str, bank_hint: str = "") -> dict:
    rows = read_rows(path)
    if not rows:
        raise ParseError("Файл пустой")
    skip = _skip_reason(path, rows)
    if skip:
        raise SkipFile(skip)
    hi, mapping = find_header(rows, PAYMENT_FIELDS, ("amount", "date"))
    if hi < 0 or "amount" not in mapping:
        raise ParseError("Не найдена колонка «Сумма». Пришлите этот файл разработчику для настройки формата банка.")
    doc_date = None
    if "date" not in mapping:
        doc_date = _doc_date(rows, hi)        # у Казпочты дата одна на весь реестр — в шапке
        if not doc_date:
            raise ParseError("Не найдена колонка «Дата платежа».")
    _fix_account_column(rows, hi, mapping)
    # «ФИО плательщика» важнее «ФИО отправителя» (ЦентрКредит даёт обе колонки; за жителя платят родственники)
    for j, h in enumerate(rows[hi]):
        if "плательщ" in norm(h) and ("фио" in norm(h) or "наимен" in norm(h)):
            mapping["fio"] = j
            break
    if "account" not in mapping and "purpose" not in mapping and "fio" not in mapping:
        raise ParseError("Не найдена колонка «Лицевой счёт» (и нет назначения платежа или ФИО).")

    bank = detect_bank(path, rows, bank_hint)
    out, seen = [], {}
    for r in rows[hi + 1:]:
        if not any(v not in (None, "") for v in r):
            continue
        first = next((str(v) for v in r if v not in (None, "")), "")
        if SKIP_ROW.match(first):
            continue
        amount = to_amount(cell(r, mapping, "amount"))
        d, t = to_date(cell(r, mapping, "date")) if "date" in mapping else (doc_date, "")
        if amount is None or amount == 0 or d is None:
            continue
        if not t and "time" in mapping:
            tv = cell(r, mapping, "time")
            t = tv.strftime("%H:%M") if hasattr(tv, "strftime") else str(tv or "")[:5]
        purpose = str(cell(r, mapping, "purpose") or "").strip()
        address = re.sub(r"\s+", " ", str(cell(r, mapping, "address") or "")).strip()
        if address and address.lower() not in purpose.lower():
            purpose = (f"{purpose} · " if purpose else "") + f"адрес: {address}"
        account = clean_account(cell(r, mapping, "account"))
        if account and not re.fullmatch(r"\d{3,12}", account):
            account = ""                                  # не номер счёта (например, адрес)
        if not account and purpose:
            m = ACCOUNT_IN_TEXT.search(purpose)
            account = m[1] if m else ""
        fio = re.sub(r"\s+", " ", str(cell(r, mapping, "fio") or "")).strip()
        key = (bank, account, d, t, amount, fio.lower())
        seen[key] = seen.get(key, 0) + 1
        out.append({
            "account": account, "fio": fio, "pay_date": d, "pay_time": t, "amount": amount,
            "bank": bank, "purpose": purpose,
            "row_hash": "|".join(map(str, key)) + f"|{seen[key]}",
        })
    if not out:
        rest = [norm(v) for r in rows[hi + 1:] for v in r if v not in (None, "")]
        # реестр за день, в который никто не платил: после шапки только «Итого: 0»
        if all(re.fullmatch(r"(итого|всего)?:?\s*[0.,\s]*", v) for v in rest):
            raise SkipFile("Пустой реестр — за этот день оплат не было.")
        raise ParseError("В файле не найдено ни одного платежа.")
    return {"bank": bank, "rows": out}


# ---------- база абонентов ----------

def preview_clients(path: str) -> dict:
    rows = read_rows(path)
    if not rows:
        raise ParseError("Файл пустой")
    hi, mapping = find_header(rows, CLIENT_FIELDS, ("account", "fio"))
    hi = max(hi, 0)
    header = [str(c or "").strip() or f"Колонка {j + 1}" for j, c in enumerate(rows[hi])]
    sample = [[_show(c) for c in r] for r in rows[hi + 1:hi + 9]]
    return {"header_row": hi, "header": header, "sample": sample, "mapping": mapping,
            "total": max(0, len(rows) - hi - 1), "fields": CLIENT_FIELD_NAMES}


def _show(v):
    if isinstance(v, datetime):
        return v.strftime("%d.%m.%Y")
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return "" if v is None else str(v)


def parse_clients(path: str, header_row: int, mapping: dict) -> list[dict]:
    rows = read_rows(path)
    if "account" not in mapping:
        raise ParseError("Укажите колонку с лицевым счётом")
    out = []
    for r in rows[header_row + 1:]:
        acc = clean_account(cell(r, mapping, "account"))
        if not acc or SKIP_ROW.match(acc):
            continue
        res = to_amount(cell(r, mapping, "residents"))
        row = {
            "account": acc,
            "fio": re.sub(r"\s+", " ", str(cell(r, mapping, "fio") or "")).strip(),
            "address": str(cell(r, mapping, "address") or "").strip(),
            "phone": _show(cell(r, mapping, "phone")).strip(),
            "residents": int(res) if res is not None else None,
            "tariff": str(cell(r, mapping, "tariff") or "").strip(),
            "debt_start": to_amount(cell(r, mapping, "debt_start")) if "debt_start" in mapping else None,
            "note": str(cell(r, mapping, "note") or "").strip(),
            "ske_account": clean_account(cell(r, mapping, "ske_account")) if "ske_account" in mapping else "",
        }
        # какие колонки есть в файле: при обновлении меняем только их (список «ЛС + ЛС СевКазЭнерго»
        # не должен стирать ФИО и адреса)
        row["_cols"] = set(mapping)
        out.append(row)
    return out
