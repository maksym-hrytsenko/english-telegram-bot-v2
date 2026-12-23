# English Telegram Bot v2

A multi-user Telegram bot for learning English from Ukrainian or Russian: daily vocabulary with spaced repetition, grammar units with exercises, mixed training, and writing practice checked by an LLM. Content is shared; progress and interface language are per user.

[Українська версія](README.uk.md) · Status: in use, running on my Linux server.

## What it does

- **📚 Words of the day:** a pack of 10 new and 10 learned words; modes: flashcards, matching pairs, translation, gap-fill sentences, text with the words; pronunciation (text-to-speech); "difference" notes for easily confused words. New words come from the CEFR levels (A1–C2) the user ticks.
- **✍️ Add a word:** spelling check, translation and three example sentences from the LLM.
- **📖 Grammar:** 145 units with theory (in English, translation on request) and exercises.
- **🎯 Training:** 8 task types separately or mixed, a mistakes review, a blitz mode.
- **📝 Writing:** a text on a topic or with the pack's words; the LLM scores it, lists mistakes and corrects them. A misused word gets an explanation of how to use that same word, not a swap for another one.
- **🎙 Speaking and voice input:** voice messages are transcribed locally with Whisper (free, in a short-lived child process). In any mode that waits for text, a voice message counts as the typed answer; in Speaking mode the LLM lists what was said wrong or unnaturally and shows a natural version.
- **💼 IT terms** for developers.
- **📖 Lexi Reader integration:** words tapped in my iPhone book reader arrive here with their sentence and translation.
- **📊 Statistics:** day streak, medals, progress per section; reminders.
- **🏆 Weekly rating:** users compete by points for exercises, study days, grammar units and texts; results arrive every Monday.
- **Access control:** the owner always has access; others via an allow-list, open access, or an in-bot request that the owner approves.

## Architecture

```
core/                     all logic; knows nothing about Telegram
  common/                 i18n (uk, ru), user model, answer matching, TTS,
                          ai/ (LLMProvider: Claude + FakeProvider for tests), storage (SQLite, migrations)
  vocab/ grammar/ practice/ writing/ speech/ terms/ motivation/ notifications/ reader/
interfaces/telegram/      the only layer that talks to Telegram: handlers, menus, keyboards
interfaces/http/          endpoint for the Lexi Reader integration
content/                  prepared content in git (≈5,500 leveled words, grammar, exercises)
  translations/<lang>/    the same content in other languages
locales/<lang>.json       bot texts in other languages
```

Each `core` module has its own models and repository; `interfaces/telegram` is the only place that maps a Telegram `chat_id` to a `User`. The LLM sits behind an `LLMProvider` interface, so the bot runs and is tested without an API key (`FakeProvider`). Full specification: [SPEC.md](SPEC.md) (Ukrainian).

## Tech stack

Python, pyTelegramBotAPI, SQLite, Anthropic API (Claude), gTTS, pytest, systemd on a Linux server.

## Run it

```sh
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q          # 942 tests, offline (FakeProvider)
```

Settings go into `.env` (git-ignored): `TELEGRAM_BOT_TOKEN`, `ALLOWED_TELEGRAM_USER_ID`, optional `ALLOWED_TELEGRAM_USER_IDS` and `OPEN_ACCESS`, optional `ANTHROPIC_API_KEY` (without it the bot uses `FakeProvider`). Local run and test mode: [RUN.md](RUN.md); server deployment: [DEPLOY.md](DEPLOY.md) (Ukrainian).

## Tests

942 tests run without network access: exercises and answer matching, grammar content, translations completeness (a test blocks content without its Russian translation), Claude response parsing, bot integration flows.
