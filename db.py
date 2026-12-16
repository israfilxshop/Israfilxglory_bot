"""SQLite ডাটাবেস: ইউজার, ক্রেডিট, গ্রুপ, লেজার (হিসাবের খাতা) ও কথোপকথনের অবস্থা।"""
import json
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    tg_id      INTEGER PRIMARY KEY,
    username   TEXT,
    first_name TEXT,
    last_name  TEXT,
    basic      INTEGER NOT NULL DEFAULT 0 CHECK (basic >= 0),
    premium    INTEGER NOT NULL DEFAULT 0 CHECK (premium >= 0),
    banned     INTEGER NOT NULL DEFAULT 0,
    verified   INTEGER NOT NULL DEFAULT 0,
    joined_at  REAL NOT NULL,
    last_seen  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS groups (
    group_id   TEXT PRIMARY KEY,
    tg_id      INTEGER NOT NULL,
    clan_id    TEXT NOT NULL,
    region     TEXT NOT NULL,
    tier       TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'running',
    deleted    INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_groups_user ON groups(tg_id);
CREATE TABLE IF NOT EXISTS ledger (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id   INTEGER NOT NULL,
    kind    TEXT NOT NULL,
    basic   INTEGER NOT NULL,
    premium INTEGER NOT NULL,
    note    TEXT,
    ts      REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS state (
    tg_id INTEGER PRIMARY KEY,
    name  TEXT NOT NULL,
    data  TEXT NOT NULL DEFAULT '{}'
);
"""


class DB:
    def __init__(self, path):
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.executescript(SCHEMA)
            self._migrate()

    def _migrate(self):
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(users)")}
        if "verified" not in cols:
            self.conn.execute("ALTER TABLE users ADD COLUMN verified INTEGER NOT NULL DEFAULT 0")

    # ---- ব্যাকআপ / রিস্টোর ----
    def backup_to(self, path):
        dst = sqlite3.connect(path)
        try:
            with self.lock:
                self.conn.backup(dst)
        finally:
            dst.close()

    def restore_from(self, path):
        """ব্যাকআপ ফাইল যাচাই করে বর্তমান ডাটাবেসের জায়গায় বসায়। ফাইল ভুল হলে ValueError।"""
        src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"users", "groups", "ledger"} <= tables:
                raise ValueError("এটি এই বটের ব্যাকআপ ফাইল নয়")
            src.execute("SELECT COUNT(*) FROM users").fetchone()
            with self.lock:
                src.backup(self.conn)
                self.conn.execute("PRAGMA journal_mode=WAL")
                self.conn.executescript(SCHEMA)
                self._migrate()
        except sqlite3.DatabaseError:
            raise ValueError("ফাইলটি পড়া যায়নি") from None
        finally:
            src.close()

    # ---- নিম্নস্তরের সাহায্যকারী ----
    def all(self, sql, args=()):
        with self.lock:
            return self.conn.execute(sql, args).fetchall()

    def one(self, sql, args=()):
        with self.lock:
            return self.conn.execute(sql, args).fetchone()

    def run(self, sql, args=()):
        with self.lock:
            return self.conn.execute(sql, args).rowcount

    # ---- ইউজার ----
    def upsert_user(self, f):
        now = time.time()
        with self.lock:
            self.conn.execute(
                """INSERT INTO users(tg_id, username, first_name, last_name, joined_at, last_seen)
                   VALUES(?,?,?,?,?,?)
                   ON CONFLICT(tg_id) DO UPDATE SET username=excluded.username,
                   first_name=excluded.first_name, last_name=excluded.last_name, last_seen=excluded.last_seen""",
                (f["id"], f.get("username"), f.get("first_name"), f.get("last_name"), now, now),
            )
            return self.user(f["id"])

    def user(self, uid):
        return self.one("SELECT * FROM users WHERE tg_id=?", (uid,))

    def find_user(self, q):
        q = q.strip()
        if q.lstrip("-").isdigit():
            return self.user(int(q))
        return self.one("SELECT * FROM users WHERE lower(username)=lower(?)", (q.lstrip("@"),))

    def set_ban(self, uid, flag):
        self.run("UPDATE users SET banned=? WHERE tg_id=?", (1 if flag else 0, uid))

    def set_verified(self, uid, flag):
        self.run("UPDATE users SET verified=? WHERE tg_id=?", (1 if flag else 0, uid))

    # ---- সেটিংস (এডমিন প্যানেল থেকে বদলানো যায়) ----
    def get_setting(self, k):
        r = self.one("SELECT v FROM settings WHERE k=?", (k,))
        return r["v"] if r else None

    def set_setting(self, k, v):
        self.run("INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)", (k, str(v)))

    def del_setting(self, k):
        self.run("DELETE FROM settings WHERE k=?", (k,))

    def count_users(self):
        return self.one("SELECT COUNT(*) c FROM users")["c"]

    def users_page(self, offset, limit):
        return self.all("SELECT * FROM users ORDER BY joined_at DESC LIMIT ? OFFSET ?", (limit, offset))

    def all_user_ids(self):
        return [r["tg_id"] for r in self.all("SELECT tg_id FROM users WHERE banned=0")]

    # ---- ক্রেডিট (পরমাণু-স্তরে নিরাপদ: কখনো ঋণাত্মক হবে না) ----
    def adjust(self, uid, basic, premium, kind, note=""):
        with self.lock:
            n = self.conn.execute(
                "UPDATE users SET basic=basic+?, premium=premium+? WHERE tg_id=? AND basic+?>=0 AND premium+?>=0",
                (basic, premium, uid, basic, premium),
            ).rowcount
            if n:
                self.conn.execute(
                    "INSERT INTO ledger(tg_id,kind,basic,premium,note,ts) VALUES(?,?,?,?,?,?)",
                    (uid, kind, basic, premium, note, time.time()),
                )
            return bool(n)

    # ---- গ্রুপ ----
    def add_group(self, gid, uid, clan, region, tier):
        self.run(
            "INSERT OR REPLACE INTO groups(group_id,tg_id,clan_id,region,tier,status,created_at) VALUES(?,?,?,?,?, 'running', ?)",
            (gid, uid, clan, region, tier, time.time()),
        )

    def group(self, gid):
        return self.one("SELECT * FROM groups WHERE group_id=?", (gid,))

    def user_groups(self, uid, limit=20):
        return self.all(
            "SELECT * FROM groups WHERE tg_id=? AND deleted=0 ORDER BY created_at DESC LIMIT ?", (uid, limit)
        )

    def active_groups(self):
        return self.all("SELECT * FROM groups WHERE deleted=0")

    def running_count(self, uid):
        return self.one(
            "SELECT COUNT(*) c FROM groups WHERE tg_id=? AND deleted=0 AND status='running'", (uid,)
        )["c"]

    def set_group_status(self, gid, status, deleted=None):
        if deleted is None:
            self.run("UPDATE groups SET status=? WHERE group_id=?", (status, gid))
        else:
            self.run("UPDATE groups SET status=?, deleted=? WHERE group_id=?", (status, int(deleted), gid))

    def groups_page(self, offset, limit):
        return self.all(
            "SELECT * FROM groups WHERE deleted=0 ORDER BY created_at DESC LIMIT ? OFFSET ?", (limit, offset)
        )

    def count_groups(self):
        return self.one("SELECT COUNT(*) c FROM groups WHERE deleted=0")["c"]

    # ---- কথোপকথনের অবস্থা ----
    def set_state(self, uid, name, data=None):
        self.run("INSERT OR REPLACE INTO state(tg_id,name,data) VALUES(?,?,?)", (uid, name, json.dumps(data or {})))

    def get_state(self, uid):
        r = self.one("SELECT name,data FROM state WHERE tg_id=?", (uid,))
        return (r["name"], json.loads(r["data"])) if r else None

    def clear_state(self, uid):
        self.run("DELETE FROM state WHERE tg_id=?", (uid,))

    # ---- পরিসংখ্যান ----
    def stats(self):
        day = time.time() - 86400
        o = self.one
        return {
            "users": self.count_users(),
            "banned": o("SELECT COUNT(*) c FROM users WHERE banned=1")["c"],
            "verified": o("SELECT COUNT(*) c FROM users WHERE verified=1")["c"],
            "new_today": o("SELECT COUNT(*) c FROM users WHERE joined_at>?", (day,))["c"],
            "active_today": o("SELECT COUNT(*) c FROM users WHERE last_seen>?", (day,))["c"],
            "launched": o("SELECT COUNT(*) c FROM groups")["c"],
            "launched_today": o("SELECT COUNT(*) c FROM groups WHERE created_at>?", (day,))["c"],
            "running": o("SELECT COUNT(*) c FROM groups WHERE deleted=0 AND status='running'")["c"],
            "basic_held": o("SELECT COALESCE(SUM(basic),0) c FROM users")["c"],
            "premium_held": o("SELECT COALESCE(SUM(premium),0) c FROM users")["c"],
        }
