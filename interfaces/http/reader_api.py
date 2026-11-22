"""HTTP endpoint for Lexi Reader (SPEC.md 5.4), served from the bot process.

    GET  /reader/ping    -> {"ok": true, "user": "<name>"}
    POST /reader/words   -> {"status": "added"|"exists", "english", "translation", "learned"}

Both need `Authorization: Bearer <key from /reader>`. Standard library only:
a ThreadingHTTPServer on READER_API_HOST:READER_API_PORT (127.0.0.1 by
default) behind a TLS reverse proxy (deploy/Caddyfile.reader). Disabled when
READER_API_PORT is not set.
"""

import json
import logging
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


def make_handler(db: Database):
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
            return _load_user(db, user_id)

        def do_GET(self):  # noqa: N802 (http.server API)
            if self.path.rstrip("/") != "/reader/ping":
                self._send(404, {"error": "not found"})
                return
            user, name = self._user()
            if user is not None:
                self._send(200, {"ok": True, "user": name or str(user.telegram_id)})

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


def start(db: Database, host: str, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(db))
    threading.Thread(target=server.serve_forever, name="reader-api", daemon=True).start()
    logger.info("Lexi Reader API on %s:%s", host, server.server_address[1])
    return server
