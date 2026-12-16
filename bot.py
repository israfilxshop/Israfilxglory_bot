"""Israfilxglory_bot - ffglory.pro Reseller API ভিত্তিক Telegram বট।
সব নেভিগেশন কিবোর্ড বাটনে। নোটিফিকেশন গ্রুপ ও জয়েন-ভেরিফিকেশন এডমিন প্যানেল থেকে নিয়ন্ত্রণযোগ্য।"""
import html
import json
import logging
import os
import re
import signal
import tempfile
import threading
import time
import urllib.request
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import config
from clients import FFError, FFGlory, TG, TGError
from db import DB

log = logging.getLogger("bot")

db = DB(config.DB_PATH)
ffg = FFGlory(config.FFG_BASE, config.FFG_API_KEY, config.FFG_MASTER_KEY)
tg = TG(config.BOT_TOKEN, config.TG_API_BASE)
BOT = {"id": None, "username": ""}

BDT = timezone(timedelta(hours=6))
CODE_RE = re.compile(r"^[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}$")
CLAN_RE = re.compile(r"^\d{4,20}$")
CHAT_ID_RE = re.compile(r"^(-?\d{5,20}|@[A-Za-z][A-Za-z0-9_]{3,})$")
PAGE = 8
VERIFY_BTN = "✅ জয়েন করেছি, ভেরিফাই করুন"

# ----------------------------------------------------------------- সাহায্যকারী


def esc(x):
    return html.escape("-" if x is None else str(x))


def fmt_ts(ts):
    return datetime.fromtimestamp(ts, BDT).strftime("%d %b %Y, %I:%M %p") if ts else "-"


def is_admin(uid):
    return uid in config.ADMIN_IDS


def name_of(u):
    return " ".join(x for x in (u["first_name"], u["last_name"]) if x) or "Unnamed"


def label(u):
    return name_of(u) + (f" @{u['username']}" if u["username"] else "")


def fmt_data(obj):
    """API-র যেকোনো উত্তর পড়ার মতো করে সাজায়।"""
    if isinstance(obj, dict):
        lines = []
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                v = json.dumps(v, ensure_ascii=False)[:300]
            lines.append(f"• <b>{esc(k)}</b>: {esc(v)}")
        return "\n".join(lines)[:3000] or "—"
    return esc(obj)[:3000]


def notify_admins(text):
    for a in config.ADMIN_IDS:
        try:
            tg.send(a, text)
        except TGError:
            pass


_locks = {}


def user_lock(uid):
    return _locks.setdefault(uid, threading.Lock())


def chat_arg(v):
    """সংখ্যা হলে int, নইলে @username স্ট্রিং।"""
    v = str(v).strip()
    return int(v) if re.fullmatch(r"-?\d+", v) else v


# -------------------------------------------------------------- সেটিংস


def setting(k, default=""):
    v = db.get_setting(k)
    return default if v is None else v


def notify_chat():
    return setting("notify_chat", config.NOTIFY_CHAT_ID)


def verify_chat():
    return setting("verify_chat", config.VERIFY_CHAT_ID)


def verify_link():
    link = setting("verify_link", config.VERIFY_LINK)
    if link:
        return link
    c = verify_chat()
    return f"https://t.me/{c.lstrip('@')}" if c.startswith("@") else ""


def verify_enabled():
    v = db.get_setting("verify_on")
    if v is None:
        return bool(verify_chat())
    return v == "1" and bool(verify_chat())


def onoff(flag):
    return "✅ চালু" if flag else "⛔ বন্ধ"


# ------------------------------------------------------------- কিবোর্ড


def reply_kb(rows):
    return {"keyboard": [[{"text": t} for t in row] for row in rows], "resize_keyboard": True}


def main_kb(uid):
    rows = [["🚀 বট লঞ্চ", "📋 আমার গ্রুপ"], ["💰 ব্যালেন্স", "🎟 কুপন রিডিম"], ["👤 প্রোফাইল", "❓ সাহায্য"]]
    if is_admin(uid):
        rows.append(["🛠 এডমিন প্যানেল"])
    return reply_kb(rows)


ADMIN_KB = reply_kb([
    ["📊 পরিসংখ্যান", "💰 মেইন সার্ভার"],
    ["👥 সব ইউজার", "🔎 ইউজার খুঁজুন"],
    ["🧩 সব গ্রুপ", "📢 ব্রডকাস্ট"],
    ["🔔 নোটিফিকেশন গ্রুপ", "🔒 ভেরিফিকেশন"],
    ["💾 ব্যাকআপ", "⬅️ মূল মেনু"],
])


def send_main(uid, cid, text):
    tg.send(cid, text, main_kb(uid))


def screen(uid, cid, text, rows, state="nav", data=None):
    """টেক্সটসহ কিবোর্ড-বাটনের স্ক্রিন পাঠায়। rows = [[(লেবেল, টোকেন), ...], ...]
    কোন লেবেল কোন কাজ করবে তা সার্ভারে ইউজারের জন্য সংরক্ষিত থাকে; ইউজার নিজে টোকেন বানাতে পারে না।"""
    mapping, kb_rows = {}, []
    for row in rows:
        out = []
        for lbl, tok in row:
            lbl = re.sub(r"\s+", " ", lbl).strip()[:60]
            base, n = lbl, 1
            while lbl in mapping:  # একই লেবেল দুবার হলে আলাদা করে দেয়
                n += 1
                lbl = f"{base} ({n})"
            mapping[lbl] = tok
            out.append(lbl)
        kb_rows.append(out)
    d = dict(data or {})
    d["map"] = mapping
    db.set_state(uid, state, d)
    tg.send(cid, text, reply_kb(kb_rows))


HOME = [("🏠 মূল মেনু", "home")]

# ------------------------------------------------- মেইন সার্ভারের ক্যাশ

_pricing = {"t": 0, "data": None}
_live = {"t": 0, "data": {}}


def get_pricing():
    if not _pricing["data"] or time.time() - _pricing["t"] > 300:
        try:
            _pricing["data"] = ffg.pricing()
            _pricing["t"] = time.time()
        except FFError:
            if not _pricing["data"]:
                raise
    return _pricing["data"]


def region_info(rid):
    for r in get_pricing().get("regions", []):
        if r["id"] == rid:
            return r
    return None


def live_groups(force=False):
    if force or time.time() - _live["t"] > 10:
        _live["data"] = {g["group_id"]: g for g in ffg.my_groups()}
        _live["t"] = time.time()
    return _live["data"]


def status_icon(s):
    return {"running": "🟢", "stopped": "🔴"}.get(s, "🟡")


# ------------------------------------------------- নোটিফিকেশন গ্রুপ


def notify_group(kind, text):
    """kind: new_user | launch। সেটিং চালু থাকলে নোটিফিকেশন গ্রুপে (আলাদা থ্রেডে) পাঠায়।"""
    chat = notify_chat()
    if not chat or setting({"new_user": "notify_new_user", "launch": "notify_launch"}[kind], "1") != "1":
        return

    def run():
        try:
            tg.send(chat_arg(chat), text)
        except TGError as e:
            log.warning("notify group failed: %s", e.description)

    threading.Thread(target=run, daemon=True).start()


# ------------------------------------------------------ জয়েন-ভেরিফিকেশন

_vf_alert = {"t": 0}


def is_member(uid):
    r = tg.call("getChatMember", chat_id=chat_arg(verify_chat()), user_id=uid)
    st = r.get("status")
    return st in ("creator", "administrator", "member") or (st == "restricted" and bool(r.get("is_member")))


