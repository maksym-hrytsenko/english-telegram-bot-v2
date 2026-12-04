# Сервер і деплой

Бот працює на DigitalOcean Droplet `english-bot` (Frankfurt, Ubuntu 24.04,
$6/міс), IP `167.172.188.139`. Заходити: `ssh root@167.172.188.139`.

## Як це влаштовано

| Що | Де на сервері |
|---|---|
| Код (клон з GitHub, read-only deploy key) | `/home/bot/english-telegram-bot-v2` |
| Токени й ключі | `/home/bot/english-telegram-bot-v2/.env` (не в git) |
| База з прогресом | `/home/bot/english-telegram-bot-v2/data/lexi.db` (не в git) |
| Бекапи бази (останні 14) | `/home/bot/backups/` |
| Автозапуск бота | systemd-сервіс `english-bot` ([deploy/english-bot.service](deploy/english-bot.service)) |
| Щоденний бекап о 03:30 → тобі в Telegram | cron ([deploy/english-bot-backup.cron](deploy/english-bot-backup.cron)) |

Бот працює від окремого користувача `bot`, не від root.

## Випустити нову версію

1. Локально: зміни в гілці → тести зелені → злити в `main` → тег:
   ```bash
   git tag -a v1.1.0 -m "Version 1.1.0" && git push origin main v1.1.0
   ```
2. На сервер:
   ```bash
   ssh root@167.172.188.139 /home/bot/english-telegram-bot-v2/deploy/deploy.sh v1.1.0
   ```
   Скрипт сам: робить бекап бази → забирає версію з GitHub → ставить
   залежності → перезапускає бота → показує, що бот працює (або лог помилки).

Без аргументу деплоїть поточний `main`.

## Відкотитись на попередню версію

```bash
ssh root@167.172.188.139 /home/bot/english-telegram-bot-v2/deploy/deploy.sh v1.0.0
```
Якщо нова версія встигла зіпсувати базу — відновити з бекапу (нижче).

## Корисні команди

```bash
# статус і логи бота (Ctrl+C — вийти)
ssh root@167.172.188.139 systemctl status english-bot
ssh root@167.172.188.139 journalctl -u english-bot -f

# перезапустити / зупинити / запустити
ssh root@167.172.188.139 systemctl restart english-bot
ssh root@167.172.188.139 systemctl stop english-bot
ssh root@167.172.188.139 systemctl start english-bot

# яка версія зараз на сервері
ssh root@167.172.188.139 'cd /home/bot/english-telegram-bot-v2 && git describe --tags --always'

# зробити бекап зараз і отримати в Telegram
ssh root@167.172.188.139 sudo -u bot /home/bot/english-telegram-bot-v2/deploy/backup.sh
```

## Скачати / замінити базу

```bash
# скачати актуальну базу на Mac
ssh root@167.172.188.139 sudo -u bot sqlite3 /home/bot/english-telegram-bot-v2/data/lexi.db ".backup /tmp/lexi.db"
scp root@167.172.188.139:/tmp/lexi.db ~/Downloads/lexi-server.db

# залити базу з Mac на сервер (бот зупиняється на час заміни)
ssh root@167.172.188.139 systemctl stop english-bot
scp ~/Downloads/lexi-server.db root@167.172.188.139:/home/bot/english-telegram-bot-v2/data/lexi.db
ssh root@167.172.188.139 'chown bot:bot /home/bot/english-telegram-bot-v2/data/lexi.db && systemctl start english-bot'
```

Відновити з бекапу: розпакувати `.db.gz` з Telegram або `/home/bot/backups/`
(`gunzip файл.db.gz`) і залити як вище.

## Журнал витрат (usage.jsonl)

Кожен платний виклик API дописує один JSON-рядок у `data/usage.jsonl` (на сервері `/home/bot/english-telegram-bot-v2/data/usage.jsonl`): токени на вході й виході, кеш, модель і оцінку вартості в доларах. Формат однаковий у всіх проєктах на сервері (tripwire, jobradar, english-telegram-bot-v2) і описаний у `core/common/usage_log.py`; поле `feature` показує, на що пішли токени (назва методу `ClaudeProvider`, наприклад `check_sentence`, `review_writing`, `generate_word_material`). Журнал вмикається лише під час запуску бота, тести нічого не записують. Помилка запису не заважає роботі бота.

```sh
# останні виклики
tail -n 20 /home/bot/english-telegram-bot-v2/data/usage.jsonl
# витрати за сьогодні по проєктах (усі проєкти разом)
cat /home/bot/*/data/usage.jsonl | jq -s --arg d "$(date -u +%F)" 'map(select(.ts | startswith($d)))
  | group_by(.project) | map({project: .[0].project, calls: length,
    tokens_in: (map(.input_tokens) | add), tokens_out: (map(.output_tokens) | add), usd: (map(.cost_usd) | add)})'
# на що саме йдуть токени в цьому проєкті
jq -s 'group_by(.feature) | map({feature: .[0].feature, calls: length, usd: (map(.cost_usd) | add)})' /home/bot/english-telegram-bot-v2/data/usage.jsonl
```

Вартість — оцінка за цінами з коду; точні суми показує Anthropic Console (Usage).

## Lexi Reader

Читалка надсилає слова в бот через HTTPS-ендпоінт (SPEC.md 5.4). Один раз на сервері:

```bash
ssh root@167.172.188.139
apt install -y caddy
cp /home/bot/english-telegram-bot-v2/deploy/Caddyfile.reader /etc/caddy/Caddyfile
systemctl reload caddy
# у /home/bot/english-telegram-bot-v2/.env:
#   READER_API_PORT=8085
#   READER_API_PUBLIC_URL=https://167-172-188-139.sslip.io
#   READER_ALLOWED_TELEGRAM_IDS=        # порожньо = лише власник
systemctl restart english-bot
curl -s https://167-172-188-139.sslip.io/reader/ping   # {"error": "invalid key"} — отже, працює
```

Далі в Telegram: `/reader` → адреса, ключ і Telegram ID → у Lexi Reader: Налаштування → «Бот для вивчення англійської». Порт 443 (і 80 для видачі сертифіката) мають бути відкриті у фаєрволі.

## Важливо

- Поки бот працює на сервері, **не запускай його локально з тим самим
  токеном** — Telegram віддасть `409 Conflict`. Для локальних перевірок —
  окремий тестовий бот з іншим токеном у локальному `.env`.
- Змінив `.env` (новий токен/ключ) — скопіюй на сервер і перезапусти:
  ```bash
  scp .env root@167.172.188.139:/home/bot/english-telegram-bot-v2/.env
  ssh root@167.172.188.139 'chown bot:bot /home/bot/english-telegram-bot-v2/.env && chmod 600 /home/bot/english-telegram-bot-v2/.env && systemctl restart english-bot'
  ```
- На сервері код не редагується — тільки через git і `deploy.sh`.
