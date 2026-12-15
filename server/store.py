import os
import re
import sqlite3
import threading
import time

import checkers
from turso import TursoClient

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("DB_PATH") or os.path.join(BASE_DIR, "data.db")
TURSO_URL = (os.environ.get("TURSO_URL") or "").strip()
TURSO_TOKEN = (os.environ.get("TURSO_TOKEN") or "").strip()

START_STARS = 0
START_COINS = 0
EXCHANGE_RATE = 2000
PLUSH_RATE = 10000
FREE_SPINS = 3
PAID_SPIN_COST = 10
MAX_FARM_AMOUNT = 50000

WHEEL_PRIZES = [
    {"text": "Пусто ❌", "type": "empty", "value": 0},
    {"text": "500 💰", "type": "coins", "value": 500},
    {"text": "Пусто ❌", "type": "empty", "value": 0},
    {"text": "20 ⭐", "type": "stars", "value": 20},
    {"text": "Пусто ❌", "type": "empty", "value": 0},
    {"text": "1000 💰", "type": "coins", "value": 1000},
    {"text": "Пусто ❌", "type": "empty", "value": 0},
    {"text": "5 ⭐", "type": "stars", "value": 5}
]

SEED_PROMOS = [
    ("RRONALDO7MESSI10", "stars", 1000000, 1000000),
    ("FARM_STARS_79800897EA", "stars", 10000, 1000000),
    ("FARMSTARS17967", "stars", 25000, 100000),
    ("STARS10000", "stars", 10000, 100),
    ("FARMSTARS", "stars", 25, 1000),
    ("HARVEST", "coins", 50000, 1000),
]

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users (
        uid TEXT PRIMARY KEY,
        name TEXT,
        username TEXT,
        stars INTEGER NOT NULL DEFAULT 0,
        coins INTEGER NOT NULL DEFAULT 0,
        xp INTEGER NOT NULL DEFAULT 0,
        wheel_date TEXT,
        wheel_used INTEGER NOT NULL DEFAULT 0,
        created INTEGER NOT NULL,
        seen INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS inventory (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uid TEXT NOT NULL,
        gift TEXT NOT NULL,
        price INTEGER NOT NULL,
        ts INTEGER NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS inventory_uid ON inventory(uid)",
    """CREATE TABLE IF NOT EXISTS promos (
        code TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        amount INTEGER NOT NULL,
        max_uses INTEGER NOT NULL DEFAULT 1,
        used INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS promo_uses (
        code TEXT NOT NULL,
        uid TEXT NOT NULL,
        ts INTEGER NOT NULL,
        PRIMARY KEY (code, uid)
    )""",
    """CREATE TABLE IF NOT EXISTS spins (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uid TEXT NOT NULL,
        gift TEXT NOT NULL,
        chance INTEGER NOT NULL,
        cost INTEGER NOT NULL,
        won INTEGER NOT NULL,
        ts INTEGER NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS spins_uid ON spins(uid)",
    """CREATE TABLE IF NOT EXISTS invoices (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uid TEXT NOT NULL,
        stars INTEGER NOT NULL,
        payload TEXT NOT NULL UNIQUE,
        status TEXT NOT NULL DEFAULT 'pending',
        charge_id TEXT,
        created INTEGER NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS invoices_uid ON invoices(uid)",
    """CREATE TABLE IF NOT EXISTS withdrawals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uid TEXT NOT NULL,
        kind TEXT NOT NULL,
        item_id INTEGER,
        amount INTEGER NOT NULL DEFAULT 0,
        gift TEXT,
        status TEXT NOT NULL DEFAULT 'requested',
        created INTEGER NOT NULL,
        updated INTEGER NOT NULL,
        admin TEXT,
        note TEXT,
        delivery_ref TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS withdrawals_uid ON withdrawals(uid)",
    "CREATE INDEX IF NOT EXISTS withdrawals_status ON withdrawals(status)",
    """CREATE TABLE IF NOT EXISTS wallet_ops (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uid TEXT NOT NULL,
        delta INTEGER NOT NULL,
        reason TEXT NOT NULL,
        ref TEXT,
        ts INTEGER NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS wallet_ops_uid ON wallet_ops(uid)",
    """CREATE TABLE IF NOT EXISTS games (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        mode TEXT NOT NULL DEFAULT 'checkers',
        bet INTEGER NOT NULL,
        minutes INTEGER NOT NULL,
        white_uid TEXT NOT NULL,
        white_name TEXT,
        black_uid TEXT,
        black_name TEXT,
        board TEXT NOT NULL,
        turn TEXT NOT NULL,
        status TEXT NOT NULL,
        winner TEXT,
        white_ms INTEGER NOT NULL,
        black_ms INTEGER NOT NULL,
        last_ts INTEGER NOT NULL,
        w_seen INTEGER NOT NULL,
        b_seen INTEGER NOT NULL,
        bot INTEGER NOT NULL DEFAULT 0,
        created INTEGER NOT NULL,
        finished INTEGER
    )""",
    "CREATE INDEX IF NOT EXISTS games_waiting ON games(status, bet, minutes)",
    """CREATE TABLE IF NOT EXISTS pack_opens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uid TEXT NOT NULL,
        pack TEXT NOT NULL,
        price INTEGER NOT NULL,
        gift TEXT,
        price_gift INTEGER NOT NULL DEFAULT 0,
        ts INTEGER NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS pack_opens_uid ON pack_opens(uid)",
]


class SQLiteBackend:
    name = "sqlite"

    def __init__(self, path):
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")

    def query(self, sql, params=()):
        with self._lock:
            cursor = self._conn.execute(sql, tuple(params or ()))
            if cursor.description is None:
                return []
            return [dict(row) for row in cursor.fetchall()]

    def query_batch(self, statements):
        with self._lock:
            results = []
            for sql, params in statements:
                cursor = self._conn.execute(sql, tuple(params or ()))
                results.append([dict(row) for row in cursor.fetchall()] if cursor.description else [])
            return results


class TursoBackend:
    name = "turso"

    def __init__(self, url, token):
        self._client = TursoClient(url, token)

    def query(self, sql, params=()):
        return self._client.execute(sql, tuple(params or ()))

    def query_batch(self, statements):
        return self._client.batch(statements)


_backend = None


def backend():
    global _backend
    if _backend is None:
        if TURSO_URL and TURSO_TOKEN:
            _backend = TursoBackend(TURSO_URL, TURSO_TOKEN)
        else:
            _backend = SQLiteBackend(DB_PATH)
        init_schema(_backend)
    return _backend


def backend_name():
    return backend().name


def init_schema(db):
    for statement in SCHEMA:
        db.query(statement)

    columns = [row["name"] for row in db.query("PRAGMA table_info(users)")]
    if "wheel_date" not in columns:
        db.query("ALTER TABLE users ADD COLUMN wheel_date TEXT")
    if "wheel_used" not in columns:
        db.query("ALTER TABLE users ADD COLUMN wheel_used INTEGER NOT NULL DEFAULT 0")

    for code, kind, amount, max_uses in SEED_PROMOS:
        db.query(
            "INSERT OR IGNORE INTO promos(code, kind, amount, max_uses) VALUES(?,?,?,?)",
            (code, kind, amount, max_uses),
        )


def now():
    return int(time.time())


def today():
    return time.strftime("%Y-%m-%d", time.localtime())


def spins_left_of(row):
    used = row.get("wheel_used") or 0
    if row.get("wheel_date") != today():
        used = 0
    return max(0, FREE_SPINS - used)


def ensure_user(uid, name=None, username=None):
    db = backend()
    rows = db.query(
        "SELECT uid, name, username, stars, coins, xp, wheel_date, wheel_used, created, seen "
        "FROM users WHERE uid=?", (uid,))
    if rows:
        row = rows[0]
        changed = ((name and name != row.get("name")) or
                   (username and username != (row.get("username") or "")))
        if not changed:
            return row
        db.query(
            "UPDATE users SET name=COALESCE(NULLIF(?, ''), name), "
            "username=COALESCE(NULLIF(?, ''), username) WHERE uid=?",
            (name or "", username or "", uid),
        )
    else:
        ts = now()
        db.query(
            "INSERT OR IGNORE INTO users(uid, name, username, stars, coins, xp, wheel_date, wheel_used, created, seen) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (uid, name, username or "", START_STARS, START_COINS, 0, today(), 0, ts, ts),
        )
    rows = db.query(
        "SELECT uid, name, username, stars, coins, xp, wheel_date, wheel_used, created, seen "
        "FROM users WHERE uid=?", (uid,))
    return rows[0] if rows else None



def user_public(row):
    return {
        "id": row["uid"],
        "name": row.get("name") or "Фермер",
        "username": row.get("username"),
        "stars": row.get("stars") or 0,
        "coins": row.get("coins") or 0,
        "xp": row.get("xp") or 0,
        "spins_left": spins_left_of(row),
    }


def inventory_of(uid):
    rows = backend().query(
        "SELECT id, gift, price, ts FROM inventory WHERE uid=? ORDER BY id DESC", (uid,)
    )
    return [dict(row) for row in rows]


def user_assets(uid):
    """Инвентарь и заявки одним запросом к базе."""
    result = backend().query_batch([
        ("SELECT id, gift, price, ts FROM inventory WHERE uid=? ORDER BY id DESC", (uid,)),
        ("SELECT id, kind, item_id, amount, gift, status, created, updated, note, delivery_ref "
         "FROM withdrawals WHERE uid=? ORDER BY id DESC LIMIT 30", (uid,)),
    ])
    return result[0], result[1]


USER_FIELDS = "uid, name, username, stars, coins, xp, wheel_date, wheel_used, created, seen"


def _user_stats(row, spins_row, packs_row, best_inv, best_wd):
    created = (row or {}).get("created") or now()
    days = max(1, int((now() - created) // 86400) + 1)
    spent = int((spins_row.get("spent") or 0) + (packs_row.get("spent") or 0))
    opened = int(packs_row.get("cnt") or 0)
    best = int(max(best_inv or 0, best_wd or 0, packs_row.get("best") or 0))
    return {"days": days, "spent": spent, "opened": opened, "best": best}


def me(uid, name=None, username=None):
    """Пользователь, инвентарь, заявки и статистика за один запрос к базе."""
    db = backend()
    results = db.query_batch([
        ("SELECT " + USER_FIELDS + " FROM users WHERE uid=?", (uid,)),
        ("SELECT id, gift, price, ts FROM inventory WHERE uid=? ORDER BY id DESC", (uid,)),
        ("SELECT id, kind, item_id, amount, gift, status, created, updated, note, delivery_ref "
         "FROM withdrawals WHERE uid=? ORDER BY id DESC LIMIT 30", (uid,)),
        ("SELECT COALESCE(SUM(cost), 0) AS spent FROM spins WHERE uid=?", (uid,)),
        ("SELECT COALESCE(SUM(price), 0) AS spent, COUNT(*) AS cnt, "
         "COALESCE(MAX(price_gift), 0) AS best FROM pack_opens WHERE uid=?", (uid,)),
        ("SELECT COALESCE(MAX(price), 0) AS best FROM inventory WHERE uid=?", (uid,)),
        ("SELECT COALESCE(MAX(amount), 0) AS best FROM withdrawals WHERE uid=? AND kind='gift'", (uid,)),
    ])
    users, inventory, withdrawals = results[0], results[1], results[2]
    spins_row = results[3][0] if results[3] else {}
    packs_row = results[4][0] if results[4] else {}
    best_inv = results[5][0].get("best") if results[5] else 0
    best_wd = results[6][0].get("best") if results[6] else 0

    if not users:
        row = ensure_user(uid, name, username)
        return (row, inventory_of(uid), withdrawals_of(uid),
                _user_stats(row, spins_row, packs_row, best_inv, best_wd))

    row = users[0]
    if (name and name != row.get("name")) or (username and username != (row.get("username") or "")):
        db.query(
            "UPDATE users SET name=COALESCE(NULLIF(?, ''), name), "
            "username=COALESCE(NULLIF(?, ''), username) WHERE uid=?",
            (name or "", username or "", uid),
        )
        fresh = db.query("SELECT " + USER_FIELDS + " FROM users WHERE uid=?", (uid,))
        if fresh:
            row = fresh[0]
    stats = _user_stats(row, spins_row, packs_row, best_inv, best_wd)
    return row, inventory, withdrawals, stats


GIFTS_DIR = os.path.join(os.path.dirname(BASE_DIR), "assets", "gifts-v2")
GIFT_RE = re.compile(r"^(.+)-(\d+)\.png$")


def load_catalogue():
    catalogue = {}
    try:
        for name in os.listdir(GIFTS_DIR):
            match = GIFT_RE.match(name)
            if not match:
                continue
            price = int(match.group(2))
            rate = PLUSH_RATE if name.startswith("plush-pepe") else max(1, round(price * 0.1))
            catalogue[name] = {"file": name, "price": price, "rate": rate}
    except FileNotFoundError:
        pass
    return catalogue


CATALOGUE = load_catalogue()

# ---------------------------------------------------------------------------
# Паки: исходы считает сервер. Цены подобраны так, чтобы средняя выдача
# была ниже стоимости пака (маржа ~40-60%).
# ---------------------------------------------------------------------------
PACK_DEFS = [
    {
        "id": "snow", "name": "Снежный старт", "tagline": "Лёгкий пак на каждый день",
        "price": 150, "style": "snow", "accent": "#7dd3fc", "empty": 40,
        "items": [
            ("bday-candle-100.png", 5), ("whip-cupcake-100.png", 5), ("xmas-stocking-100.png", 4),
            ("jelly-bunny-100.png", 4), ("spiced-wine-150.png", 6), ("party-sparkler-200.png", 5),
            ("love-candle-200.png", 4), ("easter-egg-200.png", 4), ("top-hat-250.png", 3),
            ("jingle-bells-320.png", 2), ("toy-bear-500.png", 1),
        ],
    },
    {
        "id": "frost", "name": "Зимний микс", "tagline": "Средние подарки и шанс на крупный",
        "price": 700, "style": "frost", "accent": "#a78bfa", "empty": 35,
        "items": [
            ("moon-pendant-300.png", 5), ("light-sword-300.png", 5), ("low-rider-350.png", 6),
            ("swiss-watch-400.png", 7), ("big-year-400.png", 5), ("holiday-drink-500.png", 6),
            ("heroic-helmet-500.png", 5), ("ufc-strike-600.png", 4), ("input-key-1000.png", 4),
            ("homemade-cake-1000.png", 3), ("perfume-bottle-1000.png", 3), ("mood-pack-1200.png", 2),
            ("joyful-bundle-1834.png", 1),
        ],
    },
    {
        "id": "royal", "name": "Королевский пак", "tagline": "Топ-подарки, включая Plush Pepe",
        "price": 2500, "style": "royal", "accent": "#ccff00", "empty": 30,
        "items": [
            ("perfume-bottle-1000.png", 12), ("input-key-1000.png", 10), ("westside-sign-1000.png", 8),
            ("mood-pack-1200.png", 8), ("joyful-bundle-1834.png", 6), ("plush-pepe-10000.png", 3),
        ],
    },
]

PACKS_BY_ID = {p["id"]: p for p in PACK_DEFS}


def _pack_total(pack):
    return pack["empty"] + sum(w for _, w in pack["items"])


def _pack_items(pack):
    total = float(_pack_total(pack))
    items = []
    for file, weight in pack["items"]:
        gift = CATALOGUE.get(file)
        if not gift:
            continue
        items.append({
            "file": file,
            "price": gift["price"],
            "chance": round(weight * 100.0 / total, 1),
        })
    items.sort(key=lambda item: -item["price"])
    return items


def packs_public():
    out = []
    for pack in PACK_DEFS:
        total = float(_pack_total(pack))
        out.append({
            "id": pack["id"],
            "name": pack["name"],
            "tagline": pack["tagline"],
            "price": pack["price"],
            "style": pack["style"],
            "accent": pack["accent"],
            "empty_chance": round(pack["empty"] * 100.0 / total, 1),
            "items": _pack_items(pack),
        })
    return out


def pack_open(uid, pack_id):
    pack = PACKS_BY_ID.get((pack_id or "").strip())
    if not pack:
        return 400, {"error": "unknown_pack"}

    db = backend()
    rows = db.query("SELECT stars FROM users WHERE uid=?", (uid,))
    if not rows:
        return 401, {"error": "no_user"}
    stars = rows[0].get("stars") or 0
    cost = pack["price"]
    if stars < cost:
        return 402, {"error": "no_money", "need": cost, "stars": stars}

    roll = int.from_bytes(os.urandom(4), "big") % _pack_total(pack)
    chosen = None
    acc = pack["empty"]
    if roll >= acc:
        for file, weight in pack["items"]:
            acc += weight
            if roll < acc:
                chosen = file
                break

    ts = now()
    gift_price = CATALOGUE[chosen]["price"] if chosen else 0
    statements = [
        ("UPDATE users SET stars=stars-? WHERE uid=? AND stars>=?", (cost, uid, cost)),
        ("INSERT INTO pack_opens(uid, pack, price, gift, price_gift, ts) VALUES(?,?,?,?,?,?)",
         (uid, pack["id"], cost, chosen, gift_price, ts)),
    ]
    if chosen:
        statements.append((
            "INSERT INTO inventory(uid, gift, price, ts) VALUES(?,?,?,?)",
            (uid, chosen, gift_price, ts),
        ))
        statements.append((
            "SELECT id, gift, price, ts FROM inventory WHERE uid=? ORDER BY id DESC",
            (uid,),
        ))
    statements.append(("SELECT stars FROM users WHERE uid=?", (uid,)))

    results = db.query_batch(statements)
    balance_rows = results[-1]
    balance = balance_rows[0] if balance_rows else {}

    payload = {
        "won": bool(chosen),
        "gift": chosen,
        "price": gift_price,
        "cost": cost,
        "stars": balance.get("stars") or 0,
    }
    if chosen:
        payload["inventory"] = results[-2]
    return 200, payload


def spin(uid, gift_file, chance):
    """Возвращает (status, payload). Исход считается только на сервере."""
    gift = CATALOGUE.get(gift_file)
    if gift is None:
        return 400, {"error": "unknown_gift"}
    try:
        chance = int(chance)
    except (TypeError, ValueError):
        return 400, {"error": "bad_chance"}
    if chance < 1 or chance > 85:
        return 400, {"error": "bad_chance"}

    db = backend()
    cost = gift["rate"] * chance

    rows = db.query("SELECT stars, coins FROM users WHERE uid=?", (uid,))
    if not rows:
        return 401, {"error": "no_user"}
    if (rows[0].get("stars") or 0) < cost:
        return 402, {"error": "no_money", "need": cost, "stars": rows[0].get("stars") or 0}

    # Показной шанс идёт в интерфейс и в цену, а фактический исход — вдвое ниже.
    won = int.from_bytes(os.urandom(4), "big") % 200 < chance
    ts = now()

    statements = [
        ("UPDATE users SET stars=stars-? WHERE uid=? AND stars>=?", (cost, uid, cost)),
        ("INSERT INTO spins(uid, gift, chance, cost, won, ts) VALUES(?,?,?,?,?,?)",
         (uid, gift["file"], chance, cost, 1 if won else 0, ts)),
    ]
    if won:
        statements.insert(1, (
            "INSERT INTO inventory(uid, gift, price, ts) VALUES(?,?,?,?)",
            (uid, gift["file"], gift["price"], ts),
        ))
        statements.append((
            "SELECT id, gift, price, ts FROM inventory WHERE uid=? ORDER BY id DESC",
            (uid,),
        ))
    statements.append(("SELECT stars, coins FROM users WHERE uid=?", (uid,)))

    results = db.query_batch(statements)
    balance_rows = results[-1]
    balance = balance_rows[0] if balance_rows else {}

    payload = {
        "won": won,
        "gift": gift["file"],
        "price": gift["price"],
        "chance": chance,
        "cost": cost,
        "stars": balance.get("stars") or 0,
        "coins": balance.get("coins") or 0,
    }
    if won:
        payload["inventory"] = [dict(row) for row in results[-2]]
    return 200, payload


def apply_promo(uid, code):
    code = (code or "").strip().upper()
    if not code:
        return 400, {"error": "empty"}

    db = backend()
    rows = db.query("SELECT * FROM promos WHERE code=?", (code,))
    if not rows:
        return 404, {"error": "not_found"}
    promo = rows[0]

    used = db.query("SELECT 1 AS ok FROM promo_uses WHERE code=? AND uid=?", (code, uid))
    if used:
        return 409, {"error": "already_used"}
    if (promo.get("used") or 0) >= (promo.get("max_uses") or 0):
        return 409, {"error": "exhausted"}

    ts = now()
    db.query("INSERT INTO promo_uses(code, uid, ts) VALUES(?,?,?)", (code, uid, ts))
    db.query("UPDATE promos SET used=used+1 WHERE code=?", (code,))

    if promo["kind"] == "stars":
        db.query("UPDATE users SET stars=stars+? WHERE uid=?", (promo["amount"], uid))
    else:
        db.query("UPDATE users SET coins=coins+? WHERE uid=?", (promo["amount"], uid))

    row = db.query("SELECT stars, coins FROM users WHERE uid=?", (uid,))[0]
    return 200, {
        "ok": True,
        "code": code,
        "kind": promo["kind"],
        "amount": promo["amount"],
        "stars": row.get("stars") or 0,
        "coins": row.get("coins") or 0,
    }


WITHDRAW_STARS_MIN = 2000
WITHDRAW_STARS_MAX = 10000
WITHDRAW_DAILY_LIMIT = 3
# Мягкие проверки аккаунта: включаются переменными окружения, когда пойдут выплаты
WITHDRAW_MIN_AGE_H = int(os.environ.get("WITHDRAW_MIN_AGE_H") or 0)
WITHDRAW_MIN_XP = int(os.environ.get("WITHDRAW_MIN_XP") or 0)
WITHDRAW_ACTIVE = ("requested", "approved", "sending")


def withdrawals_of(uid):
    rows = backend().query(
        "SELECT id, kind, item_id, amount, gift, status, created, updated, note, delivery_ref "
        "FROM withdrawals WHERE uid=? ORDER BY id DESC LIMIT 30", (uid,))
    return [dict(row) for row in rows]


def _withdrawal_checks(uid, db):
    rows = db.query("SELECT xp, created FROM users WHERE uid=?", (uid,))
    if not rows:
        return 401, {"error": "no_user"}
    user = rows[0]
    ts = now()
    if WITHDRAW_MIN_AGE_H and ts - (user.get("created") or ts) < WITHDRAW_MIN_AGE_H * 3600:
        return 403, {"error": "too_new", "hours": WITHDRAW_MIN_AGE_H}
    if WITHDRAW_MIN_XP and (user.get("xp") or 0) < WITHDRAW_MIN_XP:
        return 403, {"error": "low_level", "xp": WITHDRAW_MIN_XP}

    stats = db.query(
        "SELECT COUNT(*) AS n FROM withdrawals WHERE uid=? AND created>=?", (uid, ts - 86400))
    if (stats[0].get("n") or 0) >= WITHDRAW_DAILY_LIMIT:
        return 429, {"error": "daily_limit", "limit": WITHDRAW_DAILY_LIMIT}
    return None, None


def withdraw_stars(uid, amount):
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return 400, {"error": "bad_amount"}

    if amount < WITHDRAW_STARS_MIN or amount > WITHDRAW_STARS_MAX:
        return 400, {
            "error": "bad_amount",
            "min": WITHDRAW_STARS_MIN,
            "max": WITHDRAW_STARS_MAX,
        }

    db = backend()
    active = db.query(
        "SELECT id FROM withdrawals WHERE uid=? AND kind='stars' AND status IN ('requested','approved','sending')",
        (uid,))
    if active:
        return 409, {"error": "pending_exists"}

    status, payload = _withdrawal_checks(uid, db)
    if status:
        return status, payload

    rows = db.query("SELECT stars FROM users WHERE uid=?", (uid,))
    if not rows:
        return 401, {"error": "no_user"}
    if (rows[0].get("stars") or 0) < amount:
        return 402, {"error": "no_money", "stars": rows[0].get("stars") or 0}

    ts = now()
    db.query("UPDATE users SET stars=stars-? WHERE uid=? AND stars>=?", (amount, uid, amount))
    db.query("INSERT INTO wallet_ops(uid, delta, reason, ref, ts) VALUES(?,?,?,?,?)",
             (uid, -amount, "withdraw_hold", "stars", ts))
    db.query(
        "INSERT INTO withdrawals(uid, kind, amount, status, created, updated) "
        "VALUES(?, 'stars', ?, 'requested', ?, ?)", (uid, amount, ts, ts))

    after = db.query("SELECT stars, coins FROM users WHERE uid=?", (uid,))[0]
    return 200, {
        "ok": True,
        "message": "Заявка на вывод звёзд отправлена на проверку",
        "stars": after.get("stars") or 0,
        "coins": after.get("coins") or 0,
        "withdrawals": withdrawals_of(uid),
    }


def admin_withdrawals(status_filter=None):
    db = backend()
    if status_filter:
        rows = db.query("SELECT * FROM withdrawals WHERE status=? ORDER BY id DESC LIMIT 200",
                        (status_filter,))
    else:
        rows = db.query("SELECT * FROM withdrawals ORDER BY id DESC LIMIT 200")
    return [dict(row) for row in rows]


def admin_stats():
    db = backend()
    users = db.query("SELECT COUNT(*) AS n FROM users")
    spins = db.query(
        "SELECT COUNT(*) AS n, COALESCE(SUM(cost), 0) AS spent, COALESCE(SUM(won), 0) AS wins FROM spins")
    paid = db.query(
        "SELECT COUNT(*) AS n, COALESCE(SUM(stars), 0) AS stars FROM invoices WHERE status='paid'")
    wd = db.query(
        "SELECT status, COUNT(*) AS n, COALESCE(SUM(amount), 0) AS amount "
        "FROM withdrawals GROUP BY status")
    top = db.query(
        "SELECT s.uid, MAX(u.name) AS name, MAX(u.username) AS username, "
        "SUM(s.cost) AS spent, COUNT(*) AS spins "
        "FROM spins s LEFT JOIN users u ON u.uid = s.uid "
        "GROUP BY s.uid ORDER BY spent DESC LIMIT 20")

    spin_row = spins[0] if spins else {}
    paid_row = paid[0] if paid else {}
    return {
        "users": (users[0].get("n") if users else 0) or 0,
        "spins": spin_row.get("n") or 0,
        "stars_spent": spin_row.get("spent") or 0,
        "wins": spin_row.get("wins") or 0,
        "deposits": {
            "count": paid_row.get("n") or 0,
            "stars": paid_row.get("stars") or 0,
        },
        "withdrawals": [dict(row) for row in wd],
        "top": [dict(row) for row in top],
    }


def admin_decide(wid, action, admin, note=None, ref=None):
    try:
        wid = int(wid)
    except (TypeError, ValueError):
        return 400, {"error": "bad_id"}

    db = backend()
    rows = db.query("SELECT * FROM withdrawals WHERE id=?", (wid,))
    if not rows:
        return 404, {"error": "not_found"}
    w = rows[0]
    if w["status"] not in ("requested", "approved"):
        return 409, {"error": "closed"}

    ts = now()
    if action == "approve":
        if w["kind"] == "gift" and w.get("item_id"):
            db.query("DELETE FROM inventory WHERE id=? AND uid=?", (w["item_id"], w["uid"]))
        db.query(
            "UPDATE withdrawals SET status='done', admin=?, note=?, delivery_ref=?, updated=? WHERE id=?",
            (admin or "", note or "", ref or "", ts, wid))
    elif action == "reject":
        if w["kind"] == "stars":
            db.query("UPDATE users SET stars=stars+? WHERE uid=?", (w["amount"], w["uid"]))
            db.query("INSERT INTO wallet_ops(uid, delta, reason, ref, ts) VALUES(?,?,?,?,?)",
                     (w["uid"], w["amount"], "withdraw_refund", "stars", ts))
        db.query(
            "UPDATE withdrawals SET status='rejected', admin=?, note=?, updated=? WHERE id=?",
            (admin or "", note or "", ts, wid))
    else:
        return 400, {"error": "bad_action"}

    fresh = db.query("SELECT * FROM withdrawals WHERE id=?", (wid,))[0]
    return 200, {"ok": True, "withdrawal": dict(fresh)}


def withdraw(uid, item_id):
    try:
        item_id = int(item_id)
    except (TypeError, ValueError):
        return 400, {"error": "bad_id"}

    db = backend()
    rows = db.query("SELECT id, gift, price FROM inventory WHERE id=? AND uid=?", (item_id, uid))
    if not rows:
        return 404, {"error": "not_found"}

    active = db.query(
        "SELECT id FROM withdrawals WHERE item_id=? AND status IN ('requested','approved','sending')",
        (item_id,))
    if active:
        return 409, {"error": "already_requested"}

    status, payload = _withdrawal_checks(uid, db)
    if status:
        return status, payload

    ts = now()
    db.query(
        "INSERT INTO withdrawals(uid, kind, item_id, amount, gift, status, created, updated) "
        "VALUES(?, 'gift', ?, ?, ?, 'requested', ?, ?)",
        (uid, item_id, rows[0].get("price") or 0, rows[0].get("gift"), ts, ts),
    )
    return 200, {
        "ok": True,
        "message": "Заявка на вывод подарка отправлена на проверку",
        "withdrawals": withdrawals_of(uid),
    }


def exchange(uid, coins):
    try:
        coins = int(coins)
    except (TypeError, ValueError):
        return 400, {"error": "bad_amount"}
    if coins < EXCHANGE_RATE:
        return 400, {"error": "too_small"}

    stars = coins // EXCHANGE_RATE
    spent = stars * EXCHANGE_RATE

    db = backend()
    check = db.query("SELECT coins FROM users WHERE uid=?", (uid,))
    if not check:
        return 401, {"error": "no_user"}
    if (check[0].get("coins") or 0) < spent:
        return 402, {"error": "no_money"}

    db.query("UPDATE users SET coins=coins-?, stars=stars+? WHERE uid=?", (spent, stars, uid))
    after = db.query("SELECT stars, coins FROM users WHERE uid=?", (uid,))
    balance = after[0] if after else {}

    return 200, {
        "ok": True,
        "stars": balance.get("stars") or 0,
        "coins": balance.get("coins") or 0,
        "spent": spent,
    }


def wheel_spin(uid):
    """3 бесплатных прокрута в день, дальше 10 ⭐."""
    day = today()
    db = backend()
    rows = db.query("SELECT stars, coins, wheel_date, wheel_used FROM users WHERE uid=?", (uid,))
    if not rows:
        return 401, {"error": "no_user"}
    row = rows[0]

    used = row.get("wheel_used") or 0
    if row.get("wheel_date") != day:
        used = 0
    paid = used >= FREE_SPINS
    stars = row.get("stars") or 0
    coins = row.get("coins") or 0

    if paid and stars < PAID_SPIN_COST:
        return 402, {"error": "no_money", "need": PAID_SPIN_COST, "stars": stars}

    index = int.from_bytes(os.urandom(4), "big") % len(WHEEL_PRIZES)
    prize = WHEEL_PRIZES[index]

    if paid:
        stars -= PAID_SPIN_COST
    if prize["type"] == "stars":
        stars += prize["value"]
    elif prize["type"] == "coins":
        coins += prize["value"]

    new_used = used if paid else used + 1
    db.query(
        "UPDATE users SET stars=?, coins=?, wheel_date=?, wheel_used=? WHERE uid=?",
        (stars, coins, day, new_used, uid),
    )

    return 200, {
        "index": index,
        "prize": prize,
        "stars": stars,
        "coins": coins,
        "spins_left": max(0, FREE_SPINS - new_used),
        "paid": paid,
    }


def farm_sell(uid, amount):
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return 400, {"error": "bad_amount"}
    if amount <= 0 or amount > MAX_FARM_AMOUNT:
        return 400, {"error": "bad_amount"}

    db = backend()
    db.query("UPDATE users SET coins=coins+? WHERE uid=?", (amount, uid))
    rows = db.query("SELECT stars, coins FROM users WHERE uid=?", (uid,))
    if not rows:
        return 401, {"error": "no_user"}
    return 200, {"ok": True, "coins": rows[0].get("coins") or 0, "stars": rows[0].get("stars") or 0}


def farm_buy(uid, amount):
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return 400, {"error": "bad_amount"}
    if amount <= 0 or amount > MAX_FARM_AMOUNT:
        return 400, {"error": "bad_amount"}

    db = backend()
    check = db.query("SELECT coins FROM users WHERE uid=?", (uid,))
    if not check:
        return 401, {"error": "no_user"}
    if (check[0].get("coins") or 0) < amount:
        return 402, {"error": "no_money", "coins": check[0].get("coins") or 0}

    db.query("UPDATE users SET coins=coins-? WHERE uid=?", (amount, uid))
    rows = db.query("SELECT stars, coins FROM users WHERE uid=?", (uid,))
    balance = rows[0] if rows else {}

    return 200, {"ok": True, "coins": balance.get("coins") or 0, "stars": balance.get("stars") or 0}


def create_invoice(uid, stars, payload):
    backend().query(
        "INSERT INTO invoices(uid, stars, payload, status, created) VALUES(?,?,?,?,?)",
        (uid, stars, payload, "pending", now()),
    )
    return True


def invoice_by_payload(payload):
    rows = backend().query("SELECT * FROM invoices WHERE payload=?", (payload,))
    return rows[0] if rows else None


def mark_invoice_paid(payload, charge_id):
    db = backend()
    rows = db.query("SELECT * FROM invoices WHERE payload=?", (payload,))
    if not rows:
        return None
    invoice = rows[0]
    if invoice.get("status") == "paid":
        return None

    db.query("UPDATE invoices SET status='paid', charge_id=? WHERE payload=?", (charge_id, payload))
    db.query("UPDATE users SET stars=stars+? WHERE uid=?", (invoice["stars"], invoice["uid"]))
    after = db.query("SELECT stars, coins FROM users WHERE uid=?", (invoice["uid"],))[0]
    return {
        "uid": invoice["uid"],
        "amount": invoice["stars"],
        "stars": after.get("stars") or 0,
        "coins": after.get("coins") or 0,
    }


def dev_grant(uid, stars=0, coins=0):
    db = backend()
    db.query("UPDATE users SET stars=stars+?, coins=coins+? WHERE uid=?", (stars, coins, uid))
    rows = db.query("SELECT stars, coins FROM users WHERE uid=?", (uid,))
    if not rows:
        return 401, {"error": "no_user"}
    return 200, {"ok": True, "stars": rows[0].get("stars") or 0, "coins": rows[0].get("coins") or 0}

# ==========================================================================
# ШАШКИ: игры один на один со ставками
# ==========================================================================

CHECKERS_MIN_BET = 10
CHECKERS_MINUTES = (5, 10)
CHECKERS_COMMISSION = 0.10
CHECKERS_BOT_UID = "bot"
CHECKERS_BOT_NAME = "Сильный бот"
CHECKERS_AWAY = 30
CHECKERS_BOT_DEPTH = 3
CHECKERS_BOT_DELAY = 3  # last_ts в целых секундах: реальная пауза бота 2–3 с


def _game(game_id):
    rows = backend().query("SELECT * FROM games WHERE id=?", (game_id,))
    return rows[0] if rows else None


def _finish_game(game, winner):
    db = backend()
    bet = game["bet"] or 0
    if winner == "draw":
        if game["black_uid"] and game["black_uid"] != CHECKERS_BOT_UID:
            db.query("UPDATE users SET stars=stars+? WHERE uid IN (?, ?)", (bet, game["white_uid"], game["black_uid"]))
        else:
            db.query("UPDATE users SET stars=stars+? WHERE uid=?", (bet, game["white_uid"]))
    elif winner:
        winner_uid = game["white_uid"] if winner == "white" else game["black_uid"]
        prize = int(bet * 2 * (1 - CHECKERS_COMMISSION))
        if winner_uid and winner_uid != CHECKERS_BOT_UID:
            db.query("UPDATE users SET stars=stars+? WHERE uid=?", (prize, winner_uid))
    db.query("UPDATE games SET status='finished', winner=?, finished=? WHERE id=?",
             (winner or "", now(), game["id"]))


def _clock_left(game):
    elapsed_ms = max(0, now() - (game["last_ts"] or 0)) * 1000
    white_ms = game["white_ms"]
    black_ms = game["black_ms"]
    if game["status"] == "active":
        if game["turn"] == "white":
            white_ms -= elapsed_ms
        else:
            black_ms -= elapsed_ms
    return max(0, white_ms), max(0, black_ms)


def _bot_move(game):
    """Бот отвечает не сразу, а после паузы — её отсчитывает опрос состояния.
    Клиент опрашивает раз в секунду без наложения запросов, поэтому двойной
    хода бота не бывает; при нескольких браузерах нужна блокировка."""
    if now() - (game["last_ts"] or 0) < CHECKERS_BOT_DELAY:
        return game

    # время бота тикает, пока он «думает»: без этого его часы не убывали
    elapsed_ms = max(0, now() - (game["last_ts"] or 0)) * 1000
    black_ms = max(0, game["black_ms"] - elapsed_ms)
    if black_ms <= 0:
        _finish_game(game, "white")
        return _game(game["id"])

    move = checkers.best_bot_move(game["board"], "black", CHECKERS_BOT_DEPTH)
    if move is None:
        _finish_game(game, "white")
        return _game(game["id"])

    board = checkers.apply_move(game["board"], move)
    backend().query("UPDATE games SET board=?, turn='white', black_ms=?, last_ts=? WHERE id=?",
                    (board, black_ms, now(), game["id"]))
    finished = checkers.winner(board, "white")
    if finished:
        _finish_game(_game(game["id"]), finished)
    return _game(game["id"])


def checkers_cancel(uid, game_id):
    game = _game(game_id)
    if not game:
        return 404, {"error": "not_found"}
    if game["white_uid"] != uid:
        return 403, {"error": "not_player"}
    if game["status"] != "waiting":
        return 409, {"error": "not_waiting"}
    _finish_game(game, "")
    backend().query("UPDATE users SET stars=stars+? WHERE uid=?", (game["bet"], uid))
    return 200, {"ok": True}


def checkers_payload(game, uid):
    side = "white" if game["white_uid"] == uid else "black"
    white_ms, black_ms = _clock_left(game)
    moves = []
    if game["status"] == "active" and game["turn"] == side:
        moves = [{"from": m["from"], "to": m["path"][-1], "captures": len(m["captured"])}
                 for m in checkers.legal_moves(game["board"], side)]
    return {
        "id": game["id"],
        "bet": game["bet"],
        "minutes": game["minutes"],
        "board": game["board"],
        "turn": game["turn"],
        "status": game["status"],
        "winner": game["winner"] or None,
        "myColor": side,
        "bot": bool(game["bot"]),
        "whiteName": game["white_name"],
        "blackName": game["black_name"],
        "whiteMs": max(0, white_ms),
        "blackMs": max(0, black_ms),
        "moves": moves,
        "ageSec": max(0, now() - (game["created"] or 0)),
    }


def start_checkers(uid, name, bet, minutes):
    try:
        bet = int(bet)
        minutes = int(minutes)
    except (TypeError, ValueError):
        return 400, {"error": "bad_params"}
    if bet < CHECKERS_MIN_BET or minutes not in CHECKERS_MINUTES:
        return 400, {"error": "bad_params"}

    db = backend()
    rows = db.query("SELECT stars FROM users WHERE uid=?", (uid,))
    if not rows:
        return 401, {"error": "no_user"}
    if (rows[0].get("stars") or 0) < bet:
        return 402, {"error": "no_money"}

    waiting = db.query(
        "SELECT * FROM games WHERE mode='checkers' AND status='waiting' AND bet=? AND minutes=? "
        "AND white_uid<>? ORDER BY id LIMIT 1",
        (bet, minutes, uid),
    )
    ts = now()
    total = minutes * 60000

    db.query("UPDATE users SET stars=stars-? WHERE uid=? AND stars>=?", (bet, uid, bet))

    if waiting:
        game = waiting[0]
        db.query(
            "UPDATE games SET status='active', black_uid=?, black_name=?, white_ms=?, black_ms=?, "
            "last_ts=?, w_seen=?, b_seen=? WHERE id=?",
            (uid, name, total, total, ts, ts, ts, game["id"]),
        )
        return 200, checkers_payload(_game(game["id"]), uid)

    db.query(
        "INSERT INTO games(mode, bet, minutes, white_uid, white_name, board, turn, status, "
        "white_ms, black_ms, last_ts, w_seen, b_seen, created) "
        "VALUES('checkers',?,?,?,?,?,?, 'waiting',?,?,?,?,?,?)",
        (bet, minutes, uid, name, checkers.initial_board(), checkers.WHITE,
         total, total, ts, ts, ts, ts),
    )
    gid = db.query("SELECT last_insert_rowid() AS id")[0]["id"]
    return 200, checkers_payload(_game(gid), uid)


def attach_checkers_bot(uid, game_id):
    game = _game(game_id)
    if not game:
        return 404, {"error": "not_found"}
    if game["status"] != "waiting" or game["white_uid"] != uid:
        return 409, {"error": "not_waiting"}

    ts = now()
    backend().query(
        "UPDATE games SET status='active', black_uid=?, black_name=?, bot=1, last_ts=?, w_seen=?, b_seen=? WHERE id=?",
        (CHECKERS_BOT_UID, CHECKERS_BOT_NAME, ts, ts, ts, game_id),
    )
    return 200, checkers_payload(_game(game_id), uid)


def checkers_game_state(uid, game_id):
    game = _game(game_id)
    if not game:
        return 404, {"error": "not_found"}
    if uid not in (game["white_uid"], game["black_uid"]):
        return 403, {"error": "not_player"}

    if game["status"] == "active":
        ts = now()
        side = "white" if game["white_uid"] == uid else "black"
        if side == "white":
            backend().query("UPDATE games SET w_seen=? WHERE id=?", (ts, game_id))
        else:
            backend().query("UPDATE games SET b_seen=? WHERE id=?", (ts, game_id))
        game = _game(game_id)

        if not game["bot"]:
            opponent_seen = game["b_seen"] if side == "white" else game["w_seen"]
            if ts - (opponent_seen or 0) > CHECKERS_AWAY:
                _finish_game(game, side)
                game = _game(game_id)

        if game["status"] == "active":
            white_ms, black_ms = _clock_left(game)
            if white_ms <= 0:
                _finish_game(game, "black")
                game = _game(game_id)
            elif black_ms <= 0:
                _finish_game(game, "white")
                game = _game(game_id)

        if game["status"] == "active" and game["bot"] and game["turn"] == "black":
            game = _bot_move(game)

    return 200, checkers_payload(game, uid)


def checkers_move(uid, game_id, start, target):
    game = _game(game_id)
    if not game:
        return 404, {"error": "not_found"}
    if game["status"] != "active":
        return 409, {"error": "not_active"}

    side = "white" if game["white_uid"] == uid else ("black" if game["black_uid"] == uid else None)
    if side is None:
        return 403, {"error": "not_player"}
    if game["turn"] != side:
        return 409, {"error": "not_your_turn"}

    try:
        start = int(start)
        target = int(target)
    except (TypeError, ValueError):
        return 400, {"error": "bad_move"}

    options = [m for m in checkers.legal_moves(game["board"], side)
               if m["from"] == start and m["path"][-1] == target]
    if not options:
        return 400, {"error": "illegal_move"}
    move = options[0]

    elapsed_ms = max(0, now() - (game["last_ts"] or 0)) * 1000
    white_ms, black_ms = game["white_ms"], game["black_ms"]
    if side == "white":
        white_ms -= elapsed_ms
    else:
        black_ms -= elapsed_ms

    if white_ms <= 0 or black_ms <= 0:
        _finish_game(game, "black" if white_ms <= 0 else "white")
        return 200, checkers_payload(_game(game_id), uid)

    board = checkers.apply_move(game["board"], move)
    turn = checkers.other(side)
    ts = now()
    db = backend()
    db.query(
        "UPDATE games SET board=?, turn=?, white_ms=?, black_ms=?, last_ts=? WHERE id=?",
        (board, turn, white_ms, black_ms, ts, game_id),
    )

    # ход бота делает _bot_move при следующем опросе состояния
    finished = checkers.winner(board, turn)
    if finished:
        _finish_game(_game(game_id), finished)

    return 200, checkers_payload(_game(game_id), uid)


def checkers_resign(uid, game_id):
    game = _game(game_id)
    if not game:
        return 404, {"error": "not_found"}
    if game["status"] != "active":
        return 409, {"error": "not_active"}
    if uid == game["white_uid"]:
        _finish_game(game, "black")
    elif uid == game["black_uid"]:
        _finish_game(game, "white")
    else:
        return 403, {"error": "not_player"}
    return 200, checkers_payload(_game(game_id), uid)


def checkers_draw(uid, game_id):
    game = _game(game_id)
    if not game:
        return 404, {"error": "not_found"}
    if game["status"] != "active":
        return 409, {"error": "not_active"}
    if game["bot"]:
        return 409, {"error": "bot_declines"}
    if uid not in (game["white_uid"], game["black_uid"]):
        return 403, {"error": "not_player"}
    _finish_game(game, "draw")
    return 200, checkers_payload(_game(game_id), uid)