def show_verify(uid, cid):
    link = verify_link()
    where = f"\n\n👉 {esc(link)}" if link else "\n\n(জয়েন লিংক পেতে এডমিনের সাথে যোগাযোগ করুন)"
    db.clear_state(uid)
    tg.send(cid, f"🔒 <b>বটটি ব্যবহার করতে আগে আমাদের গ্রুপে জয়েন করুন।</b>{where}\n\n"
                 f"জয়েন করা হলে নিচের <b>ভেরিফাই</b> বাটন চাপুন।", reply_kb([[VERIFY_BTN]]))


def vf_problem(e):
    """কনফিগারেশন ভুল হলে এডমিনকে (১০ মিনিটে একবার) জানায়।"""
    if time.time() - _vf_alert["t"] > 600:
        _vf_alert["t"] = time.time()
        notify_admins(f"🚨 <b>ভেরিফিকেশন কাজ করছে না</b>: {esc(e.description)}\n"
                      "বটকে ভেরিফিকেশন গ্রুপে অ্যাড করুন (চ্যানেল হলে অ্যাডমিন বানান), অথবা এডমিন প্যানেল → 🔒 ভেরিফিকেশন থেকে বন্ধ করুন।")


def do_verify(uid, cid):
    try:
        ok = is_member(uid)
    except TGError as e:
        vf_problem(e)
        return tg.send(cid, "⚠️ ভেরিফিকেশন সিস্টেমে সমস্যা হয়েছে। এডমিনকে জানানো হয়েছে, একটু পরে আবার চেষ্টা করুন।")
    if not ok:
        return tg.send(cid, "❌ আপনি এখনো গ্রুপে জয়েন করেননি। জয়েন করে আবার ভেরিফাই চাপুন।")
    db.set_verified(uid, True)
    send_main(uid, cid, "✅ <b>ভেরিফিকেশন সম্পন্ন!</b>\n\n" + WELCOME)


def still_member(uid, cid):
    """লঞ্চের আগে আবার যাচাই: গ্রুপ ছেড়ে দিলে ভেরিফিকেশন বাতিল।"""
    if is_admin(uid) or not verify_enabled():
        return True
    try:
        if is_member(uid):
            return True
    except TGError as e:
        vf_problem(e)
        tg.send(cid, "⚠️ ভেরিফিকেশন যাচাই করা যায়নি, একটু পরে চেষ্টা করুন।")
        return False
    db.set_verified(uid, False)
    show_verify(uid, cid)
    return False


# ------------------------------------------------------------ ইউজার স্ক্রিন

WELCOME = (
    "👋 <b>স্বাগতম!</b>\n\n"
    "এখান থেকে আপনি নিজের ক্ল্যানের জন্য গ্লোরি গ্রুপ চালাতে পারবেন।\n"
    "• ক্রেডিট নিতে <b>🎟 কুপন রিডিম</b> করুন\n"
    "• চালাতে <b>🚀 বট লঞ্চ</b> চাপুন\n"
    "• চালু গ্রুপের লাইভ গ্লোরি দেখতে <b>📋 আমার গ্রুপ</b>\n\n"
    "আপনার ক্রেডিট ও গ্রুপ শুধু আপনিই দেখতে ও ব্যবহার করতে পারবেন।"
)


def show_balance(uid, cid):
    u = db.user(uid)
    try:
        p = get_pricing()
        price = f"\n\nদাম: 🔹 Basic ${p['basic_credit_usd']} · 💎 Premium ${p['premium_credit_usd']} (প্রতি ক্রেডিট)"
    except FFError:
        price = ""
    screen(uid, cid, f"💰 <b>আপনার ক্রেডিট</b>\n\n🔹 Basic: <b>{u['basic']}</b>\n💎 Premium: <b>{u['premium']}</b>{price}",
           [[("🎟 কুপন রিডিম", "rd")], HOME])


def show_profile(uid, cid):
    u = db.user(uid)
    total = len(db.user_groups(uid, 1000))
    tg.send(
        cid,
        f"👤 <b>প্রোফাইল</b>\n\nনাম: {esc(name_of(u))}\nইউজারনেম: {esc('@' + u['username'] if u['username'] else None)}\n"
        f"আইডি: <code>{uid}</code>\nজয়েন: {fmt_ts(u['joined_at'])}\n\n"
        f"🔹 Basic: {u['basic']} · 💎 Premium: {u['premium']}\n🚀 মোট গ্রুপ: {total} (চালু: {db.running_count(uid)})",
    )


def launch_start(uid, cid):
    if not still_member(uid, cid):
        return
    u = db.user(uid)
    if u["basic"] + u["premium"] == 0:
        return screen(uid, cid, "❌ আপনার ক্রেডিট নেই। আগে কুপন রিডিম করুন।", [[("🎟 কুপন রিডিম", "rd")], HOME])
    try:
        regs = [r for r in get_pricing().get("regions", []) if r.get("enabled")]
    except FFError:
        return send_main(uid, cid, "⚠️ সার্ভার এখন সাড়া দিচ্ছে না, একটু পরে চেষ্টা করুন।")
    if not regs:
        return send_main(uid, cid, "⚠️ এখন কোনো রিজিয়ন চালু নেই।")
    rows = [[(f"{r['region_name']} · {'💎 Premium' if r['tier'] == 'premium' else '🔹 Basic'}", f"reg:{r['id']}")]
            for r in regs]
    rows.append([("❌ বাতিল", "home")])
    screen(uid, cid, "🌍 <b>রিজিয়ন বেছে নিন</b> (১ ক্রেডিট লাগবে):", rows)


def launch_pick_region(uid, cid, rid):
    r = region_info(rid)
    if not r or not r.get("enabled"):
        return send_main(uid, cid, "❌ এই রিজিয়ন এখন চালু নেই।")
    screen(uid, cid, f"🌍 রিজিয়ন: <b>{esc(r['region_name'])}</b>\n\nএবার আপনার <b>ক্ল্যান আইডি</b> লিখে পাঠান (শুধু সংখ্যা)।",
           [[("❌ বাতিল", "home")]], state="launch_clan", data={"region": rid})


def launch_confirm_prompt(uid, cid, rid, clan):
    r = region_info(rid)
    tier = "💎 Premium" if r["tier"] == "premium" else "🔹 Basic"
    screen(uid, cid, f"🚀 <b>নিশ্চিত করুন</b>\n\nরিজিয়ন: {esc(r['region_name'])}\nক্ল্যান আইডি: <code>{esc(clan)}</code>\n"
                     f"খরচ: ১ {tier} ক্রেডিট",
           [[("✅ লঞ্চ করুন", f"go:{rid}:{clan}")], [("❌ বাতিল", "home")]])


