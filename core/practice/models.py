from dataclasses import dataclass

SOURCE_PREPARED = "prepared"  # content/practice/<mode>.json
SOURCE_AI = "ai"  # generated once the file was used up, stored so it is paid for once
SOURCE_FAKE = "fake"  # FakeProvider placeholders (run without an API key), dropped at startup


@dataclass
class PracticeTask:
    id: int
    mode: str
    key: str
    payload: dict  # the task's fields, format per mode: content/practice/README.md
    source: str


@dataclass
class PracticeStats:
    rounds_played: int
    blitz_best: int
    mistakes: int  # tasks currently in "Робота над помилками"
