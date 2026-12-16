"""ffglory.pro Reseller API এবং Telegram Bot API ক্লায়েন্ট (শুধু requests দিয়ে)।"""
import requests


class FFError(Exception):
    """status=None মানে নেটওয়ার্ক সমস্যা। unsent=True মানে রিকুয়েস্ট নিশ্চিতভাবে সার্ভারে পৌঁছায়নি।"""

    def __init__(self, message, status=None, unsent=False):
        super().__init__(message)
        self.message = message
        self.status = status
        self.unsent = unsent


class FFGlory:
    def __init__(self, base, api_key, master_key, timeout=30):
        self.base, self.api_key, self.master_key, self.timeout = base, api_key, master_key, timeout

    def _call(self, method, path, json=None, params=None, auth=True):
        params = dict(params or {})
        headers = {}
        if auth:
            params["api_key"] = self.api_key
            headers["x-api-key"] = self.master_key
        try:
            r = requests.request(
                method, self.base + path, params=params, headers=headers, json=json,
                timeout=(10, self.timeout),
            )
        except requests.RequestException as e:
            # URL-এ api_key থাকে, তাই মূল এরর লগে/মেসেজে দেওয়া হয় না
            unsent = isinstance(e, requests.ConnectTimeout) or "Failed to establish" in str(e)
            raise FFError("সার্ভারের সাথে যোগাযোগ করা যায়নি", None, unsent=unsent) from None
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code >= 400:
            msg = data.get("error") if isinstance(data, dict) else None
            raise FFError(msg or f"HTTP {r.status_code}", r.status_code)
        return data

    def me(self):
        return self._call("GET", "/api/auth/me")

    def pricing(self):
        return self._call("GET", "/api/pricing", auth=False)

    def launch(self, region, clan_id):
        return self._call("POST", "/api/client/auto-clan-group", json={"region": region, "clan_id": clan_id})

    def my_groups(self):
        d = self._call("GET", "/api/client/my-groups")
        return d.get("groups", []) if isinstance(d, dict) else d

    def action(self, action, group_id):
        return self._call("POST", "/api/client/group-action", json={"action": action, "group_id": group_id})

    def redeem(self, code):
        return self._call("POST", "/api/client/redeem-coupon", json={"code": code})

    def notifications(self):
        d = self._call("GET", "/api/client/notifications")
        return d.get("notifications", []) if isinstance(d, dict) else d


class TGError(Exception):
    def __init__(self, description, code=None):
        super().__init__(description)
        self.description, self.code = description, code


class TG:
    def __init__(self, token, base="https://api.telegram.org"):
        self.base, self.token = base, token
        self.url = f"{base}/bot{token}/"

    def call(self, method, _t=30, **params):
        try:
            r = requests.post(self.url + method, json=params, timeout=_t)
            data = r.json()
        except (requests.RequestException, ValueError):
            raise TGError("Telegram নেটওয়ার্ক সমস্যা") from None  # URL-এ টোকেন থাকে, তাই চেইন করা হয়নি
        if not data.get("ok"):
            raise TGError(data.get("description", "unknown"), data.get("error_code"))
        return data["result"]

    def updates(self, offset, timeout=50):
        return self.call("getUpdates", _t=timeout + 10, offset=offset, timeout=timeout,
                         allowed_updates=["message", "callback_query"])

    def send(self, chat_id, text, reply_markup=None):
        p = {"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
        if reply_markup:
            p["reply_markup"] = reply_markup
        return self.call("sendMessage", **p)

    def edit(self, chat_id, message_id, text, reply_markup=None):
        p = {"chat_id": chat_id, "message_id": message_id, "text": text, "parse_mode": "HTML",
             "disable_web_page_preview": True, "reply_markup": reply_markup or {"inline_keyboard": []}}
        try:
            return self.call("editMessageText", **p)
        except TGError as e:
            if "not modified" in e.description:
                return None
            raise

    def send_document(self, chat_id, path, filename, caption=""):
        try:
            with open(path, "rb") as fh:
                r = requests.post(self.url + "sendDocument", data={"chat_id": chat_id, "caption": caption},
                                  files={"document": (filename, fh)}, timeout=60)
            data = r.json()
        except (requests.RequestException, ValueError):
            raise TGError("Telegram নেটওয়ার্ক সমস্যা") from None
        if not data.get("ok"):
            raise TGError(data.get("description", "unknown"), data.get("error_code"))

    def download(self, file_id):
        info = self.call("getFile", file_id=file_id)
        try:
            r = requests.get(f"{self.base}/file/bot{self.token}/{info['file_path']}", timeout=60)
            r.raise_for_status()
        except requests.RequestException:
            raise TGError("ফাইল ডাউনলোড ব্যর্থ") from None
        return r.content

    def answer(self, cb_id, text=None, alert=False):
        try:
            self.call("answerCallbackQuery", callback_query_id=cb_id, text=text or "", show_alert=alert)
        except TGError:
            pass

    def set_commands(self, commands):
        self.call("setMyCommands", commands=commands)