def do_launch(uid, cid, rid, clan):
    if not still_member(uid, cid):
        return
    r = region_info(rid)
    if not r or not r.get("enabled") or not CLAN_RE.match(clan):
        return send_main(uid, cid, "❌ ভুল তথ্য। আবার চেষ্টা করুন।")
    tier = r["tier"]
    col = {"basic": 0, "premium": 0}
    col["premium" if tier == "premium" else "basic"] = 1
    with user_lock(uid):
        if db.running_count(uid) >= config.MAX_ACTIVE_PER_USER:
            return send_main(uid, cid, f"❌ একসাথে সর্বোচ্চ {config.MAX_ACTIVE_PER_USER}টি গ্রুপ চালু রাখা যায়। আগে একটি বন্ধ করুন।")
        if not db.adjust(uid, -col["basic"], -col["premium"], "launch", f"{rid}:{clan}"):
            return screen(uid, cid, "❌ পর্যাপ্ত ক্রেডিট নেই।", [[("🎟 কুপন রিডিম", "rd")], HOME])
        tg.send(cid, "⏳ গ্রুপ চালু করা হচ্ছে…")

        def refund():
            db.adjust(uid, col["basic"], col["premium"], "refund", f"launch failed {rid}:{clan}")

        try:
            resp = ffg.launch(rid, clan)
        except FFError as e:
            if e.status is None and not e.unsent:
                # রিকুয়েস্ট গেছে কিনা নিশ্চিত নয় → অটো রিফান্ড নয়, এডমিন দেখবে
                notify_admins(f"⚠️ <b>অনিশ্চিত লঞ্চ</b>\nইউজার: <code>{uid}</code>\nরিজিয়ন: {esc(rid)} ক্ল্যান: {esc(clan)}\n"
                              f"ক্রেডিট কাটা হয়েছে, ফল জানা যায়নি। ইউজারের গ্রুপ ও ব্যালেন্স দেখুন।")
                return send_main(uid, cid, "⚠️ ফল নিশ্চিত হওয়া যায়নি। এডমিনকে জানানো হয়েছে, কিছুক্ষণ পর 'আমার গ্রুপ' দেখুন।")
            refund()
            if e.status == 402:
                notify_admins("🚨 <b>মেইন সার্ভারে ক্রেডিট শেষ!</b> ইউজারের লঞ্চ ব্যর্থ হয়েছে (ক্রেডিট ফেরত দেওয়া হয়েছে)।")
                return send_main(uid, cid, "⚠️ সার্ভারে এখন গ্রুপ চালানো যাচ্ছে না। আপনার ক্রেডিট ফেরত দেওয়া হয়েছে। এডমিনের সাথে যোগাযোগ করুন।")
            reasons = {403: "গ্রুপের সীমা পূর্ণ (আপনার বা এই ক্ল্যানের জন্য)", 409: "আরেকটি অপারেশন চলছে, একটু পরে চেষ্টা করুন"}
            return send_main(uid, cid, f"❌ লঞ্চ হয়নি: {esc(reasons.get(e.status, e.message))}\nআপনার ক্রেডিট ফেরত দেওয়া হয়েছে।")
        gid = resp.get("group_id") if isinstance(resp, dict) else None
        if not gid:
            refund()
            return send_main(uid, cid, "❌ লঞ্চ হয়নি। আপনার ক্রেডিট ফেরত দেওয়া হয়েছে।")
        db.add_group(gid, uid, clan, rid, tier)
    u = db.user(uid)
    notify_group("launch", f"🚀 <b>নতুন গ্রুপ চালু</b>\n👤 {esc(label(u))} (<code>{uid}</code>)\n"
                           f"🌍 {esc(r['region_name'])} · {esc(tier)}\n🏷 ক্ল্যান: <code>{esc(clan)}</code>\n"
                           f"🆔 গ্রুপ: <code>{esc(gid)}</code>\n🕒 {fmt_ts(time.time())}")
    _live["t"] = 0
    screen(uid, cid, f"✅ <b>গ্রুপ চালু হয়েছে!</b>\nক্ল্যান: <code>{esc(clan)}</code> · বট: {esc(resp.get('bot_count', '-'))}",
           [[("📊 লাইভ দেখুন", f"grp:{gid}")], HOME])


def show_groups(uid, cid):
    gs = db.user_groups(uid)
    if not gs:
        return send_main(uid, cid, "📋 আপনার কোনো গ্রুপ নেই। <b>🚀 বট লঞ্চ</b> চাপুন।")
    rows = [[(f"{i}. {status_icon(g['status'])} {g['clan_id']} · {g['region'].upper()}", f"grp:{g['group_id']}")]
            for i, g in enumerate(gs, 1)]
    rows.append(HOME)
    screen(uid, cid, "📋 <b>আপনার গ্রুপ</b> (বেছে নিন):", rows)


def group_card(gid, back):
    g = db.group(gid)
    live, note = None, ""
    try:
        live = live_groups().get(gid)
    except FFError:
        note = "\n⚠️ লাইভ তথ্য আনা যায়নি (সার্ভার সমস্যা)"
    status = (live or {}).get("status") or g["status"]
    if live and live.get("status") != g["status"]:
        db.set_group_status(gid, live["status"])
    t = (f"{status_icon(status)} <b>গ্রুপ</b> <code>{esc(gid)}</code>\n\nক্ল্যান: <code>{esc(g['clan_id'])}</code>\n"
         f"রিজিয়ন: {esc(g['region'].upper())} · {esc(g['tier'])}\nস্ট্যাটাস: <b>{esc(status)}</b>\n")
    if live:
        t += f"চালু বট: {esc(live.get('running_count', '-'))}/{esc(live.get('container_count', '-'))}\nআপটাইম: {esc(live.get('uptime', '-'))}\n"
    t += f"লঞ্চ: {fmt_ts(g['created_at'])}{note}"
    rows = [
        [("🔄 রিফ্রেশ", f"grp:{gid}"), ("🏆 গ্লোরি", f"ga:gl:{gid}"), ("ℹ️ ক্ল্যান", f"ga:ci:{gid}")],
        [("♻️ রিস্টার্ট", f"ga:rs:{gid}"), ("⏹ স্টপ", f"ga:st:{gid}"), ("🗑 ডিলিট", f"ga:dl:{gid}")],
        [("⬅️ ফিরে যান", back), HOME[0]],
    ]
    return t, rows


def can_touch(uid, g):
    return bool(g) and not g["deleted"] and (g["tg_id"] == uid or is_admin(uid))


def show_group(uid, cid, gid):
    g = db.group(gid)
    if not can_touch(uid, g):
        return send_main(uid, cid, "❌ গ্রুপ পাওয়া যায়নি।")
    t, rows = group_card(gid, "grps" if g["tg_id"] == uid else "a:groups:0")
    screen(uid, cid, t, rows)


ACTIONS = {"gl": "get-glory", "ci": "get-clan-info", "rs": "restart", "st": "stop", "dl": "delete"}


def group_action(uid, cid, code, gid):
    g = db.group(gid)
    if not can_touch(uid, g):
        return send_main(uid, cid, "❌ গ্রুপ পাওয়া যায়নি।")
    if code == "dl":  # মুছে ফেলার আগে নিশ্চিতকরণ
        return screen(uid, cid, f"🗑 <b>স্থায়ীভাবে ডিলিট করবেন?</b>\nক্ল্যান: <code>{esc(g['clan_id'])}</code>\n"
                                f"(শুধু সাময়িক থামাতে চাইলে 'স্টপ' ব্যবহার করুন)",
                      [[("✅ হ্যাঁ, ডিলিট", f"ga:dly:{gid}")], [("❌ না", f"grp:{gid}")]])
    action = "delete" if code == "dly" else ACTIONS.get(code)
    if not action:
        return
    if action not in ("get-glory", "get-clan-info"):
        tg.send(cid, "⏳ অপেক্ষা করুন…")
    try:
        res = ffg.action(action, gid)
    except FFError as e:
        msg = "আরেকটি অপারেশন চলছে, একটু পরে চেষ্টা করুন" if e.status == 409 else e.message
        return tg.send(cid, f"❌ {esc(msg)}")
    if action in ("get-glory", "get-clan-info"):
        title = "🏆 গ্লোরি" if action == "get-glory" else "ℹ️ ক্ল্যান তথ্য"
        return tg.send(cid, f"{title} — <code>{esc(g['clan_id'])}</code>\n\n{fmt_data(res)}")
    _live["t"] = 0
    if action == "delete":
        db.set_group_status(gid, "deleted", True)
        return send_main(uid, cid, "🗑 গ্রুপ ডিলিট হয়েছে।")
    db.set_group_status(gid, "running" if action == "restart" else "stopped")
    show_group(uid, cid, gid)


