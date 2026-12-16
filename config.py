"""সব সেটিং .env ফাইল বা এনভায়রনমেন্ট ভেরিয়েবল থেকে আসে। কোডে কোনো সিক্রেট রাখা হয়নি।"""
import os
import re

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # python-dotenv না থাকলেও চলবে
    pass


def _ids(value):
    return {int(x) for x in re.split(r"[,\s]+", value or "") if x.strip().lstrip("-").isdigit()}


BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_IDS = _ids(os.getenv("ADMIN_IDS", ""))

FFG_BASE = os.getenv("FFG_BASE", "https://ffglory.pro").rstrip("/")
FFG_API_KEY = os.getenv("FFG_API_KEY", "")
FFG_MASTER_KEY = os.getenv("FFG_MASTER_KEY", "")

TG_API_BASE = os.getenv("TG_API_BASE", "https://api.telegram.org").rstrip("/")
DB_PATH = os.getenv("DB_PATH", "bot.db")

# একজন ইউজার একসাথে সর্বোচ্চ কতগুলো গ্রুপ চালু রাখতে পারবে
MAX_ACTIVE_PER_USER = int(os.getenv("MAX_ACTIVE_PER_USER", "3"))
# কত সেকেন্ড পরপর মেইন সার্ভারের সাথে গ্রুপ স্ট্যাটাস মিলানো হবে
MONITOR_INTERVAL = int(os.getenv("MONITOR_INTERVAL", "120"))

# কত ঘণ্টা পরপর এডমিনকে ডাটাবেস ব্যাকআপ ফাইল পাঠানো হবে (ফ্রি হোস্টিংয়ে ডাটা মুছে গেলে এটাই রক্ষা)
BACKUP_HOURS = float(os.getenv("BACKUP_HOURS", "3"))

# নোটিফিকেশন গ্রুপ (নতুন ইউজার ও লঞ্চের খবর যাবে)। গ্রুপের চ্যাট আইডি, যেমন -1001234567890
NOTIFY_CHAT_ID = os.getenv("NOTIFY_CHAT_ID", "").strip()
# জয়েন-ভেরিফিকেশন: ইউজারকে এই গ্রুপ/চ্যানেলে জয়েন করতে হবে। আইডি বা @username
VERIFY_CHAT_ID = os.getenv("VERIFY_CHAT_ID", "").strip()
# জয়েন করার লিংক (প্রাইভেট গ্রুপ হলে ইনভাইট লিংক)
VERIFY_LINK = os.getenv("VERIFY_LINK", "").strip()
