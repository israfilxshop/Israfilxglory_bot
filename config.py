"""Environment-only configuration. Never commit real credentials."""
import os
BOT_TOKEN=os.getenv('BOT_TOKEN','').strip()
OWNER_ID=int(os.getenv('OWNER_ID','0') or 0)
FFG_BASE=os.getenv('FFG_BASE','https://ffglory.pro').rstrip('/')
FFG_API_KEY=os.getenv('FFG_API_KEY','').strip()
FFG_MASTER_KEY=os.getenv('FFG_MASTER_KEY','').strip()
DB_PATH=os.getenv('DB_PATH','bot.db')
SUPPORT_WA=os.getenv('SUPPORT_WA','').strip()
YOUTUBE_URL=os.getenv('YOUTUBE_URL','').strip()
FACEBOOK_URL=os.getenv('FACEBOOK_URL','').strip()
NOTIFY_CHAT_ID=os.getenv('NOTIFY_CHAT_ID','').strip()
POLL_SECONDS=int(os.getenv('POLL_SECONDS','3'))