CODE_FAILS = defaultdict(deque)
CODE_TRIES = defaultdict(deque)


def prune(dq, secs):
    now = time.time()
    while dq and now - dq[0] > secs:
        dq.popleft()


def do_redeem(uid, cid, code):
    code = code.strip().upper()
    if not CODE_RE.match(code):
        return send_main(uid, cid, "❌ কুপন কোডের ফরম্যাট ভুল। সঠিক ফরম্যাট: <code>XXXX-XXXX-XXXX</code>")
    prune(CODE_TRIES[uid], 60)
    prune(CODE_FAILS[uid], 3600)
    if len(CODE_TRIES[uid]) >= 5 or len(CODE_FAILS[uid]) >= 10:
        if len(CODE_FAILS[uid]) == 10:
            CODE_FAILS[uid].append(time.time())
            notify_admins(f"⚠️ ইউজার <code>{uid}</code> এক ঘণ্টায় ১০+ বার ভুল কুপন দিয়েছে (সাময়িক ব্লক)।")
        return send_main(uid, cid, "⏳ অনেকবার চেষ্টা হয়েছে। কিছুক্ষণ পর আবার চেষ্টা করুন।")
    CODE_TRIES[uid].append(time.time())
    with user_lock(uid):
        try:
            r = ffg.redeem(code)
        except FFError as e:
            if e.status is None and not e.unsent:
                notify_admins(f"⚠️ <b>অনিশ্চিত রিডিম</b>\nইউজার: <code>{uid}</code>\nকোড: <code>{esc(code)}</code>\nকুপন ব্যবহৃত হয়ে থাকতে পারে, যাচাই করুন।")
                return send_main(uid, cid, "⚠️ ফল নিশ্চিত হওয়া যায়নি। এডমিনকে জানানো হয়েছে।")
            CODE_FAILS[uid].append(time.time())
            return send_main(uid, cid, f"❌ রিডিম হয়নি: {esc('অনেক চেষ্টা হয়েছে, একটু পরে করুন' if e.status == 429 else e.message)}")
        b = int(r.get("basic_credits") or 0)
        p = int(r.get("premium_credits") or 0)
        if b == 0 and p == 0:
            notify_admins(f"⚠️ রিডিম সফল কিন্তু ক্রেডিট সংখ্যা পাওয়া যায়নি। ইউজার <code>{uid}</code> কোড <code>{esc(code)}</code>\nউত্তর: {esc(r)}")
            return send_main(uid, cid, "⚠️ কুপন নেওয়া হয়েছে কিন্তু সংখ্যা নিশ্চিত হয়নি। এডমিনকে জানানো হয়েছে।")
        db.adjust(uid, b, p, "redeem", code)
    u = db.user(uid)
    send_main(uid, cid, f"✅ <b>রিডিম সফল!</b>\n+{b} 🔹 Basic · +{p} 💎 Premium\n\nনতুন ব্যালেন্স: 🔹 {u['basic']} · 💎 {u['premium']}")


HELP = (
    "❓ <b>সাহায্য</b>\n\n1️⃣ 🎟 কুপন রিডিম করে ক্রেডিট নিন\n2️⃣ 🚀 বট লঞ্চ → রিজিয়ন বাছুন → ক্ল্যান আইডি দিন\n"
    "3️⃣ 📋 আমার গ্রুপে লাইভ গ্লোরি দেখুন, রিস্টার্ট/স্টপ/ডিলিট করুন\n\nযেকোনো সময় /cancel দিয়ে চলমান কাজ বাতিল করতে পারেন।"
)


def ask_redeem(uid, cid):
    screen(uid, cid, "🎟 আপনার কুপন কোড লিখে পাঠান (<code>XXXX-XXXX-XXXX</code>)।", [[("❌ বাতিল", "home")]], state="redeem")


MENU = {
    "🚀 বট লঞ্চ": launch_start,
    "📋 আমার গ্রুপ": show_groups,
    "💰 ব্যালেন্স": show_balance,
    "🎟 কুপন রিডিম": ask_redeem,
    "👤 প্রোফাইল": show_profile,
    "❓ সাহায্য": lambda uid, cid: tg.send(cid, HELP),
    "🛠 এডমিন প্যানেল": lambda uid, cid: admin_menu(uid, cid) if is_admin(uid) else None,
}

# ----------------------------------------------------------------- এডমিন


def admin_menu(uid, cid):
    db.clear_state(uid)
    tg.send(cid, "🛠 <b>এডমিন প্যানেল</b>\nনিচের বাটন থেকে বেছে নিন 👇", ADMIN_KB)


def admin_stats(uid, cid):
    s = db.stats()
    try:
        m = ffg.me()
        main = (f"🏦 <b>মেইন সার্ভার ({esc(m.get('username'))})</b>\n🔹 Basic: {m.get('basic_credits')} · 💎 Premium: {m.get('premium_credits')}\n"
                f"সর্বোচ্চ গ্রুপ: {m.get('max_groups')}")
    except FFError as e:
        main = f"🏦 মেইন সার্ভার: ⚠️ {esc(e.message)}"
    tg.send(cid, (
        f"📊 <b>পরিসংখ্যান</b>\n\n👥 মোট ইউজার: <b>{s['users']}</b> (🚫 ব্লক: {s['banned']} · ✅ ভেরিফাইড: {s['verified']})\n"
        f"🆕 ২৪ ঘণ্টায় নতুন: {s['new_today']} · সক্রিয়: {s['active_today']}\n\n"
        f"🚀 মোট লঞ্চ: <b>{s['launched']}</b> (২৪ ঘণ্টায়: {s['launched_today']})\n🟢 এখন চালু গ্রুপ: <b>{s['running']}</b>\n\n"
        f"💳 ইউজারদের হাতে ক্রেডিট: 🔹 {s['basic_held']} · 💎 {s['premium_held']}\n\n{main}\n\n"
        f"🔔 নোটিফিকেশন: {onoff(bool(notify_chat()))} · 🔒 ভেরিফিকেশন: {onoff(verify_enabled())}"))


def pager(prefix, page, total):
    row = []
    if page > 0:
        row.append(("⬅️ আগের", f"{prefix}:{page - 1}"))
    if (page + 1) * PAGE < total:
        row.append(("➡️ পরের", f"{prefix}:{page + 1}"))
    return row


ADMIN_HOME = [("🏠 এডমিন প্যানেল", "a:menu")]


def admin_users(uid, cid, page):
    total = db.count_users()
    us = db.users_page(page * PAGE, PAGE)
    rows = [[(f"{i}. {'🚫 ' if u['banned'] else ''}{label(u)} · {u['basic']}/{u['premium']}", f"a:u:{u['tg_id']}")]
            for i, u in enumerate(us, 1)]
    nav = pager("a:users", page, total)
    if nav:
        rows.append(nav)
    rows.append(ADMIN_HOME)
    screen(uid, cid, f"👥 <b>ইউজার</b> — মোট {total} (পেজ {page + 1})\n<i>নামের পাশে: Basic/Premium ক্রেডিট</i>", rows)


