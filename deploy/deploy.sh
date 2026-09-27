#!/usr/bin/env bash
# Deploy a version of the bot on the server.
# Usage (as root): deploy.sh [branch-or-tag]   (default: main)
set -euo pipefail

APP_DIR=/home/bot/english-telegram-bot-v2
REF="${1:-main}"

as_bot() { sudo -u bot -H bash -c "cd '$APP_DIR' && $1"; }

echo "==> Backing up the database"
as_bot "deploy/backup.sh --no-telegram"

echo "==> Fetching $REF"
as_bot "git fetch --quiet --tags --force origin"
if as_bot "git rev-parse --quiet --verify 'refs/remotes/origin/$REF'" >/dev/null; then
    target="origin/$REF"
else
    target="$REF"
fi
as_bot "git checkout --quiet --detach '$target'"

echo "==> Installing dependencies"
as_bot ".venv/bin/pip install --quiet --disable-pip-version-check -r requirements.txt"

echo "==> Restarting the bot"
cp "$APP_DIR/deploy/english-bot.service" /etc/systemd/system/english-bot.service
cp "$APP_DIR/deploy/english-bot-backup.cron" /etc/cron.d/english-bot-backup
systemctl daemon-reload
systemctl restart english-bot
sleep 5

if systemctl is-active --quiet english-bot; then
    echo "==> Deployed $(as_bot 'git describe --tags --always') - bot is running"
else
    echo "!!! The bot is NOT running. Last log lines:"
    journalctl -u english-bot -n 30 --no-pager
    exit 1
fi
