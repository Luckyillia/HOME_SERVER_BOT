"""SQLite: тонкие обёртки и схема."""
import sqlite3

from .config import DB_PATH


def q(sql, params=()):
    conn = sqlite3.connect(DB_PATH, timeout=10)
    try:
        rows = conn.execute(sql, params).fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


def ex(sql, params=()):
    """Возвращает (lastrowid, rowcount)."""
    conn = sqlite3.connect(DB_PATH, timeout=10)
    try:
        cur = conn.execute(sql, params)
        conn.commit()
        return cur.lastrowid, cur.rowcount
    finally:
        conn.close()


def get_setting(key, default=None):
    r = q("SELECT v FROM settings WHERE k=?", (key,))
    return r[0][0] if r else default


def set_setting(key, value):
    ex("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, str(value)))


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS metrics(
        ts INTEGER PRIMARY KEY, cpu REAL, ram REAL, temp REAL, disk REAL);
    CREATE TABLE IF NOT EXISTS notes(
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, text TEXT);
    CREATE TABLE IF NOT EXISTS todos(
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, text TEXT, done INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS reminders(
        id INTEGER PRIMARY KEY AUTOINCREMENT, due INTEGER, text TEXT, sent INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS devices(
        mac TEXT PRIMARY KEY, ip TEXT, first_seen INTEGER, last_seen INTEGER);
    CREATE TABLE IF NOT EXISTS device_names(
        mac TEXT PRIMARY KEY, name TEXT);
    CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);

    -- мониторинг (Uptime Kuma)
    CREATE TABLE IF NOT EXISTS monitors(
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, kind TEXT, target TEXT,
        link TEXT DEFAULT '', enabled INTEGER DEFAULT 1,
        state INTEGER, since INTEGER, fails INTEGER DEFAULT 0, ssl_days INTEGER);
    CREATE TABLE IF NOT EXISTS heartbeats(
        monitor_id INTEGER, ts INTEGER, ok INTEGER, ms INTEGER, msg TEXT);
    CREATE INDEX IF NOT EXISTS hb_idx ON heartbeats(monitor_id, ts);
    CREATE TABLE IF NOT EXISTS incidents(
        id INTEGER PRIMARY KEY AUTOINCREMENT, monitor_id INTEGER, start INTEGER,
        end INTEGER, msg TEXT);

    -- Minecraft: события и сессии игроков
    CREATE TABLE IF NOT EXISTS mc_events(
        ts INTEGER, server TEXT, kind TEXT, player TEXT, detail TEXT);
    CREATE INDEX IF NOT EXISTS mc_events_idx ON mc_events(server, ts);
    CREATE TABLE IF NOT EXISTS mc_sessions(
        id INTEGER PRIMARY KEY AUTOINCREMENT, server TEXT, player TEXT, joined INTEGER, left INTEGER);
    CREATE INDEX IF NOT EXISTS mc_sessions_idx ON mc_sessions(server, left);

    -- обновления образов (Diun)
    CREATE TABLE IF NOT EXISTS image_state(
        image TEXT PRIMARY KEY, remote TEXT, notified TEXT, checked INTEGER,
        outdated INTEGER, error TEXT);
    """)
    try:
        conn.execute("ALTER TABLE devices ADD COLUMN last_seen INTEGER")
    except sqlite3.OperationalError:
        pass  # колонка уже есть
    conn.commit()
    conn.close()