def admin_user(uid, cid, target):
    u = db.user(target)
    if not u:
        return screen(uid, cid, "❌ ইউজার পাওয়া যায়নি।", [ADMIN_HOME])
    gs = db.user_groups(target, 1000)
    ledger = db.all("SELECT * FROM ledger WHERE tg_id=? ORDER BY id DESC LIMIT 5", (target,))
    hist = "\n".join(f"  {fmt_ts(x['ts'])} · {x['kind']} · {x['basic']:+d}/{x['premium']:+d}" for x in ledger) or "  —"
    screen(uid, cid, (
        f"👤 <b>{esc(name_of(u))}</b> {'🚫' if u['banned'] else ''} {'✅' if u['verified'] else ''}\n"
        f"ইউজারনেম: {esc('@' + u['username'] if u['username'] else None)}\n"
        f"আইডি: <code>{target}</code>\nজয়েন: {fmt_ts(u['joined_at'])}\nশেষ দেখা: {fmt_ts(u['last_seen'])}\n\n"
        f"🔹 Basic: <b>{u['basic']}</b> · 💎 Premium: <b>{u['premium']}</b>\n🚀 গ্রুপ: {len(gs)} (চালু: {db.running_count(target)})\n\n"
        f"<b>শেষ লেনদেন:</b>\n{hist}"),
        [[("➕➖ ক্রেডিট", f"a:cr:{target}"), ("✉️ মেসেজ", f"a:msg:{target}")],
         [("📦 গ্রুপ", f"a:ug:{target}"), ("✅ আনব্যান" if u["banned"] else "🚫 ব্যান", f"a:ban:{target}")],
         [("⬅️ ইউজার লিস্ট", "a:users:0"), ADMIN_HOME[0]]])


def admin_groups(uid, cid, page, owner=None):
    if owner:
        gs, total = db.user_groups(owner, 30), len(db.user_groups(owner, 1000))
    else:
        gs, total = db.groups_page(page * PAGE, PAGE), db.count_groups()
    rows = []
    for i, g in enumerate(gs, 1):
        o = db.user(g["tg_id"])
        rows.append([(f"{i}. {status_icon(g['status'])} {g['clan_id']} · {g['region'].upper()} · {label(o)[:18]}", f"grp:{g['group_id']}")])
    if not owner:
        nav = pager("a:groups", page, total)
        if nav:
            rows.append(nav)
    rows.append([("⬅️ ইউজার", f"a:u:{owner}")] if owner else ADMIN_HOME)
    if owner:
        rows[-1].append(ADMIN_HOME[0])
    screen(uid, cid, f"🧩 <b>গ্রুপ</b> — মোট {total}" if gs else "🧩 কোনো গ্রুপ নেই।", rows)


def broadcast(text, admin_cid):
    ok = fail = 0
    for u in db.all_user_ids():
        try:
            tg.send(u, text)
            ok += 1
        except TGError:
            fail += 1
        time.sleep(0.05)
    tg.send(admin_cid, f"📢 ব্রডকাস্ট শেষ: ✅ {ok} · ❌ {fail}")


def admin_find_prompt(uid, cid):
    screen(uid, cid, "🔎 ইউজারের <b>টেলিগ্রাম আইডি</b> বা <b>@ইউজারনেম</b> লিখে পাঠান।", [[("❌ বাতিল", "a:menu")]], state="a_find")


def admin_bc_prompt(uid, cid):
    screen(uid, cid, "📢 সব ইউজারকে যে মেসেজ পাঠাতে চান তা লিখে পাঠান।", [[("❌ বাতিল", "a:menu")]], state="a_bc")


# ---- নোটিফিকেশন গ্রুপ সেটিংস

def admin_tg_screen(uid, cid, extra=""):
    chat = notify_chat()
    nu = setting("notify_new_user", "1") == "1"
    ln = setting("notify_launch", "1") == "1"
    text = (f"🔔 <b>নোটিফিকেশন গ্রুপ</b>\n\nগ্রুপ আইডি: {('<code>' + esc(chat) + '</code>') if chat else 'সেট করা নেই'}\n"
            f"🆕 নতুন ইউজার এলে: {onoff(nu)}\n🚀 কেউ বট লঞ্চ করলে: {onoff(ln)}\n\n"
            "<i>গ্রুপে বটকে অ্যাড করুন, তারপর গ্রুপে /setgroup লিখলে আইডি নিজে সেট হবে। "
            "অথবা নিচের বাটনে আইডি লিখে দিন (যেমন -1001234567890)।</i>")
    rows = [[(f"🆕 নতুন ইউজার: {'ON' if nu else 'OFF'}", "a:tg:nu"), (f"🚀 লঞ্চ: {'ON' if ln else 'OFF'}", "a:tg:ln")],
            [("🆔 গ্রুপ আইডি সেট", "a:tg:id"), ("🧪 টেস্ট মেসেজ", "a:tg:test")],
            [("🗑 গ্রুপ সরান", "a:tg:rm"), ADMIN_HOME[0]]]
    screen(uid, cid, (extra + "\n\n" if extra else "") + text, rows)


def admin_tg_action(uid, cid, act):
    if act in ("nu", "ln"):
        k = "notify_new_user" if act == "nu" else "notify_launch"
        db.set_setting(k, "0" if setting(k, "1") == "1" else "1")
    elif act == "rm":
        db.del_setting("notify_chat")
        if config.NOTIFY_CHAT_ID:
            db.set_setting("notify_chat", "")
    elif act == "id":
        return screen(uid, cid, "🆔 নোটিফিকেশন গ্রুপের চ্যাট আইডি লিখে পাঠান (যেমন <code>-1001234567890</code>)।\n"
                                "আইডি জানতে গ্রুপে বটকে অ্যাড করে <code>/id</code> লিখুন।",
                      [[("❌ বাতিল", "a:tg")]], state="a_tgid")
    elif act == "test":
        chat = notify_chat()
        if not chat:
            return admin_tg_screen(uid, cid, "❌ আগে গ্রুপ আইডি সেট করুন।")
        try:
            tg.send(chat_arg(chat), "🧪 টেস্ট: নোটিফিকেশন ঠিকঠাক কাজ করছে ✅")
            return admin_tg_screen(uid, cid, "✅ টেস্ট মেসেজ পাঠানো হয়েছে, গ্রুপে দেখুন।")
        except TGError as e:
            return admin_tg_screen(uid, cid, f"❌ গ্রুপে পাঠানো যায়নি: {esc(e.description)}\nবট গ্রুপে আছে কিনা দেখুন।")
    admin_tg_screen(uid, cid)


# ---- ভেরিফিকেশন সেটিংস

def admin_vf_screen(uid, cid, extra=""):
    chat, link = verify_chat(), verify_link()
    text = (f"🔒 <b>জয়েন-ভেরিফিকেশন</b>\n\nস্ট্যাটাস: {onoff(verify_enabled())}\n"
            f"গ্রুপ/চ্যানেল: {('<code>' + esc(chat) + '</code>') if chat else 'সেট করা নেই'}\n"
            f"জয়েন লিংক: {esc(link) if link else 'সেট করা নেই'}\n\n"
            "চালু থাকলে নতুন ইউজারকে ওই গ্রুপে জয়েন করে <b>ভেরিফাই</b> চাপতে হবে, তারপর বট ব্যবহার করতে পারবে।\n"
            "<i>⚠️ বটকে ওই গ্রুপে অ্যাড করতে হবে (চ্যানেল হলে অ্যাডমিন বানাতে হবে)। গ্রুপে /setverify লিখলে আইডি ও লিংক নিজে সেট হবে।</i>")
    rows = [[(f"🔒 ভেরিফিকেশন: {'ON' if verify_enabled() else 'OFF'}", "a:vf:tog")],
            [("🆔 গ্রুপ আইডি", "a:vf:id"), ("🔗 জয়েন লিংক", "a:vf:link")],
            [("🧪 সেটআপ চেক", "a:vf:test"), ("🔄 সবার ভেরিফিকেশন রিসেট", "a:vf:reset")],
            [ADMIN_HOME[0]]]
    screen(uid, cid, (extra + "\n\n" if extra else "") + text, rows)


