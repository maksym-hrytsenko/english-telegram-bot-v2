"""HTTP endpoint for Lexi Reader (SPEC.md 5.4), served from the bot process.

    GET  /reader/ping    -> {"ok": true, "user": "<name>"}
    POST /reader/words   -> {"status": "added"|"exists", "english", "translation", "learned"}

Both need `Authorization: Bearer <key from /reader>` and
`X-Telegram-User-Id: <the key owner's Telegram id>`: the key must belong to
that Telegram user, and the user must be allowed to use the reader
(READER_ALLOWED_TELEGRAM_IDS, the owner by default). A word is added only to
that user's profile. Standard library only:
a ThreadingHTTPServer on READER_API_HOST:READER_API_PORT (127.0.0.1 by
default) behind a TLS reverse proxy (deploy/Caddyfile.reader). Disabled when
READER_API_PORT is not set.
"""

import json
import logging
from collections.abc import Callable
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from core.common import current_user
from core.common.storage.db import Database
from core.common.storage.users import _COLUMNS, _row_to_user
from core.reader.repository import ReaderRepository
from core.reader.service import InvalidWord, ReaderWord, add_from_reader
from core.vocab.repository import VocabRepository

logger = logging.getLogger(__name__)

MAX_BODY = 16 * 1024


def _load_user(db: Database, user_id: int):
    with db.connect() as conn:
        row = conn.execute(f"SELECT {_COLUMNS}, name FROM users WHERE id = ?", (user_id,)).fetchone()
    return (_row_to_user(row), row["name"]) if row else (None, None)


def make_handler(db: Database, allowed_telegram_ids: Callable[[], frozenset[int]]):
    reader = ReaderRepository(db)
    vocab = VocabRepository(db)

    class Handler(BaseHTTPRequestHandler):
        server_version = "LexiReaderAPI/1"

        def _send(self, status: int, body: dict) -> None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _user(self):
            header = self.headers.get("Authorization", "")
            token = header[7:].strip() if header.startswith("Bearer ") else ""
            user_id = reader.user_id_for(token)
            if user_id is None:
                self._send(401, {"error": "invalid key"})
                return None, None
            user, name = _load_user(db, user_id)
            claimed = self.headers.get("X-Telegram-User-Id", "").strip()
            if user is None or not claimed.lstrip("-").isdigit() or int(claimed) != user.telegram_id:
                logger.warning("reader: key of user %s used with Telegram id %r", user_id, claimed)
                self._send(403, {"error": "the key belongs to another Telegram user"})
                return None, None
            if user.telegram_id not in allowed_telegram_ids():
                self._send(403, {"error": "this Telegram user may not use Lexi Reader"})
                return None, None
            return user, name

        def do_GET(self):  # noqa: N802 (http.server API)
            if self.path.rstrip("/") != "/reader/ping":
                self._send(404, {"error": "not found"})
                return
            user, name = self._user()
            if user is not None:
                self._send(200, {"ok": True, "user": name or str(user.telegram_id), "telegram_id": user.telegram_id})

        def do_POST(self):  # noqa: N802
            if self.path.rstrip("/") != "/reader/words":
                self._send(404, {"error": "not found"})
                return
            user, _ = self._user()
            if user is None:
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > MAX_BODY:
                self._send(413 if length > MAX_BODY else 400, {"error": "body required (max 16 KB)"})
                return
            try:
                word = ReaderWord.from_json(json.loads(self.rfile.read(length).decode("utf-8")))
            except (ValueError, InvalidWord) as error:
                self._send(400, {"error": str(error)})
                return
            with current_user.acting_as(user):
                result = add_from_reader(vocab, reader, user.id, word, user.language or "uk")
            logger.info("reader: %s %s for user %s", result.status, result.english, user.id)
            self._send(200, result.to_json())

        def log_message(self, format, *args):  # quiet: requests are logged above
            return

    return Handler


def start(db: Database, host: str, port: int,
          allowed_telegram_ids: Callable[[], frozenset[int]] | None = None) -> ThreadingHTTPServer:
    if allowed_telegram_ids is None:
        import config

        allowed_telegram_ids = config.reader_allowed_telegram_ids
    server = ThreadingHTTPServer((host, port), make_handler(db, allowed_telegram_ids))
    threading.Thread(target=server.serve_forever, name="reader-api", daemon=True).start()
    logger.info("Lexi Reader API on %s:%s", host, server.server_address[1])
    return server
