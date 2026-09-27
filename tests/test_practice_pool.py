import json
from datetime import datetime, timedelta

from core.common.ai.fake_provider import FakeProvider
from core.common.ai.provider import AIGenerationError
from core.practice import content, pool
from core.practice.models import SOURCE_AI, SOURCE_FAKE, SOURCE_PREPARED
from core.practice.repository import PracticeRepository

NOW = datetime(2026, 9, 26, 12, 0)


def _blitz(n: int) -> dict:
    return {"q": f"question {n}", "options": ["a", "b", "c", "d"], "answer": "a"}


def _seed(repo, count=3):
    repo.sync_prepared("blitz", [(f"z{n}", _blitz(n)) for n in range(count)])


class FailingProvider(FakeProvider):
    is_fake = False

    def generate_practice_tasks(self, mode, examples, avoid, count):
        raise AIGenerationError("down")


class RealLookingProvider(FakeProvider):
    """Returns one broken, one duplicate and one good task."""

    is_fake = False

    def generate_practice_tasks(self, mode, examples, avoid, count):
        self.examples, self.avoid = examples, avoid
        return [{"q": "broken"}, _blitz(0), _blitz(99)]


def test_prepared_tasks_come_first_and_each_is_shown_once(db):
    repo = PracticeRepository(db)
    _seed(repo, 3)
    first = pool.next_tasks(repo, FakeProvider(), 1, "blitz", 2)
    assert len(first) == 2 and all(t.source == SOURCE_PREPARED for t in first)
    for t in first:
        repo.record_answer(1, t.id, True, NOW)
    rest = repo.unseen_tasks(1, "blitz", 10)
    assert len(rest) == 1 and rest[0].id not in {t.id for t in first}


def test_ai_generates_more_once_the_file_is_used_up(db):
    repo = PracticeRepository(db)
    _seed(repo, 2)
    notified = []
    got = pool.next_tasks(repo, FakeProvider(), 1, "blitz", 5, on_generate=lambda: notified.append(1))
    assert len(got) == 5
    assert notified == [1]
    assert [t.source for t in got][:2] == [SOURCE_PREPARED, SOURCE_PREPARED]
    assert {t.source for t in got[2:]} == {SOURCE_FAKE}
    # stored: the next round finds the rest of the generated batch without a new request
    assert len(repo.unseen_tasks(1, "blitz", 100)) == 2 + pool.BLITZ_GENERATE_BATCH


def test_generated_tasks_are_validated_and_deduplicated(db):
    repo = PracticeRepository(db)
    _seed(repo, 1)
    provider = RealLookingProvider()
    added = pool.generate(repo, provider, "blitz")
    assert [t.payload["q"] for t in added] == ["question 99"]
    assert added[0].source == SOURCE_AI
    assert provider.examples == [_blitz(0)]
    assert provider.avoid == ["question 0"]


def test_without_ai_the_oldest_answered_tasks_are_reused(db):
    repo = PracticeRepository(db)
    _seed(repo, 3)
    tasks = repo.unseen_tasks(1, "blitz", 3)
    for i, t in enumerate(tasks):
        repo.record_answer(1, t.id, True, NOW + timedelta(minutes=i))
    got = pool.next_tasks(repo, FailingProvider(), 1, "blitz", 2)
    assert [t.id for t in got] == [tasks[0].id, tasks[1].id]


def test_wrong_answer_goes_to_mistakes_and_leaves_after_two_correct_in_a_row(db):
    repo = PracticeRepository(db)
    _seed(repo, 1)
    task = repo.unseen_tasks(1, "blitz", 1)[0]
    assert repo.record_answer(1, task.id, False, NOW) is False
    assert [t.id for t in repo.mistake_tasks(1, 10)] == [task.id]
    repo.record_answer(1, task.id, True, NOW)
    repo.record_answer(1, task.id, False, NOW)  # the streak starts over
    repo.record_answer(1, task.id, True, NOW)
    assert repo.count_mistakes(1) == 1
    repo.record_answer(1, task.id, True, NOW)
    assert repo.count_mistakes(1) == 0


def test_accept_after_all_undoes_the_last_wrong_answer(db):
    repo = PracticeRepository(db)
    _seed(repo, 1)
    task = repo.unseen_tasks(1, "blitz", 1)[0]
    was = repo.record_answer(1, task.id, False, NOW)
    repo.accept_after_all(1, task.id, was)
    assert repo.count_mistakes(1) == 0


def test_sync_updates_edited_tasks_and_drops_fake_ones(db, tmp_path):
    repo = PracticeRepository(db)
    path = tmp_path / "blitz.json"
    path.write_text(json.dumps({"mode": "blitz", "tasks": [{"id": "z1", **_blitz(1)}]}), encoding="utf-8")
    assert content.sync_content(repo, tmp_path) == {"blitz": 1}
    task = repo.unseen_tasks(1, "blitz", 1)[0]
    repo.record_answer(1, task.id, False, NOW)
    pool.generate(repo, FakeProvider(), "blitz")

    edited = {"id": "z1", "q": "edited", "options": ["a", "b", "c", "d"], "answer": "b"}
    path.write_text(json.dumps({"mode": "blitz", "tasks": [edited]}), encoding="utf-8")
    content.sync_content(repo, tmp_path)
    assert repo.get_task(task.id).payload["q"] == "edited"
    assert repo.count_mistakes(1) == 1  # progress kept
    assert repo.sample_payloads("blitz", 100) == [repo.get_task(task.id).payload]  # fake ones gone


def test_blitz_record(db):
    repo = PracticeRepository(db)
    assert repo.record_blitz(1, 5, NOW) == (5, True)
    assert repo.record_blitz(1, 3, NOW) == (5, False)
    repo.record_round(1, NOW)
    stats = repo.get_stats(1)
    assert (stats.rounds_played, stats.blitz_best) == (3, 5)