def vf_setup_check():
    """বট গ্রুপে আছে কিনা ও ভেরিফিকেশন কাজ করবে কিনা, তার বিবরণ।"""
    chat = verify_chat()
    if not chat:
        return "❌ গ্রুপ আইডি সেট করা নেই।"
    try:
        me = tg.call("getChatMember", chat_id=chat_arg(chat), user_id=BOT["id"])
        tg.call("getChatMember", chat_id=chat_arg(chat), user_id=next(iter(config.ADMIN_IDS)))
    except TGError as e:
        return f"❌ কাজ করছে না: {esc(e.description)}\nবটকে ওই গ্রুপে অ্যাড করুন (চ্যানেল হলে অ্যাডমিন)।"
    st = me.get("status")
    if st in ("administrator", "creator"):
        return "✅ ঠিক আছে: বট গ্রুপের অ্যাডমিন, ভেরিফিকেশন কাজ করবে।"
    return f"✅ ভেরিফিকেশন কাজ করছে (বটের স্ট্যাটাস: {esc(st)})। চ্যানেল হলে বটকে অ্যাডমিন বানাতে হবে।"


def admin_vf_action(uid, cid, act):
    if act == "tog":
        if not verify_chat():
            return admin_vf_screen(uid, cid, "❌ আগে গ্রুপ আইডি সেট করুন।")
        db.set_setting("verify_on", "0" if verify_enabled() else "1")
    elif act == "id":
        return screen(uid, cid, "🆔 ভেরিফিকেশন গ্রুপ/চ্যানেলের আইডি বা @username লিখে পাঠান।\n"
                                "আইডি জানতে গ্রুপে বটকে অ্যাড করে <code>/id</code> লিখুন।",
                      [[("❌ বাতিল", "a:vf")]], state="a_vfid")
    elif act == "link":
        return screen(uid, cid, "🔗 জয়েন লিংক লিখে পাঠান (যেমন <code>https://t.me/+AbCdEf...</code>)।",
                      [[("❌ বাতিল", "a:vf")]], state="a_vflink")
    elif act == "test":
        return admin_vf_screen(uid, cid, vf_setup_check())
    elif act == "reset":
        db.run("UPDATE users SET verified=0")
        return admin_vf_screen(uid, cid, "✅ সবার ভেরিফিকেশন রিসেট হয়েছে; সবাইকে আবার ভেরিফাই করতে হবে।")
    admin_vf_screen(uid, cid)


def admin_route(uid, cid, p):
    a = p[1]
    if a == "menu":
        admin_menu(uid, cid)
    elif a == "stats":
        admin_stats(uid, cid)
    elif a == "users":
        admin_users(uid, cid, int(p[2]))
    elif a == "u":
        admin_user(uid, cid, int(p[2]))
    elif a == "groups":
        admin_groups(uid, cid, int(p[2]))
    elif a == "ug":
        admin_groups(uid, cid, 0, owner=int(p[2]))
    elif a == "cr":
        screen(uid, cid, "➕➖ দুটি সংখ্যা লিখে পাঠান: <code>বেসিক প্রিমিয়াম</code>\nযোগ: <code>5 0</code> · কমানো: <code>-2 0</code>",
               [[("❌ বাতিল", f"a:u:{p[2]}")]], state="a_credit", data={"uid": int(p[2])})
    elif a == "msg":
        screen(uid, cid, "✉️ ইউজারকে যে মেসেজ পাঠাতে চান তা লিখে পাঠান।", [[("❌ বাতিল", f"a:u:{p[2]}")]],
               state="a_msg", data={"uid": int(p[2])})
    elif a == "ban":
        t = int(p[2])
        u = db.user(t)
        if u and not is_admin(t):
            db.set_ban(t, not u["banned"])
        admin_user(uid, cid, t)
    elif a == "bcy":
        st = db.get_state(uid)
        if st and st[0] == "a_bc_confirm":
            db.clear_state(uid)
            tg.send(cid, "📢 ব্রডকাস্ট শুরু হয়েছে…", ADMIN_KB)
            threading.Thread(target=broadcast, args=(st[1]["text"], cid), daemon=True).start()
    elif a == "tg":
        if len(p) == 2:
            admin_tg_screen(uid, cid)
        else:
            admin_tg_action(uid, cid, p[2])
    elif a == "vf":
        if len(p) == 2:
            admin_vf_screen(uid, cid)
        else:
            admin_vf_action(uid, cid, p[2])


def on_admin_state(uid, cid, name, data, text):
    if name == "a_find":
        u = db.find_user(text)
        db.clear_state(uid)
        if u:
            return admin_user(uid, cid, u["tg_id"])
        return tg.send(cid, "❌ ইউজার পাওয়া যায়নি।", ADMIN_KB)
    if name == "a_credit":
        m = re.fullmatch(r"\s*(-?\d+)\s+(-?\d+)\s*", text)
        if not m:
            return tg.send(cid, "❌ ফরম্যাট ভুল। যেমন: <code>5 0</code> বা <code>-2 0</code>")
        b, p, t = int(m.group(1)), int(m.group(2)), data["uid"]
        if not db.adjust(t, b, p, "admin", f"by {uid}"):
            return tg.send(cid, "❌ করা যায়নি (ব্যালেন্স ঋণাত্মক হয়ে যাবে বা ইউজার নেই)। আবার লিখুন বা বাতিল করুন।")
        try:
            tg.send(t, f"💳 এডমিন আপনার ক্রেডিট আপডেট করেছেন: {b:+d} 🔹 Basic · {p:+d} 💎 Premium")
        except TGError:
            pass
        return admin_user(uid, cid, t)
    if name == "a_msg":
        try:
            tg.send(data["uid"], f"📩 <b>এডমিনের মেসেজ:</b>\n\n{esc(text)}")
            note = "✅ পাঠানো হয়েছে।"
        except TGError:
            note = "❌ পাঠানো যায়নি (ইউজার বট ব্লক করেছে)।"
        tg.send(cid, note)
        return admin_user(uid, cid, data["uid"])
    if name == "a_bc":
        return screen(uid, cid, f"📢 <b>প্রিভিউ:</b>\n\n{esc(text)}\n\n{db.count_users()} জনের কাছে যাবে।",
                      [[("✅ পাঠান", "a:bcy")], [("❌ বাতিল", "a:menu")]], state="a_bc_confirm", data={"text": esc(text)})
    if name == "a_tgid":
        if not CHAT_ID_RE.match(text):
            return tg.send(cid, "❌ আইডি ঠিক নয়। যেমন: <code>-1001234567890</code>")
        try:
            tg.send(chat_arg(text), "🔔 এই গ্রুপ এখন নোটিফিকেশন গ্রুপ হিসেবে সংযুক্ত হয়েছে ✅")
        except TGError as e:
            return tg.send(cid, f"❌ ওই গ্রুপে মেসেজ যায়নি: {esc(e.description)}\nবটকে গ্রুপে অ্যাড করে আবার চেষ্টা করুন।")
        db.set_setting("notify_chat", text)
        return admin_tg_screen(uid, cid, "✅ নোটিফিকেশন গ্রুপ সেট হয়েছে।")
    if name == "a_vfid":
        if not CHAT_ID_RE.match(text):
            return tg.send(cid, "❌ আইডি ঠিক নয়। যেমন: <code>-1001234567890</code> বা <code>@mychannel</code>")
        try:
            info = tg.call("getChat", chat_id=chat_arg(text))
        except TGError as e:
            return tg.send(cid, f"❌ গ্রুপটি পাওয়া যায়নি: {esc(e.description)}\nবটকে আগে ওই গ্রুপে অ্যাড করুন।")
        db.set_setting("verify_chat", text)
        if info.get("username") and not setting("verify_link", config.VERIFY_LINK):
            db.set_setting("verify_link", f"https://t.me/{info['username']}")
        db.set_setting("verify_on", "1")
        return admin_vf_screen(uid, cid, "✅ গ্রুপ সেট হয়েছে। এবার জয়েন লিংক দিন (প্রাইভেট গ্রুপ হলে) ও 🧪 সেটআপ চেক করুন।")
    if name == "a_vflink":
        if not re.match(r"^https?://\S+$", text):
            return tg.send(cid, "❌ লিংকটি https:// দিয়ে শুরু হতে হবে।")
        db.set_setting("verify_link", text)
        return admin_vf_screen(uid, cid, "✅ জয়েন লিংক সেট হয়েছে।")


