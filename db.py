"""Firebase Realtime Database persistence for ISRAFILXGLORY.

This module keeps the method interface used by bot.py while storing records in
Firebase Realtime Database. All writes are performed through RTDB transactions
on the application's root node so related ledger/operation changes stay together.
"""
import json
import os
import re
import time
import uuid
import threading
from copy import deepcopy

import firebase_admin
from firebase_admin import credentials, db as firebase_db


class DB:
    def __init__(self):
        database_url = os.getenv("FIREBASE_DATABASE_URL", "").strip()
        credential_path = os.getenv(
            "FIREBASE_SERVICE_ACCOUNT_FILE",
            "/etc/secrets/firebase-service-account.json",
        ).strip()
        if not database_url:
            raise RuntimeError("Missing FIREBASE_DATABASE_URL environment variable")
        if not credential_path or not os.path.isfile(credential_path):
            raise RuntimeError(
                "Firebase service-account JSON file not found. Add it in Render Secret Files "
                "and set FIREBASE_SERVICE_ACCOUNT_FILE to its runtime path."
            )

        try:
            firebase_admin.get_app()
        except ValueError:
            cred = credentials.Certificate(credential_path)
            firebase_admin.initialize_app(cred, {"databaseURL": database_url})

        self.root = firebase_db.reference("/israfilxglory")
        self.lock = threading.RLock()
        if self.root.get() is None:
            self.root.set({"tables": {}, "counters": {}})

    @staticmethod
    def _blank():
        return {"tables": {}, "counters": {}}

    @staticmethod
    def _table(data, name):
        data.setdefault("tables", {})
        return data["tables"].setdefault(name, {})

    @staticmethod
    def _key(value):
        # Firebase keys cannot contain . $ # [ ] or /
        return re.sub(r"[.$#\[\]/]", "_", str(value))

    @staticmethod
    def _next_id(data, table):
        data.setdefault("counters", {})
        n = int(data["counters"].get(table, 0)) + 1
        data["counters"][table] = n
        return str(n)

    def _read(self):
        return self.root.get() or self._blank()

    def _change(self, callback):
        with self.lock:
            result = {"value": None}
            def update(current):
                current = current or self._blank()
                current.setdefault("tables", {})
                current.setdefault("counters", {})
                result["value"] = callback(current)
                return current
            self.root.transaction(update)
            return result["value"]

    def user(self, u):
        return self._read().get("tables", {}).get("users", {}).get(str(int(u)))

    def upsert(self, f):
        now = time.time(); uid = str(int(f["id"]))
        def work(d):
            users = self._table(d, "users")
            old = users.get(uid, {})
            users[uid] = {
                "tg_id": int(uid), "username": f.get("username"),
                "first_name": f.get("first_name"), "last_name": f.get("last_name"),
                "banned": int(old.get("banned", 0)),
                "joined_at": old.get("joined_at", now), "last_seen": now,
                "basic": int(old.get("basic", 0)), "premium": int(old.get("premium", 0)),
            }
            roles = self._table(d, "roles")
            roles.setdefault(uid, {"tg_id": int(uid), "role": "user", "permissions": "[]"})
        self._change(work)

    def balance(self, u):
        r = self.user(u)
        return (int(r.get("basic", 0)), int(r.get("premium", 0))) if r else (0, 0)

    def adjust(self, u, b, p, kind, note=""):
        now = time.time(); uid = str(int(u)); b = int(b); p = int(p)
        def work(d):
            user = self._table(d, "users").get(uid)
            if not user: raise ValueError("User not found")
            nb = int(user.get("basic", 0)) + b; np = int(user.get("premium", 0)) + p
            if nb < 0 or np < 0: raise ValueError("Insufficient user credits")
            user["basic"], user["premium"] = nb, np
            lid = self._next_id(d, "ledger")
            self._table(d, "ledger")[lid] = {"id": int(lid), "tg_id": int(uid), "basic_delta": b,
                "premium_delta": p, "kind": kind, "note": note, "created_at": now}
            return nb, np
        return self._change(work)

    def reserve(self, u, kind, b, p, detail=""):
        op = uuid.uuid4().hex; now = time.time(); uid = str(int(u)); b = int(b); p = int(p)
        def work(d):
            user = self._table(d, "users").get(uid)
            if not user: raise ValueError("User not found")
            if int(user.get("basic", 0)) < b or int(user.get("premium", 0)) < p:
                raise ValueError("Insufficient bot balance")
            user["basic"] = int(user.get("basic", 0)) - b
            user["premium"] = int(user.get("premium", 0)) - p
            lid = self._next_id(d, "ledger")
            self._table(d, "ledger")[lid] = {"id": int(lid), "tg_id": int(uid), "basic_delta": -b,
                "premium_delta": -p, "kind": kind + "_reserved", "note": detail, "created_at": now}
            self._table(d, "operations")[op] = {"op_id": op, "tg_id": int(uid), "kind": kind,
                "basic": b, "premium": p, "status": "pending", "detail": detail,
                "created_at": now, "updated_at": now}
        self._change(work)
        return op

    def begin_inbound(self, u, kind, detail=""):
        op = uuid.uuid4().hex; now = time.time(); uid = str(int(u))
        def work(d):
            self._table(d, "operations")[op] = {"op_id": op, "tg_id": int(uid), "kind": kind,
                "basic": 0, "premium": 0, "status": "pending", "detail": detail,
                "created_at": now, "updated_at": now}
        self._change(work); return op

    def credit_inbound(self, op, b, p, detail="", kind="coupon_redeemed"):
        now = time.time(); b = int(b); p = int(p)
        def work(d):
            operations = self._table(d, "operations"); r = operations.get(str(op))
            if not r or r.get("status") != "pending": return False
            uid = str(int(r["tg_id"])); user = self._table(d, "users").setdefault(uid, {"tg_id": int(uid), "basic": 0, "premium": 0})
            user["basic"] = int(user.get("basic", 0)) + b
            user["premium"] = int(user.get("premium", 0)) + p
            lid = self._next_id(d, "ledger")
            self._table(d, "ledger")[lid] = {"id": int(lid), "tg_id": int(uid), "basic_delta": b,
                "premium_delta": p, "kind": kind, "note": detail, "created_at": now}
            r.update({"basic": b, "premium": p, "status": "success", "detail": detail, "updated_at": now})
            return True
        return self._change(work)

    def finish(self, op, status, detail=""):
        now = time.time()
        def work(d):
            r = self._table(d, "operations").get(str(op))
            if r: r.update({"status": status, "detail": detail, "updated_at": now})
        self._change(work)

    def rollback_operation(self, op, detail=""):
        now = time.time()
        def work(d):
            r = self._table(d, "operations").get(str(op))
            if not r or r.get("status") != "pending": return False
            uid = str(int(r["tg_id"])); user = self._table(d, "users").get(uid)
            if not user: raise ValueError("User not found during rollback")
            b, p = int(r.get("basic", 0)), int(r.get("premium", 0))
            user["basic"] = int(user.get("basic", 0)) + b
            user["premium"] = int(user.get("premium", 0)) + p
            lid = self._next_id(d, "ledger")
            self._table(d, "ledger")[lid] = {"id": int(lid), "tg_id": int(uid), "basic_delta": b,
                "premium_delta": p, "kind": r.get("kind", "operation") + "_rollback", "note": detail, "created_at": now}
            r.update({"status": "failed", "detail": detail, "updated_at": now})
            return True
        return self._change(work)

    def role(self, u):
        r = self._read().get("tables", {}).get("roles", {}).get(str(int(u)))
        return (r.get("role", "user"), json.loads(r.get("permissions", "[]"))) if r else ("user", [])

    def set_role(self, u, role, perms=None):
        uid = str(int(u)); record = {"tg_id": int(uid), "role": role, "permissions": json.dumps(perms or [])}
        self._change(lambda d: self._table(d, "roles").__setitem__(uid, record))

    def allowed(self, u, perm, owner):
        if int(u) == int(owner) and owner: return True
        role, perms = self.role(u)
        return role in ("admin", "reseller") and (perm in perms or "*" in perms)

    def setting(self, k, default=""):
        return self._read().get("tables", {}).get("settings", {}).get(self._key(k), {}).get("v", default)

    def set_setting(self, k, v):
        self._change(lambda d: self._table(d, "settings").__setitem__(self._key(k), {"k": k, "v": str(v)}))

    def state(self, u):
        r = self._read().get("tables", {}).get("state", {}).get(str(int(u)))
        return (r.get("step"), json.loads(r.get("data", "{}"))) if r else (None, {})

    def set_state(self, u, s, d=None):
        uid = str(int(u)); record = {"tg_id": int(uid), "step": s, "data": json.dumps(d or {})}
        self._change(lambda root: self._table(root, "state").__setitem__(uid, record))

    def clear_state(self, u):
        self._change(lambda d: self._table(d, "state").pop(str(int(u)), None))

    def ledger(self, u, limit=10):
        rows = [r for r in self._read().get("tables", {}).get("ledger", {}).values() if int(r.get("tg_id", 0)) == int(u)]
        return sorted(rows, key=lambda x: int(x.get("id", 0)), reverse=True)[:int(limit)]

    def save_coupon(self, u, code, b, p, kind, status="active"):
        now = time.time(); uid = str(int(u)); key = self._key(f"{uid}_{kind}_{code}")
        record = {"tg_id": int(uid), "code": str(code), "basic": int(b), "premium": int(p),
                  "kind": kind, "status": status, "created_at": now}
        self._change(lambda d: self._table(d, "coupon_records").setdefault(key, record))

    def coupons_for(self, u):
        rows = [r for r in self._read().get("tables", {}).get("coupon_records", {}).values() if int(r.get("tg_id", 0)) == int(u)]
        return sorted(rows, key=lambda x: x.get("created_at", 0), reverse=True)[:50]

    def coupon_status(self, u, code, kind, status):
        def work(d):
            for r in self._table(d, "coupon_records").values():
                if int(r.get("tg_id", 0)) == int(u) and r.get("code") == str(code) and r.get("kind") == kind:
                    r["status"] = status
        self._change(work)

    def add_group(self, u, gid, details):
        uid = str(int(u)); key = self._key(f"{uid}_{gid}")
        record = {"tg_id": int(uid), "group_id": str(gid), "details": json.dumps(details, ensure_ascii=False), "created_at": time.time()}
        self._change(lambda d: self._table(d, "user_groups").setdefault(key, record))

    def groups_for(self, u):
        rows = [r for r in self._read().get("tables", {}).get("user_groups", {}).values() if int(r.get("tg_id", 0)) == int(u)]
        return sorted(rows, key=lambda x: x.get("created_at", 0), reverse=True)

    def owns_group(self, u, gid):
        return any(str(r.get("group_id")) == str(gid) for r in self.groups_for(u))

    def remove_group(self, u, gid):
        def work(d):
            table = self._table(d, "user_groups")
            for k, r in list(table.items()):
                if int(r.get("tg_id", 0)) == int(u) and str(r.get("group_id")) == str(gid): table.pop(k, None)
        self._change(work)

    def user_ids(self):
        return [int(r["tg_id"]) for r in self._read().get("tables", {}).get("users", {}).values() if not int(r.get("banned", 0))]

    def ban(self, u, flag):
        def work(d):
            r = self._table(d, "users").get(str(int(u)))
            if r: r["banned"] = int(flag)
        self._change(work)

    def operations_pending(self):
        rows = [r for r in self._read().get("tables", {}).get("operations", {}).values() if r.get("status") in ("pending", "uncertain")]
        return sorted(rows, key=lambda x: x.get("created_at", 0))

    # Small SQL-compatibility surface retained for the five legacy bot.py calls.
    def one(self, query, args=()):
        q = " ".join(query.lower().split())
        tables = self._read().get("tables", {})
        if "from operations where op_id=?" in q:
            return tables.get("operations", {}).get(str(args[0]))
        if "from coupon_records where tg_id=?" in q:
            uid, code, kind = int(args[0]), str(args[1]), args[2]
            status = args[3] if len(args) > 3 else ("active" if "status='active'" in q else None)
            for r in tables.get("coupon_records", {}).values():
                if int(r.get("tg_id", 0)) == uid and r.get("code") == code and r.get("kind") == kind and (status is None or r.get("status") == status):
                    return r
            return None
        raise NotImplementedError("Unsupported database query: " + query)

    def all(self, query, args=()):
        q = " ".join(query.lower().split())
        if "from users" in q:
            rows = list(self._read().get("tables", {}).get("users", {}).values())
            rows.sort(key=lambda x: x.get("joined_at", 0), reverse=True)
            return [{k: r.get(k) for k in ("tg_id", "username", "first_name")} for r in rows]
        raise NotImplementedError("Unsupported database query: " + query)

    def run(self, query, args=()):
        q = " ".join(query.lower().split())
        if q.startswith("delete from user_groups where group_id=?"):
            gid = str(args[0])
            def work(d):
                t = self._table(d, "user_groups")
                for k, r in list(t.items()):
                    if str(r.get("group_id")) == gid: t.pop(k, None)
            self._change(work); return None
        if q.startswith("update coupon_records set basic=?,premium=?,status='redeemed'"):
            b, p, uid, code, kind = args
            def work(d):
                for r in self._table(d, "coupon_records").values():
                    if int(r.get("tg_id", 0)) == int(uid) and r.get("code") == str(code) and r.get("kind") == kind:
                        r.update({"basic": int(b), "premium": int(p), "status": "redeemed"})
            self._change(work); return None
        raise NotImplementedError("Unsupported database command: " + query)
