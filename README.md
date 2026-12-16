# ISRAFILXGLORY

Telegram bot for the FFGlory Reseller API. All navigation is through Telegram **InlineKeyboard** buttons. Long lists and API responses use **Previous / Next / Back / Main Menu** navigation.

## Shared Main Server design

- The bot uses one Main Server account owned by the bot owner. It does not create a Main Server account or request a Main Server password/API key from each Telegram user.
- Each Telegram user's bot-side Basic/Premium balance, ledger, coupon history, and groups are stored separately by Telegram ID in SQLite.
- Redeeming a coupon calls the Main Server with the owner's configured API Key and Master Key. After a confirmed response, the returned credits are added to the redeemer's bot-side balance.
- Generating a coupon reserves credits from that Telegram user's bot-side balance and calls the Main Server. The coupon is sent privately to the requesting Telegram user. If the provider rejects the request definitively, the local reservation is refunded. If the result is uncertain, the reservation is held for owner reconciliation and the bot does not retry automatically.
- Group launch reserves the user's bot-side credit before calling the Main Server. A definitive failure refunds the local reservation; an uncertain result is held for reconciliation.
- Main Server-wide history, transactions, notifications, and coupon lists are owner-only because the Main Server account is shared. The owner may explicitly grant Admin/Reseller panel access with individual permissions; no role receives wildcard access automatically. Non-owner users see their own bot-side records. Users can only control groups associated with their Telegram account; the owner can manage all groups returned by the shared Main Server account.

## Main Server API functions

The client implements the documented endpoints:

- `GET /api/auth/me` (owner's shared account information)
- `GET /api/pricing`
- `POST /api/client/auto-clan-group`
- `GET /api/client/my-groups`
- `POST /api/client/group-action` (`restart`, `stop`, `delete`, `get-glory`, `get-clan-info`)
- `POST /api/client/create-coupon`
- `GET /api/client/my-coupons`
- `GET /api/client/redeemed-coupons`
- `POST /api/client/redeem-coupon`
- `POST /api/client/cancel-coupon`
- `GET /api/client/transactions`
- `POST /api/client/cancel-transaction`
- `GET /api/client/group-history`
- `GET /api/client/glory-progression`
- `GET /api/client/activity-log`
- `GET /api/client/notifications`

The owner-only panel can grant the explicit permissions `panel`, `users`, `credit`, `ban`, `broadcast`, `settings`, `cancel_tx`, and `uncertain` to delegated Admin/Reseller roles. The Owner always retains full access.

The documented Signup endpoint is intentionally not used: this design uses the owner's existing shared Main Server account, not one account per Telegram user.

## Files

- `bot.py` — Telegram polling, menus, user flows, Main Server actions
- `keyboards.py` — InlineKeyboard menus and navigation
- `clients.py` — Telegram and FFGlory API clients
- `db.py` — SQLite schema, per-user balances, ledger, operation reservations
- `config.py` — environment configuration
- `requirements.txt` — Python dependencies
- `render.yaml` — Render worker and persistent disk
- `env.example.txt` — environment variable template
- `.gitignore` — excludes secrets and local database files

## Render setup

1. Upload each source file to the root of `https://github.com/israfilxshop/Israfilxglory_bot`.
2. In Render, create a Blueprint from the repository and deploy the worker.
3. Set these Environment Variables in Render:
   - `BOT_TOKEN` — Telegram bot token
   - `OWNER_ID` — your numeric Telegram user ID
   - `FFG_API_KEY` — the rotated API Key for your Main Server account
   - `FFG_MASTER_KEY` — the rotated Master Key
   - `SUPPORT_WA` — WhatsApp support URL (optional)
   - `YOUTUBE_URL` — YouTube URL (optional)
   - `FACEBOOK_URL` — Facebook URL (optional)
4. Keep the Render persistent disk mounted at `/var/data`; `DB_PATH` is configured as `/var/data/israfilxglory.db`.
5. Start command: `python bot.py`.

## Security

- Never upload `.env`, real API keys, Master Keys, Telegram bot tokens, or database files to GitHub.
- If a key/token was previously pasted into a chat or committed, rotate it before deployment.
- Do not share the Render environment variable values.
- A timeout after a non-idempotent Main Server POST is treated as an uncertain outcome. Do not repeat coupon generation, redemption, cancellation, or group launch until the owner reconciles the Main Server result.

## Verification limits

Syntax and local SQLite accounting checks can be run without credentials. A live Main Server integration test requires valid rotated credentials configured in Render; no live API success is claimed until it is actually tested.
