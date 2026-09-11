from dataclasses import dataclass
from datetime import datetime

FORMAT_QUICK_ROUND = "quick_round"
FORMAT_GUESS_WORD = "guess_word"


@dataclass
class GameStats:
    user_id: int
    best_score: int
    total_rounds: int
    last_played_at: datetime | None
