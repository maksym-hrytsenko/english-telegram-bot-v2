"""Usage log (core/common/usage_log.py): one JSON line per Claude call, same format in every project."""

import json
from types import SimpleNamespace

import pytest

from core.common import usage_log
from core.common.ai.claude_provider import ClaudeProvider, estimate_cost

FIELDS = {"v", "ts", "project", "feature", "provider", "model", "input_tokens", "output_tokens",
          "cache_read_tokens", "cache_write_tokens", "chars", "cost_usd"}


@pytest.fixture
def log_file(tmp_path):
    path = tmp_path / "data" / "usage.jsonl"
    usage_log.configure(path)
    yield path
    usage_log.configure(None)


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class FakeMessages:
    def create(self, **kwargs):
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text='{"correct": true, "message": "ok"}')],
            usage=SimpleNamespace(input_tokens=700, output_tokens=120),
        )


def provider(model="claude-haiku-5-5"):
    p = ClaudeProvider(api_key="test-key-never-used", model=model)
    p._client = SimpleNamespace(messages=FakeMessages())
    return p


def test_each_call_is_logged_with_the_feature_name(log_file):
    provider().check_sentence("I go.", ["go"])
    provider().generate_example("go", "йти")
    first, second = lines(log_file)
    assert set(first) == FIELDS
    assert first["project"] == "english-telegram-bot-v2"
    assert (first["feature"], second["feature"]) == ("check_sentence", "generate_example")
    assert (first["input_tokens"], first["output_tokens"]) == (700, 120)
    assert first["cost_usd"] == pytest.approx(700 * 0.10 / 1e6 + 120 * 0.50 / 1e6)


def test_dated_model_id_is_priced_by_prefix():
    usage = SimpleNamespace(input_tokens=1_000_000, output_tokens=0)
    assert estimate_cost("claude-haiku-4-5-20251001", usage) == pytest.approx(1.00)
    assert estimate_cost("unknown-model", usage) == 0.0


def test_off_by_default(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    usage_log.configure(None)
    provider().generate_example("go", "йти")
    assert not list(tmp_path.rglob("*.jsonl"))


def test_write_failure_does_not_break_the_call(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    usage_log.configure(blocker / "usage.jsonl")
    try:
        assert provider().generate_example("go", "йти")
    finally:
        usage_log.configure(None)
