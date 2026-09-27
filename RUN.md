# Команди запуску

> ⚠️ Бойовий бот працює на сервері (див. [DEPLOY.md](DEPLOY.md)). Команди нижче з тим самим токеном у `.env` конфліктують із ним (`409 Conflict`) — для локального запуску спершу зупини бота на сервері або використовуй окремого тестового бота.

Кожен блок нижче — самодостатня команда: копіюєш повністю один блок і вставляєш у термінал (новий термінал теж підійде, нічого активувати заздалегідь не треба).

## 1. Звичайний режим (бойовий — зміни зберігаються назавжди)

```bash
cd /Users/maksymhrytsenko/Projects/english-telegram-bot-v2 && source .venv/bin/activate && python -m interfaces.telegram.bot
```

## 2. Тестовий режим (TEST_MODE) — зміни НЕ зберігаються

Бот працює на одноразовій копії бази; все "вивчене" під час тесту зникає при наступному запуску.

```bash
cd /Users/maksymhrytsenko/Projects/english-telegram-bot-v2 && source .venv/bin/activate && TEST_MODE=true python -m interfaces.telegram.bot
```

## 3. Зупинити бота

Натиснути `Ctrl+C` у тому терміналі, де він запущений (команда 1 або 2).

## 4. Дізнатись свій Telegram ID

Найшвидше: напиши будь-що боту **@userinfobot** у Telegram (офіційний бот Telegram) — він одразу відповість твоїм числовим ID. Встав це число в `.env`:
```
ALLOWED_TELEGRAM_USER_ID=<число, яке він написав>
```

Альтернатива: якщо `ALLOWED_TELEGRAM_USER_ID` лишити як є (некоректне значення) і запустити бота (команда 1 чи 2), і потім написати щось своєму боту в Telegram — він сам у відповідь напише твій ID.

Після того як встановиш правильний ID — збережи `.env` і перезапусти бота.

## 5. Прогнати автотести проєкту

```bash
cd /Users/maksymhrytsenko/Projects/english-telegram-bot-v2 && source .venv/bin/activate && python -m pytest -q
```

## 6. Перезапустити міграцію слів (якщо додаси нові файли в import/)

```bash
cd /Users/maksymhrytsenko/Projects/english-telegram-bot-v2 && source .venv/bin/activate && python migrate_old_data.py
```