ADMIN_BUTTONS = {
    "📊 পরিসংখ্যান": admin_stats,
    "💰 মেইন সার্ভার": admin_stats,
    "👥 সব ইউজার": lambda uid, cid: admin_users(uid, cid, 0),
    "🔎 ইউজার খুঁজুন": admin_find_prompt,
    "🧩 সব গ্রুপ": lambda uid, cid: admin_groups(uid, cid, 0),
    "📢 ব্রডকাস্ট": admin_bc_prompt,
    "🔔 নোটিফিকেশন গ্রুপ": lambda uid, cid: admin_tg_screen(uid, cid),
    "🔒 ভেরিফিকেশন": lambda uid, cid: admin_vf_screen(uid, cid),
    "💾 ব্যাকআপ": lambda uid, cid: make_backup("ম্যানুয়াল", [cid]),
    "⬅️ মূল মেনু": lambda uid, cid: send_main(uid, cid, "🏠 মূল মেনু"),
}

# ------------------------------------------------------------ রাউটার


def route(uid, cid, tok):
    """কিবোর্ড বাটনের টোকেন অনুযায়ী কাজ।"""
    p = tok.split(":")
    k = p[0]
    if k == "home":
        db.clear_state(uid)
        send_main(uid, cid, "🏠 মূল মেনু")
    elif k == "rd":
        ask_redeem(uid, cid)
    elif k == "reg":
        launch_pick_region(uid, cid, p[1])
    elif k == "go":
        do_launch(uid, cid, p[1], p[2])
    elif k == "grps":
        show_groups(uid, cid)
    elif k == "grp":
        show_group(uid, cid, p[1])
    elif k == "ga":
        group_action(uid, cid, p[1], p[2])
    elif k == "a" and is_admin(uid):
        admin_route(uid, cid, p)


def on_command(uid, cid, text):
    cmd = text.split()[0].split("@")[0].lower()
    if cmd in ("/start", "/menu"):
        db.clear_state(uid)
        send_main(uid, cid, WELCOME)
    elif cmd == "/cancel":
        db.clear_state(uid)
        send_main(uid, cid, "✅ বাতিল করা হয়েছে।")
    elif cmd == "/admin" and is_admin(uid):
        admin_menu(uid, cid)
    elif cmd == "/help":
        tg.send(cid, HELP)
    elif cmd == "/balance":
        show_balance(uid, cid)
    elif cmd == "/id":
        tg.send(cid, f"আপনার টেলিগ্রাম আইডি: <code>{uid}</code>")
    else:
        tg.send(cid, "অজানা কমান্ড। /menu দিন।")


def on_group_message(m):
    """গ্রুপে শুধু /id, /setgroup, /setverify (এডমিনের জন্য) কাজ করে; বাকি সব উপেক্ষা।"""
    text = (m.get("text") or "").strip()
    if not text.startswith("/"):
        return
    first = text.split()[0]
    cmd, _, target = first.partition("@")
    if target and BOT["username"] and target.lower() != BOT["username"].lower():
        return  # অন্য বটের কমান্ড
    cmd, cid = cmd.lower(), m["chat"]["id"]
    uid = (m.get("from") or {}).get("id")
    if cmd == "/id":
        return tg.send(cid, f"এই চ্যাটের আইডি: <code>{cid}</code>")
    if not is_admin(uid):
        return
    if cmd == "/setgroup":
        db.set_setting("notify_chat", str(cid))
        tg.send(cid, "🔔 এই গ্রুপ এখন <b>নোটিফিকেশন গ্রুপ</b> ✅\nনতুন ইউজার ও লঞ্চের খবর এখানে আসবে।")
        notify_admins(f"✅ নোটিফিকেশন গ্রুপ সেট হয়েছে: <code>{cid}</code>")
    elif cmd == "/setverify":
        db.set_setting("verify_chat", str(cid))
        db.set_setting("verify_on", "1")
        link = ""
        try:
            info = tg.call("getChat", chat_id=cid)
            if info.get("username"):
                link = f"https://t.me/{info['username']}"
            else:
                link = tg.call("exportChatInviteLink", chat_id=cid)
        except TGError:
            pass
        if link:
            db.set_setting("verify_link", link)
        tg.send(cid, "🔒 এই গ্রুপ এখন <b>ভেরিফিকেশন গ্রুপ</b> ✅\n"
                     + ("" if link else "লিংক পাওয়া যায়নি; এডমিন প্যানেল → 🔒 ভেরিফিকেশন → 🔗 জয়েন লিংক থেকে দিন।\n")
                     + "ইউজাররা জয়েন করে বটে ভেরিফাই চাপলে ব্যবহার করতে পারবে।")
        notify_admins(f"✅ ভেরিফিকেশন গ্রুপ সেট হয়েছে: <code>{cid}</code>\nজয়েন লিংক: {esc(link or 'নেই')}")


def on_message(m):
    chat = m["chat"]
    if chat.get("type") != "private":
        return on_group_message(m)
    f = m.get("from")
    if not f:
        return
    cid, uid = chat["id"], f["id"]
    existed = db.user(uid) is not None
    user = db.upsert_user(f)
    if not existed:
        notify_group("new_user", f"🆕 <b>নতুন ইউজার</b>\n👤 {esc(label(user))}\n🆔 <code>{uid}</code>\n"
                                 f"👥 মোট ইউজার: {db.count_users()}\n🕒 {fmt_ts(time.time())}")
    text = (m.get("text") or "").strip()
    if user["banned"] and not is_admin(uid):
        return tg.send(cid, "🚫 আপনার অ্যাকাউন্ট ব্লক করা হয়েছে।")
    doc = m.get("document")
    if doc and is_admin(uid) and (m.get("caption") or "").strip().lower().startswith("/restore"):
        return do_restore(uid, cid, doc)
    cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else None
    # ভেরিফিকেশন গেট (এডমিন ছাড়া)
    if not is_admin(uid) and verify_enabled() and not user["verified"]:
        if text == VERIFY_BTN:
            return do_verify(uid, cid)
        if cmd == "/id":
            return on_command(uid, cid, text)
        return show_verify(uid, cid)
    if text == VERIFY_BTN:
        return send_main(uid, cid, "✅ আপনি আগেই ভেরিফাইড।")
    if cmd:
        return on_command(uid, cid, text)
    st = db.get_state(uid)
    if st and text in st[1].get("map", {}):
        return route(uid, cid, st[1]["map"][text])
    if text in ADMIN_BUTTONS and is_admin(uid):
        db.clear_state(uid)
        return ADMIN_BUTTONS[text](uid, cid)
    if text in MENU:
        db.clear_state(uid)
        return MENU[text](uid, cid)
    if st:
        name, data = st
        if name == "launch_clan":
            if not CLAN_RE.match(text):
                return tg.send(cid, "❌ ক্ল্যান আইডি শুধু সংখ্যা হতে হবে (৪–২০ digit)। আবার লিখুন বা ❌ বাতিল চাপুন।")
            db.clear_state(uid)
            return launch_confirm_prompt(uid, cid, data["region"], text)
        if name == "redeem":
            db.clear_state(uid)
            return do_redeem(uid, cid, text)
        if name.startswith("a_") and is_admin(uid):
            return on_admin_state(uid, cid, name, data, text)
    if CODE_RE.match(text.upper()):  # সরাসরি কুপন কোড পাঠালেও রিডিম হবে
        return do_redeem(uid, cid, text)
    send_main(uid, cid, "মেনু থেকে একটি অপশন বেছে নিন 👇")


