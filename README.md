# ISRAFILXGLORY

Telegram bot using InlineKeyboard navigation. The `/start` handler removes any old persistent Reply Keyboard and then displays the inline menu. Long result lists include Previous / Next / Back navigation.

## Render Web Service
- Build command: `pip install -r requirements.txt`
- Start command: `python bot.py`
- Health check: `/health` (the app listens on `0.0.0.0:$PORT` while Telegram long polling runs).
- Add a persistent disk mounted at `/var/data` and set `DB_PATH=/var/data/israfilxglory.db`. Persistent disks require an eligible paid Render plan; without persistent storage SQLite data may be lost on restart/redeploy.

## Environment variables
Set `BOT_TOKEN`, `OWNER_ID`, `FFG_API_KEY`, and `FFG_MASTER_KEY` in Render Environment. Optional: `SUPPORT_WA`, `YOUTUBE_URL`, `FACEBOOK_URL`. Keep all secrets out of GitHub. Rotate any credentials previously exposed in chat or a repository.

## Shared Main Server account
The bot uses one owner-controlled Main Server account. Telegram users have separate local Basic/Premium balances and activity records in SQLite. Do not add separate Main Server credentials for each Telegram user. Non-idempotent API timeouts are treated as uncertain and must be reconciled before retrying.

## Important verification notes
A live Main Server test requires valid rotated credentials in Render. The notification-group workflow and payment gateway verification are not implemented in this build.
