from dataclasses import dataclass


@dataclass
class User:
    id: int
    telegram_id: int
    # Language the user learns English from (core/common/i18n.py); None until
    # chosen at the first /start - treated as the default (Ukrainian) meanwhile.
    language: str | None = None
