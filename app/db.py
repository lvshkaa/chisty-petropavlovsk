"""База данных (SQLite). Один файл data/base.db на сервере."""
import hashlib
import os
import re
import secrets
import sqlite3
import sys
import threading
from contextlib import contextmanager
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if os.environ.get("PLATEZHI_DATA"):
    DATA_DIR = os.environ["PLATEZHI_DATA"]
elif getattr(sys, "frozen", False):        # установленная версия: данные в C:\ProgramData\Platezhi
    DATA_DIR = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "Platezhi")
else:
    DATA_DIR = os.path.join(BASE_DIR, "data")
BACKUP_DIR = os.path.join(DATA_DIR, "backups")
DB_PATH = os.path.join(DATA_DIR, "base.db")
INBOX_DIR = os.path.join(DATA_DIR, "inbox")

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    login TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    pass_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'operator',   -- admin | operator
    active INTEGER NOT NULL DEFAULT 1,
    must_change INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS clients (
    id INTEGER PRIMARY KEY,
    account TEXT UNIQUE NOT NULL,            -- лицевой счёт
    fio TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    residents INTEGER,
    tariff TEXT NOT NULL DEFAULT '',
    debt_start REAL NOT NULL DEFAULT 0,      -- долг на дату debt_date (из Municipal Service)
    debt_date TEXT,                          -- YYYY-MM-DD
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS imports (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,                    -- mail | manual
    filename TEXT NOT NULL,
    bank TEXT NOT NULL DEFAULT '',
    mail_from TEXT NOT NULL DEFAULT '',
    mail_subject TEXT NOT NULL DEFAULT '',
    received_at TEXT NOT NULL,
    rows_total INTEGER NOT NULL DEFAULT 0,
    rows_added INTEGER NOT NULL DEFAULT 0,
    rows_dup INTEGER NOT NULL DEFAULT 0,
    rows_unmatched INTEGER NOT NULL DEFAULT 0,
    sum_added REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL,                    -- ok | error
    error TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    user_name TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY,
    account TEXT NOT NULL DEFAULT '',        -- ЛС как в банковском файле
    fio TEXT NOT NULL DEFAULT '',
    pay_date TEXT NOT NULL,                  -- YYYY-MM-DD
    pay_time TEXT NOT NULL DEFAULT '',
    amount REAL NOT NULL,
    bank TEXT NOT NULL DEFAULT '',
    purpose TEXT NOT NULL DEFAULT '',
    client_id INTEGER REFERENCES clients(id),
    status TEXT NOT NULL DEFAULT 'unmatched',-- matched | unmatched | ignored
    import_id INTEGER REFERENCES imports(id),
    row_hash TEXT UNIQUE NOT NULL,
    exported_at TEXT,                        -- когда выгружено в 1С/биллинг
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_pay_date ON payments(pay_date);
CREATE INDEX IF NOT EXISTS ix_pay_client ON payments(client_id);
CREATE INDEX IF NOT EXISTS ix_pay_status ON payments(status);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    user_name TEXT NOT NULL,
    action TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT ''
);
"""

DEFAULT_SETTINGS = {
    "mail_enabled": "0",
    "mail_host": "imap.mail.ru",
    "mail_port": "993",
    "mail_login": "",
    "mail_password": "",
    "mail_folder": "INBOX",
    "mail_interval": "60",
    "mail_last_uid": "0",
    "mail_only_known_senders": "1",
    # отправители: домен или адрес -> банк
    "mail_blocked": "",          # адреса, письма с которых программа не трогает и в журнал не пишет
    # типичные отправители реестров: Kaspi, Halyk,
    # reports@kazpost.kz, notification@bcc.kz (выписка по счёту — программа её пропускает)
    "bank_senders": "kaspi.kz = Kaspi\nhalykbank.kz = Halyk\nhomebank.kz = Halyk\nbcc.kz = BCC\n"
                    "kazpost.kz = Казпочта\naplat13@kassa24.kz = Aplat\nastanaplat.kz = Aplat\nkassa24.kz = Касса24",
    "debt_threshold": "0",
    # уведомления разработчику и обновления
    "tg_enabled": "0",
    "tg_token": "",
    "tg_chat_id": "",
    "tg_username": "yalavandish",
    "update_url": "",
    "update_auto": "1",
    # вторая копия базы на флешке / в сетевой папке
    "backup_extra_dir": "",
    "backup_extra_last": "",
    "backup_extra_error": "",
    # сверка с банком: {"Kaspi": {"commission": 0, "shift": 1}, ...}
    "reconcile_cfg": "{}",
    "company_name": "ТОО «Чистый Петропавловск»",
    "company_service": "Вывоз твердых бытовых отходов (сухого мусора)",
    "company_director_title": "Директор",
    "company_director": "",
    "company_accountant": "",
    "receipt_deadline": "Оплату просим производить не позднее 25 числа последующего месяца",
    "receipt_note1": "Благодарим за своевременную оплату",
    "receipt_note2": "",
    "round_tenge": "1",          # показывать суммы целыми тенге, без тиын
    "closed_until": "",          # закрытый отчётный период (YYYY-MM): операции за него менять нельзя
    "company_bin": "",
    "company_address": "",
    "company_phone": "51-17-72",         # печатается в каждой квитанции: «тел: 51-17-72 (аб.отдел)»
    "company_iban": "",
    "company_bank": "",
    "setup_hidden": "0",
}


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _connect():
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    # встроенный lower() в SQLite не понимает кириллицу — подменяем на питоновский
    conn.create_function("lower", 1, lambda s: s.lower() if isinstance(s, str) else s, deterministic=True)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def tx():
    """Транзакция: всё внутри либо сохраняется целиком, либо откатывается."""
    with _lock:
        conn = _connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def q(sql, params=()):
    with tx() as c:
        return [dict(r) for r in c.execute(sql, params).fetchall()]


def q1(sql, params=()):
    rows = q(sql, params)
    return rows[0] if rows else None


def hash_password(pw: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(8)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 120_000).hex()
    return f"{salt}${h}"


def check_password(pw: str, stored: str) -> bool:
    salt, _ = stored.split("$", 1)
    return secrets.compare_digest(hash_password(pw, salt), stored)


def get_setting(key: str) -> str:
    r = q1("SELECT value FROM settings WHERE key=?", (key,))
    return r["value"] if r else DEFAULT_SETTINGS.get(key, "")


def set_setting(key: str, value: str):
    with tx() as c:
        c.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def audit(user_name: str, action: str, details: str = ""):
    with tx() as c:
        c.execute("INSERT INTO audit(ts,user_name,action,details) VALUES(?,?,?,?)",
                  (now(), user_name, action, details))


def backup(keep: int = 30, name: str | None = None) -> str:
    """Копия базы в data/backups/base_ГГГГ-ММ-ДД.db. Хранятся последние `keep` ежедневных копий.
    С `name` — отдельная копия (например, перед очисткой), она не перезаписывается и не удаляется."""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    dest = os.path.join(BACKUP_DIR, name or f"base_{datetime.now():%Y-%m-%d}.db")
    with _lock:
        src = _connect()
        dst = sqlite3.connect(dest)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
    old = sorted(f for f in os.listdir(BACKUP_DIR) if f.startswith("base_"))
    for f in old[:-keep]:
        os.remove(os.path.join(BACKUP_DIR, f))
    return dest


# Колонки, добавленные для скорости на больших базах (десятки тысяч абонентов, миллионы платежей).
# Итоги по абоненту хранятся готовыми и пересчитываются при каждом изменении его платежей.
NEW_COLUMNS = {
    "clients": [("paid_after", "REAL NOT NULL DEFAULT 0"), ("paid_total", "REAL NOT NULL DEFAULT 0"),
                ("last_pay", "TEXT"), ("debt", "REAL NOT NULL DEFAULT 0"), ("search", "TEXT NOT NULL DEFAULT ''"),
                # биллинг: дом/квартира, начислено минус перерасчёты после даты сверки
                ("house_id", "INTEGER"), ("flat", "TEXT NOT NULL DEFAULT ''"),
                ("charged_after", "REAL NOT NULL DEFAULT 0"),
                ("ske_account", "TEXT NOT NULL DEFAULT ''")],      # лицевой счёт абонента в СевКазЭнерго
    "payments": [("search", "TEXT NOT NULL DEFAULT ''"),
                 ("period", "TEXT NOT NULL DEFAULT ''")],     # «за какой месяц» из назначения: YYYY-MM
}
INDEXES = """
CREATE INDEX IF NOT EXISTS ix_cl_debt ON clients(debt);
CREATE INDEX IF NOT EXISTS ix_cl_ske ON clients(ske_account);
CREATE INDEX IF NOT EXISTS ix_cl_last ON clients(last_pay);
CREATE INDEX IF NOT EXISTS ix_pay_cl_date ON payments(client_id, pay_date, amount) WHERE status='matched';
CREATE INDEX IF NOT EXISTS ix_pay_acc ON payments(account);
CREATE INDEX IF NOT EXISTS ix_pay_fio ON payments(fio);
CREATE INDEX IF NOT EXISTS ix_pay_import ON payments(import_id);
CREATE INDEX IF NOT EXISTS ix_pay_notexp ON payments(pay_date, amount) WHERE exported_at IS NULL AND status='matched';
-- покрывающий индекс: суммы за период считаются без чтения самой таблицы
CREATE INDEX IF NOT EXISTS ix_pay_date_cov ON payments(pay_date, status, bank, amount);
DROP INDEX IF EXISTS ix_pay_date;
"""


def search_text(*parts) -> str:
    """Строка для быстрого поиска: всё в нижнем регистре, «ё» -> «е»."""
    return " ".join(str(p or "") for p in parts).lower().replace("ё", "е")


# «ул.», «д.», «кв.» и знаки препинания убираются, чтобы «абая 13» находило «ул. Абая, д. 13, кв. 10»
_ADDR_WORDS = re.compile(r"(?<![а-яa-z])(г|город|ул|улица|пр|пр-т|проспект|пер|переулок|мкр|микрорайон|д|дом|"
                         r"кв|квартира|корп|корпус|стр|строение)(?![а-яa-z])\.?", re.I)


def norm_words(s: str) -> str:
    s = str(s or "").lower().replace("ё", "е")
    s = _ADDR_WORDS.sub(" ", s)
    s = re.sub(r"[^\w]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def phone_digits(s: str) -> str:
    d = re.sub(r"\D", "", str(s or ""))
    return d[-10:] if len(d) >= 10 else d          # +7 777…, 8 777… и 777… совпадают


_KORP_IN_ADDR = re.compile(r'(\d+)\s*"([^"]{1,3})"')
# в запросе: «уалиханова 1-/4», «1"4"», «1 корп 4» → дом 1 корпус 4 (явные признаки корпуса)
_KORP_IN_QUERY = re.compile(r'(\d+)\s*(?:-\s*/|["«]|корп(?:ус)?\.?\s*|к\.\s*)\s*(\d{1,2}|[а-яa-z])\b["»]?', re.I)
# «1/4» — то ли дом 1 корпус 4, то ли дом 1 квартира 4: ищем оба варианта
_SLASH_IN_QUERY = re.compile(r'(\d+)\s*/\s*(\d{1,2})(?!\d)')


def client_search_text(account, fio, address, phone, ske="") -> str:
    # ske — лицевой счёт СевКазЭнерго: по нему абонента тоже можно найти;
    # «1к4» — дом с корпусом (ул.Уалиханова 1"4"), чтобы запрос «уалиханова 1-/4» находил именно его
    korp = [f"{n}к{l.lower()}" for n, l in _KORP_IN_ADDR.findall(address or "")]
    return search_text(account, fio, address, "|", norm_words(address), *korp, "|", phone, phone_digits(phone),
                       *(["|", ske] if ske else []))


def search_where(q: str, col: str = "search") -> tuple[str, list]:
    """Условие поиска: каждое слово запроса должно встречаться (в любом порядке)."""
    q = str(q or "").strip()
    if _SLASH_IN_QUERY.search(q):          # «1/4»: дом с корпусом ИЛИ дом и квартира
        w1, p1 = _search_where(_SLASH_IN_QUERY.sub(r"\1к\2", q), col)
        w2, p2 = _search_where(_SLASH_IN_QUERY.sub(r"\1 \2", q), col)
        return f"(({w1}) OR ({w2}))", p1 + p2
    return _search_where(_KORP_IN_QUERY.sub(lambda m: f"{m[1]}к{m[2].lower()}", q), col)


def _search_where(q: str, col: str) -> tuple[str, list]:
    digits = re.sub(r"\D", "", q)
    compact = re.sub(r"[\s\-()+]", "", q)
    if len(digits) >= 5 and len(digits) == len(compact):     # похоже на телефон или лицевой счёт
        tokens = [phone_digits(digits) if len(digits) >= 10 else digits]
    else:
        tokens = norm_words(q).split() or [q.lower()]
    if len(tokens) > 1:
        # в запросе из нескольких слов короткие числа — это номер дома/квартиры: ищем целиком («13» ≠ «113»)
        pats = [f"% {t} %" if (t.isdigit() and len(t) <= 4) or re.fullmatch(r"\d+к\w{1,3}", t) else f"%{t}%"
                for t in tokens]
    else:
        pats = [f"%{tokens[0]}%"]
    return " AND ".join(f"{col} LIKE ?" for _ in pats), pats


SEARCH_VERSION = "4"     # 4: в поиске абонентов — корпус дома («1к4») и ЛС СевКазЭнерго


def _migrate(c) -> bool:
    changed, added = False, set()
    for table, cols in NEW_COLUMNS.items():
        have = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        for name, decl in cols:
            if name not in have:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
                added.add(name)
    # новое поле ЛС СевКазЭнерго не требует пересборки поиска по 850 тыс. платежей
    changed = bool(added - {"ske_account"})
    c.executescript(INDEXES)
    c.executescript(EXTRA_SCHEMA)
    c.executemany("INSERT OR IGNORE INTO conductings(kind, bank, debet, credit, name) VALUES(?,?,?,?,?)", CONDUCTINGS)
    if "hostel" not in {r[1] for r in c.execute("PRAGMA table_info(houses)")}:
        c.execute("ALTER TABLE houses ADD COLUMN hostel INTEGER NOT NULL DEFAULT 0")   # общежитие
    ver = c.execute("SELECT value FROM settings WHERE key='search_version'").fetchone()
    if changed or not ver or ver[0] != SEARCH_VERSION:
        # пересобираем строки поиска (новый формат: адрес без «ул./д./кв.», телефон цифрами)
        c.executemany("UPDATE clients SET search=? WHERE id=?",
                      [(client_search_text(r[1], r[2], r[3], r[4], r[5]), r[0])
                       for r in c.execute("SELECT id, account, fio, address, phone, ske_account FROM clients").fetchall()])
        # поиск по платежам с версии 3 не менялся — 850 тыс. строк не пересобираем
        if changed or not ver or not ver[0].isdigit() or int(ver[0]) < 3:
            from .parser import detect_period
            c.executemany("UPDATE payments SET search=?, period=? WHERE id=?",
                          [(search_text(r[1], r[2], norm_words(r[3])), detect_period(r[3], r[4]), r[0])
                           for r in c.execute("SELECT id, account, fio, purpose, pay_date FROM payments").fetchall()])
        c.execute("INSERT INTO settings(key,value) VALUES('search_version',?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (SEARCH_VERSION,))
    return changed


EXTRA_SCHEMA = """
-- поступления на расчётный счёт компании (для сверки с реестрами банков)
CREATE TABLE IF NOT EXISTS bank_transfers (
    id INTEGER PRIMARY KEY,
    pay_date TEXT NOT NULL,
    bank TEXT NOT NULL,
    amount REAL NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'manual',   -- manual | import
    row_hash TEXT UNIQUE,
    created_at TEXT NOT NULL,
    user_name TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_bt_date ON bank_transfers(pay_date, bank);

-- ===== биллинг (как в Municipal Service) =====
CREATE TABLE IF NOT EXISTS controllers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,                      -- Бейсембаева Сауле Муратовна
    short TEXT NOT NULL DEFAULT '',          -- Бейсембаева
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS streets (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL                       -- ул.Победы
);
CREATE TABLE IF NOT EXISTS houses (
    id INTEGER PRIMARY KEY,
    street_id INTEGER NOT NULL REFERENCES streets(id),
    number TEXT NOT NULL,                    -- 3
    letter TEXT NOT NULL DEFAULT '',         -- А
    controller_id INTEGER REFERENCES controllers(id),
    evro INTEGER NOT NULL DEFAULT 0,         -- евроконтейнер: второй тариф
    closed INTEGER NOT NULL DEFAULT 0,       -- карточка дома закрыта: не начислять
    note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_house_ctrl ON houses(controller_id);
-- тарифы по периодам: t0 — обычный дом, t1 — дом с евроконтейнером (₸ на человека в месяц)
CREATE TABLE IF NOT EXISTS tariffs (
    id INTEGER PRIMARY KEY,
    date_from TEXT NOT NULL,                 -- YYYY-MM-DD
    t0 REAL NOT NULL,
    t1 REAL NOT NULL
);
-- история количества проживающих: с какой даты сколько
CREATE TABLE IF NOT EXISTS residents_history (
    id INTEGER PRIMARY KEY,
    client_id INTEGER NOT NULL REFERENCES clients(id),
    change_date TEXT NOT NULL,               -- YYYY-MM-DD
    old_value INTEGER,
    new_value INTEGER NOT NULL,
    comment TEXT NOT NULL DEFAULT '',
    user_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_res_client ON residents_history(client_id, change_date);
-- начисления и перерасчёты. kind: charge — начисление (увеличивает долг),
-- recalc — перерасчёт (amount > 0 уменьшает долг, amount < 0 доначисление)
CREATE TABLE IF NOT EXISTS charges (
    id INTEGER PRIMARY KEY,
    client_id INTEGER NOT NULL REFERENCES clients(id),
    month TEXT NOT NULL,                     -- YYYY-MM, за какой месяц
    op_date TEXT NOT NULL,                   -- дата операции
    kind TEXT NOT NULL,                      -- charge | recalc
    amount REAL NOT NULL,
    residents INTEGER,
    tariff REAL,
    days_from TEXT, days_to TEXT,            -- период начисления (для неполного месяца)
    comment TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'app',      -- app | ms (перенесено из Municipal Service)
    batch TEXT NOT NULL DEFAULT '',          -- общий номер операции (начисление месяца, перерасчёт по дому)
    user_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_ch_client ON charges(client_id, month, kind, amount);
CREATE INDEX IF NOT EXISTS ix_ch_month ON charges(month, kind);
CREATE INDEX IF NOT EXISTS ix_ch_batch ON charges(batch);
CREATE INDEX IF NOT EXISTS ix_cl_house ON clients(house_id);
-- проводки (бухгалтерские счета) как в Municipal Service: по ним 1С разносит оплаты.
-- kind: charge | recalc | payment; для оплат bank — название источника в программе (Kaspi, Казпочта…)
CREATE TABLE IF NOT EXISTS conductings (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    bank TEXT NOT NULL DEFAULT '',
    debet TEXT NOT NULL DEFAULT '',
    credit TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_cond_bank ON conductings(kind, bank);
"""

# проводки из справочника Municipal Service (rConductings) и записки бухгалтера
CONDUCTINGS = [
    ("charge", "", "301.1", "701.1", "Мусор (начисление)"),
    ("recalc", "", "701.0", "301.1", "Общий перерасчёт"),
    ("payment", "Kaspi", "441.3", "301.1", "Каспий Банк"),
    ("payment", "Halyk", "441.8", "301.1", "Народный банк (Homebank)"),
    ("payment", "BCC", "441.6", "301.1", "Банк ЦентрКредит"),
    ("payment", "Казпочта", "441.2", "301.1", "Почта от населения"),
    ("payment", "Aplat", "441.1", "301.1", "Астанаплат"),
    ("payment", "Север Телеком", "441.1", "301.1", "Север Телеком"),
    ("payment", "Касса24", "", "301.1", "Касса24 (укажите счёт)"),
    ("payment", "Цесна банк", "441.7", "301.1", "Цесна банк"),
    ("payment", "СевКазЭнерго", "441.12", "301.1", "СЕВКАЗЭНЕРГО"),
    ("payment", "ЭнергияРК Рудный", "441.11", "301.1", "ЭнергияРК Рудный"),
    ("payment", "Наличные (1С)", "451.1", "301.1", "По приходным"),
    ("payment", "Наличные (контролёр)", "451.1", "301.1", "По приходным (контролёр)"),
    ("payment", "Наличные (касса офиса)", "451.1", "301.1", "По приходным (касса)"),
    ("payment", "Наличные (предприятие)", "451.3", "301.1", "Наличка от населения ч/з предприятия"),
    ("payment", "Временная проводка 1-й пачки", "440.1", "301.1", "Временная проводка 1-й пачки"),
    ("payment", "Перечисление по протоколу", "441.9", "301.1", "Перечисление по протоколу"),
    ("payment", "оплата ч/з ЧСИ", "441.13", "301.1", "Оплата через ЧСИ"),
    ("payment", "Возмещение жилищных пособий", "334.8", "301.1", "Возмещение жилищных пособий"),
]


def init():
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(INBOX_DIR, exist_ok=True)
    with tx() as c:
        c.executescript(SCHEMA)
        migrated = _migrate(c)
        for k, v in DEFAULT_SETTINGS.items():
            c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))
        if not c.execute("SELECT 1 FROM users").fetchone():
            c.execute("INSERT INTO users(login,name,pass_hash,role,must_change) VALUES(?,?,?,?,1)",
                      ("admin", "Администратор", hash_password("admin"), "admin"))
    return migrated          # True -> нужно пересчитать итоги абонентов (services.refresh_stats)
