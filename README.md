# ISRAFILXGLORY

Telegram bot using InlineKeyboard navigation. The `/start` handler removes any old persistent Reply Keyboard and then displays the inline menu. Long result lists include Previous / Next / Back navigation.

## Render Web Service
- Build command: `pip install -r requirements.txt`
- Start command: `python bot.py`
- Health check: `/health` (the app listens on `0.0.0.0:$PORT` while Telegram long polling runs).
- No Render Persistent Disk is required. User balances, ledgers, coupons, roles, settings and group ownership are stored in Firebase Realtime Database.

## Environment variables
Set `BOT_TOKEN`, `OWNER_ID`, `FFG_API_KEY`, `FFG_MASTER_KEY`, and `FIREBASE_DATABASE_URL` in Render Environment. Add a Render Secret File named `firebase-service-account.json` containing the complete Firebase service-account JSON. Its runtime path must be `/etc/secrets/firebase-service-account.json`; set `FIREBASE_SERVICE_ACCOUNT_FILE` to that path. Optional: `SUPPORT_WA`, `YOUTUBE_URL`, `FACEBOOK_URL`. Keep all secrets out of GitHub. Rotate any credentials previously exposed in chat or a repository.

## Shared Main Server account
The bot uses one owner-controlled Main Server account. Telegram users have separate Basic/Premium balances and activity records in Firebase Realtime Database. Do not add separate Main Server credentials for each Telegram user. Non-idempotent API timeouts are treated as uncertain and must be reconciled before retrying.

## Firebase setup
- This build uses Firebase Realtime Database only; Cloud Firestore is not used.
- Firebase Admin SDK uses the service-account JSON file on Render. Do not commit or send that JSON file.
- Keep Realtime Database Rules closed to public access (read/write false); the Admin SDK authenticates with the service account.
- Existing SQLite data is not automatically imported. If the previous bot has records to preserve, export/migrate them before switching.

## Important verification notes
A live Main Server test requires valid rotated credentials in Render. The notification-group workflow and payment gateway verification are not implemented in this build.