def handle_update(u):
    try:
        if "message" in u:
            on_message(u["message"])
    except TGError as e:
        log.warning("Telegram error: %s", e.description)
    except Exception:
        log.exception("update handling failed")
        try:
            src = u.get("message")
            if src and src["chat"].get("type") == "private":
                tg.send(src["chat"]["id"], "⚠️ একটি সমস্যা হয়েছে, আবার চেষ্টা করুন।")
        except Exception:
            pass


# ------------------------------------------------------- ব্যাকআপ / রিস্টোর


def make_backup(reason="অটো", chats=None):
    """ডাটাবেসের কপি এডমিনদের টেলিগ্রামে পাঠায়। ফ্রি হোস্টিংয়ে ডিস্ক মুছে গেলে এখান থেকেই রিস্টোর হবে।"""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        db.backup_to(path)
        name = datetime.now(BDT).strftime("bot-backup-%Y%m%d-%H%M.db")
        for a in chats or config.ADMIN_IDS:
            try:
                tg.send_document(a, path, name, f"💾 ডাটাবেস ব্যাকআপ ({reason}) · {fmt_ts(time.time())}\n"
                                 f"👥 ইউজার: {db.count_users()}\n\nরিস্টোর করতে: এই ফাইলটি ক্যাপশনে /restore লিখে বটে পাঠান।")
            except TGError as e:
                log.warning("backup send failed: %s", e.description)
    finally:
        os.remove(path)


def do_restore(uid, cid, doc):
    if (doc.get("file_size") or 0) > 20 * 1024 * 1024:
        return tg.send(cid, "❌ ফাইল অনেক বড়।")
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        with open(path, "wb") as fh:
            fh.write(tg.download(doc["file_id"]))
        db.restore_from(path)
    except ValueError as e:
        return tg.send(cid, f"❌ রিস্টোর হয়নি: {esc(e)}")
    except TGError as e:
        return tg.send(cid, f"❌ ফাইল আনা যায়নি: {esc(e.description)}")
    finally:
        os.remove(path)
    _live["t"] = 0
    st = db.stats()
    tg.send(cid, f"✅ <b>রিস্টোর সম্পন্ন!</b>\n👥 ইউজার: {st['users']} · 🚀 গ্রুপ: {st['launched']} (চালু: {st['running']})\n"
                 f"💳 ক্রেডিট: 🔹 {st['basic_held']} · 💎 {st['premium_held']}")


def backup_loop():
    while True:
        time.sleep(config.BACKUP_HOURS * 3600)
        try:
            if db.count_users():
                make_backup("অটো")
        except Exception:
            log.exception("backup failed")


def keepalive_loop(url):
    """Render ফ্রি Web Service ১৫ মিনিট রিকুয়েস্ট না পেলে ঘুমায়; নিজের URL-এ পিং করে জাগিয়ে রাখে।"""
    while True:
        time.sleep(600)
        try:
            urllib.request.urlopen(url, timeout=20).read()
        except Exception:
            pass


def on_sigterm(signum, frame):
    """Render বন্ধ/রিডিপ্লয় করার আগে SIGTERM দেয়; যাওয়ার আগে একটি ব্যাকআপ পাঠিয়ে দেয়।"""
    log.info("SIGTERM: শেষ ব্যাকআপ পাঠানো হচ্ছে")
    try:
        if db.count_users():
            make_backup("বন্ধ হওয়ার আগে")
    finally:
        os._exit(0)


# ------------------------------------------------------------ ব্যাকগ্রাউন্ড মনিটর


def monitor_once():
    try:
        live = live_groups(force=True)
    except FFError:
        return
    for g in db.active_groups():
        lv = live.get(g["group_id"])
        new = lv.get("status", "unknown") if lv else "gone"
        if new == g["status"]:
            continue
        db.set_group_status(g["group_id"], new, True if new == "gone" else None)
        if g["status"] == "running" and new != "running":
            try:
                tg.send(g["tg_id"], f"⚠️ আপনার গ্রুপ (ক্ল্যান <code>{esc(g['clan_id'])}</code>) এখন <b>{esc(new)}</b>। 'আমার গ্রুপ' দেখুন।")
            except TGError:
                pass
    try:
        for n in ffg.notifications() or []:
            notify_admins(f"🔔 <b>মেইন সার্ভার নোটিফিকেশন</b>\n{fmt_data(n)}")
    except FFError:
        pass


def monitor_loop():
    while True:
        time.sleep(config.MONITOR_INTERVAL)
        try:
            monitor_once()
        except Exception:
            log.exception("monitor failed")


# ------------------------------------------------------------------- মেইন


def health_server(port):
    """Render 'Web Service' টাইপে পোর্ট খোলা লাগে; PORT সেট থাকলে ছোট একটি /health সার্ভার চলে।"""
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a):
            pass

    HTTPServer(("0.0.0.0", port), H).serve_forever()


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    missing = [k for k in ("BOT_TOKEN", "FFG_API_KEY", "FFG_MASTER_KEY") if not getattr(config, k)]
    if missing or not config.ADMIN_IDS:
        raise SystemExit(f".env এ এগুলো দিন: {', '.join(missing + ([] if config.ADMIN_IDS else ['ADMIN_IDS']))}")
    tg.call("deleteWebhook")
    try:
        me = tg.call("getMe")
        BOT["id"], BOT["username"] = me.get("id"), me.get("username", "")
    except TGError:
        pass
    try:
        tg.set_commands([{"command": "start", "description": "মেনু"}, {"command": "cancel", "description": "বাতিল"},
                         {"command": "balance", "description": "ব্যালেন্স"}, {"command": "help", "description": "সাহায্য"}])
    except TGError:
        pass
    threading.Thread(target=monitor_loop, daemon=True).start()
    threading.Thread(target=backup_loop, daemon=True).start()
    if os.getenv("PORT"):
        threading.Thread(target=health_server, args=(int(os.environ["PORT"]),), daemon=True).start()
    if os.getenv("RENDER_EXTERNAL_URL"):
        threading.Thread(target=keepalive_loop, args=(os.environ["RENDER_EXTERNAL_URL"],), daemon=True).start()
    try:
        signal.signal(signal.SIGTERM, on_sigterm)
    except ValueError:  # মূল থ্রেড ছাড়া চালালে সিগন্যাল বসানো যায় না
        pass
    if not db.count_users():
        notify_admins("ℹ️ বট চালু হয়েছে, ডাটাবেস এখন খালি। রিস্টার্টের পর ডাটা হারিয়ে থাকলে আগের ব্যাকআপ ফাইলটি "
                      "ক্যাপশনে <code>/restore</code> লিখে এখানে পাঠান।")
    pool = ThreadPoolExecutor(max_workers=16)
    offset = 0
    log.info("বট চালু হয়েছে। অ্যাডমিন: %s", sorted(config.ADMIN_IDS))
    while True:
        try:
            for u in tg.updates(offset):
                offset = u["update_id"] + 1
                pool.submit(handle_update, u)
        except TGError as e:
            log.warning("getUpdates: %s", e.description)
            time.sleep(3)
        except KeyboardInterrupt:
            log.info("বন্ধ করা হচ্ছে")
            break


if __name__ == "__main__":
    main()
