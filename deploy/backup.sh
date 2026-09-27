#!/usr/bin/env bash
# Back up the SQLite database: keep a local copy (last 14) and send it to the
# bot owner in Telegram. Runs daily from cron and before every deploy.
# Usage (as the bot user): backup.sh [--no-telegram]
set -euo pipefail

APP_DIR=/home/bot/english-telegram-bot-v2
BACKUP_DIR=/home/bot/backups
KEEP=14

cd "$APP_DIR"
env_value() { grep -E "^$1=" .env | head -1 | cut -d= -f2- | tr -d '"' | xargs; }

db_path="$(env_value DB_PATH)"
db_path="${db_path:-./data/lexi.db}"
mkdir -p "$BACKUP_DIR"
backup="$BACKUP_DIR/lexi-$(date +%Y-%m-%d_%H%M).db"

# .backup is safe while the bot is writing, unlike a plain cp
sqlite3 "$db_path" ".backup '$backup'"
gzip -f "$backup"
ls -1t "$BACKUP_DIR"/lexi-*.db.gz | tail -n +$((KEEP + 1)) | xargs -r rm --
echo "Backup: $backup.gz"

if [ "${1:-}" != "--no-telegram" ]; then
    curl -sS -o /dev/null --fail \
        -F chat_id="$(env_value ALLOWED_TELEGRAM_USER_ID)" \
        -F document=@"$backup.gz" \
        -F caption="🗄 Щоденний бекап бази $(date +%Y-%m-%d)" \
        "https://api.telegram.org/bot$(env_value TELEGRAM_BOT_TOKEN)/sendDocument"
    echo "Sent to Telegram"
fi
