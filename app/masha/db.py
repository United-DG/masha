import json
import sqlite3
import threading
from datetime import datetime, timezone

from . import config

_lock = threading.Lock()
_conn = None


def conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(config.DB_FILE, check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        init(_conn)
    return _conn


def init(db: sqlite3.Connection):
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL, role TEXT NOT NULL,
            content TEXT NOT NULL, ts TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE INDEX IF NOT EXISTS idx_chat ON messages (chat_id, id);
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS summaries (
            chat_id INTEGER PRIMARY KEY, summary TEXT NOT NULL,
            upto_id INTEGER NOT NULL DEFAULT 0, ts TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS facts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL,
            fact TEXT NOT NULL, ts TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT DEFAULT CURRENT_TIMESTAMP,
            actor TEXT NOT NULL, action TEXT NOT NULL, detail TEXT, result TEXT);
        CREATE TABLE IF NOT EXISTS approvals (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT DEFAULT CURRENT_TIMESTAMP,
            kind TEXT NOT NULL, payload TEXT NOT NULL, description TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending', expires_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            type TEXT NOT NULL, payload TEXT NOT NULL,
            schedule TEXT NOT NULL, next_run TEXT, last_run TEXT,
            missed_policy TEXT NOT NULL DEFAULT 'skip',
            enabled INTEGER NOT NULL DEFAULT 1,
            created TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS job_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER NOT NULL,
            scheduled_for TEXT NOT NULL, started TEXT, finished TEXT,
            status TEXT NOT NULL, detail TEXT,
            UNIQUE(job_id, scheduled_for));
        CREATE TABLE IF NOT EXISTS usage (
            day TEXT PRIMARY KEY, tokens INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS rate (
            chat_id INTEGER NOT NULL, hour TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (chat_id, hour));
        CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(path, content);
        """
    )
    db.commit()


def execute(sql, params=()):
    with _lock:
        cur = conn().execute(sql, params)
        conn().commit()
        return cur


def query(sql, params=()):
    with _lock:
        return conn().execute(sql, params).fetchall()


def query1(sql, params=()):
    rows = query(sql, params)
    return rows[0] if rows else None


# ---- settings ----
def get_setting(key, default=None):
    row = query1("SELECT value FROM settings WHERE key=?", (key,))
    return row["value"] if row else default


def set_setting(key, value):
    execute("INSERT OR REPLACE INTO settings (key,value) VALUES (?,?)", (key, str(value)))


# ---- messages / memory ----
KEEP_PER_CHAT = 500


def remember(chat_id, role, content):
    execute("INSERT INTO messages (chat_id,role,content) VALUES (?,?,?)",
            (chat_id, role, content))
    execute(
        """DELETE FROM messages WHERE chat_id=? AND id NOT IN
           (SELECT id FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT ?)""",
        (chat_id, chat_id, KEEP_PER_CHAT))


def recent(chat_id, limit=16):
    rows = query("SELECT id,role,content FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT ?",
                 (chat_id, limit))
    return list(reversed(rows))


def get_summary(chat_id):
    return query1("SELECT summary,upto_id FROM summaries WHERE chat_id=?", (chat_id,))


def set_summary(chat_id, summary, upto_id):
    execute("INSERT OR REPLACE INTO summaries (chat_id,summary,upto_id,ts) VALUES (?,?,?,CURRENT_TIMESTAMP)",
            (chat_id, summary, upto_id))


def messages_since(chat_id, after_id, limit=200):
    return query("SELECT id,role,content FROM messages WHERE chat_id=? AND id>? ORDER BY id LIMIT ?",
                 (chat_id, after_id, limit))


def add_fact(chat_id, fact):
    execute("INSERT INTO facts (chat_id,fact) VALUES (?,?)", (chat_id, fact))


def facts(chat_id, limit=30):
    return [r["fact"] for r in query(
        "SELECT fact FROM facts WHERE chat_id=? ORDER BY id DESC LIMIT ?", (chat_id, limit))]


# ---- audit / usage / rate ----
def audit(actor, action, detail="", result=""):
    execute("INSERT INTO audit (actor,action,detail,result) VALUES (?,?,?,?)",
            (actor, action, str(detail)[:2000], str(result)[:2000]))


def recent_audit(limit=10):
    return query("SELECT ts,actor,action,detail,result FROM audit ORDER BY id DESC LIMIT ?", (limit,))


def add_usage(tokens):
    day = datetime.now(config.TZ).strftime("%Y-%m-%d")
    execute("INSERT INTO usage (day,tokens) VALUES (?,?) ON CONFLICT(day) DO UPDATE SET tokens=tokens+excluded.tokens",
            (day, int(tokens or 0)))


def usage_today():
    day = datetime.now(config.TZ).strftime("%Y-%m-%d")
    row = query1("SELECT tokens FROM usage WHERE day=?", (day,))
    return row["tokens"] if row else 0


def rate_hit(chat_id, limit_per_hour=20):
    hour = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H")
    execute("INSERT INTO rate (chat_id,hour,n) VALUES (?,?,1) ON CONFLICT(chat_id,hour) DO UPDATE SET n=n+1",
            (chat_id, hour))
    row = query1("SELECT n FROM rate WHERE chat_id=? AND hour=?", (chat_id, hour))
    return row["n"] > limit_per_hour


# ---- approvals ----
def create_approval(kind, payload: dict, description, ttl_minutes=10):
    from datetime import timedelta
    expires = (datetime.now(timezone.utc) + timedelta(minutes=ttl_minutes)).isoformat()
    cur = execute("INSERT INTO approvals (kind,payload,description,expires_at) VALUES (?,?,?,?)",
                  (kind, json.dumps(payload), description, expires))
    return cur.lastrowid


def get_approval(aid):
    return query1("SELECT * FROM approvals WHERE id=?", (aid,))


def set_approval_status(aid, status):
    execute("UPDATE approvals SET status=? WHERE id=?", (status, aid))
