"""Inline keyboard layouts for ISRAFILXGLORY."""

def kb(rows):
    return {"inline_keyboard": [[{"text": text, "callback_data": data} for text, data in row] for row in rows]}


def home():
    return kb([
        [("My Account", "account"), ("Pricing & Regions", "pricing")],
        [("Launch Group", "launch"), ("My Groups", "groups")],
        [("Generate Coupon", "coupon:new"), ("Redeem Coupon", "coupon:redeem")],
        [("My Coupons", "coupons"), ("Redeemed Coupons", "redeemed")],
        [("Cancel My Coupon", "coupon:cancel"), ("Transactions", "transactions")],
        [("Group History", "history"), ("Glory Progression", "glory")],
        [("Activity Log", "activity"), ("Notifications", "notifications")],
        [("Support", "support"), ("Social Links", "social")],
        [("Owner Admin Panel", "admin")],
    ])


def back(target="home"):
    return kb([[("⬅ Back", target), ("🏠 Main Menu", "home")]])


def page_nav(index, total, back_target="home"):
    row = []
    if index > 0:
        row.append(("⬅ Previous", "page:prev"))
    if index + 1 < total:
        row.append(("Next ➡", "page:next"))
    rows = [row] if row else []
    rows.append([("⬅ Back", back_target), ("🏠 Main Menu", "home")])
    return kb(rows)


def admin():
    return kb([
        [("Users", "adm:users"), ("Credit Adjustment", "adm:credit")],
        [("Roles & Permissions", "adm:roles"), ("Broadcast", "adm:broadcast")],
        [("Settings", "adm:settings"), ("Cancel Transaction", "adm:cancel_tx")],
        [("Uncertain Operations", "adm:uncertain")],
        [("⬅ Main Menu", "home")],
    ])
