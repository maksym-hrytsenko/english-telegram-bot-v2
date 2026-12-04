"""Usage log: one JSON line per paid API call (tokens and estimated cost in USD).

Every project of the owner on the server (tripwire, jobradar, english-telegram-bot-v2)
writes the same format into its own data/usage.jsonl, so the files can be grepped
and summed together, for example spend per project:

    cat /home/bot/*/data/usage.jsonl | jq -s 'group_by(.project)
        | map({project: .[0].project, calls: length, usd: (map(.cost_usd) | add)})'

Line format, version 1 (keep it identical in every project):

    {"v": 1, "ts": "2026-12-03T17:06:00Z", "project": "english-telegram-bot-v2", "feature": "check_sentence",
     "provider": "anthropic", "model": "claude-haiku-5-5", "input_tokens": 812,
     "output_tokens": 95, "cache_read_tokens": 0, "cache_write_tokens": 0,
     "chars": 0, "cost_usd": 0.000129}

Off until configure() is called at startup, so tests and one-off scripts write nothing.
A failed write is logged and never breaks the call that spent the money.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT = "english-telegram-bot-v2"
FORMAT_VERSION = 1

log = logging.getLogger(__name__)

_path: Path | None = None
_lock = threading.Lock()


def configure(path: Path | str | None) -> None:
    """Start (a path) or stop (None) writing the usage log."""
    global _path
    _path = Path(path) if path else None


def _tokens(usage: Any, name: str) -> int:
    try:
        return int(getattr(usage, name, 0) or 0)
    except (TypeError, ValueError):
        return 0


def record(feature: str, *, model: str, usage: Any = None, cost_usd: float = 0.0,
           provider: str = "anthropic", chars: int = 0) -> None:
    """Append one line: `usage` is the API response's usage object (or None for non-token APIs)."""
    if _path is None:
        return
    entry = {
        "v": FORMAT_VERSION,
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "project": PROJECT,
        "feature": feature,
        "provider": provider,
        "model": model,
        "input_tokens": _tokens(usage, "input_tokens"),
        "output_tokens": _tokens(usage, "output_tokens"),
        "cache_read_tokens": _tokens(usage, "cache_read_input_tokens"),
        "cache_write_tokens": _tokens(usage, "cache_creation_input_tokens"),
        "chars": int(chars),
        "cost_usd": round(float(cost_usd), 8),
    }
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    try:
        with _lock:
            _path.parent.mkdir(parents=True, exist_ok=True)
            with _path.open("a", encoding="utf-8") as fh:
                fh.write(line)
    except OSError as exc:
        log.warning("usage log write failed: %s", exc)
