"""Translate the bot's Ukrainian content into another learning language
(SPEC.md 5.1) with the Claude Message Batches API (50% of the normal price).

CALLS THE REAL ANTHROPIC API (config.ANTHROPIC_API_KEY) - per CLAUDE.md, run
`submit` only after the user explicitly approved it with the estimate.

    python -m scripts.translate_content estimate               # no API call: requests + cost
    python -m scripts.translate_content submit [--parts words,notes] [--limit N]
    python -m scripts.translate_content collect <batch_id>     # waits, then writes the files

What gets translated (only what is not translated yet, so runs can resume):
    words      words.translation (data/lexi.db, with the reviewed translation fixes applied)
    notes      content/vocab_notes/*.json
    sentences  content/vocab_sentences/*.json ("uk")
    grammar    content/grammar/unit_*.json (*_uk fields)
    practice   content/practice/*.json (uk, explanation, situation, Ukrainian q)
into content/translations/<lang>/ (the format the bot loads, see
core/vocab/translations.py, core/grammar/translations.py, core/practice/translations.py).

Every result is validated before it is written (same keys, blanks "___" and
Markdown markers kept); a bad item is reported and left untranslated - the bot
shows Ukrainian for it until a later run fixes it.
"""

import argparse
import csv
import json
import re
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTENT = ROOT / "content"
STATE_FILE = ROOT / "data" / "translation_batches.json"  # data/ is gitignored

PRICES = {  # $ per 1M tokens, standard (batch = half): input, output
    "claude-haiku-4-5": (1.0, 5.0),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-opus-5-5": (4.0, 20.0),
}
LANG_NAMES = {"ru": "Russian"}

CHUNK = {"words": 120, "notes": 25, "sentences": 80, "practice": 50}
GRAMMAR_CHUNK_CHARS = 9000

SYSTEM = (
    "You translate study materials of an English-learning Telegram bot from Ukrainian into natural "
    "{lang_name}, for a {lang_name}-speaking learner. Translate the way a native {lang_name} teacher would "
    "write it - natural, idiomatic, not word-for-word; keep the meaning, register and length.\n"
    "Rules:\n"
    "- Translate only the Ukrainian text. English words, sentences and examples stay exactly as they are.\n"
    "- Keep formatting exactly: line breaks, Markdown markers (*bold*, _italic_, `code`), the blank ___, "
    "numbering, arrows, emoji. Replace the 🇺🇦 flag with 🌐.\n"
    "- For a word translation give the most common meanings, short, comma-separated, like the source.\n"
    "- Answer with ONE JSON object only, no Markdown fence, no comments: exactly the same keys and "
    "structure as the input object, with the Ukrainian values replaced by their translations."
)


# --- content sources ----------------------------------------------------------


@dataclass
class Unit:
    """One request: `items` is the JSON object sent (Ukrainian values) and
    expected back translated."""

    custom_id: str
    part: str
    items: dict
    meta: dict = field(default_factory=dict)


def _load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _out_dir(lang: str) -> Path:
    return CONTENT / "translations" / lang


def _chunks(pairs: list, size: int):
    for i in range(0, len(pairs), size):
        yield i // size, pairs[i : i + size]


def word_sources(db_path: Path) -> dict[str, str]:
    """english -> Ukrainian translation, with the reviewed fixes applied."""
    fixes = {}
    for path in sorted((CONTENT / "translation_fixes").glob("*.tsv")):
        with open(path, encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f, delimiter="\t"):
                fixes[row["english"]] = row["new"]
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute("SELECT english, translation FROM words ORDER BY id").fetchall()
    finally:
        conn.close()
    return {english: fixes.get(english, translation) for english, translation in rows}


def build_units(lang: str, parts: set[str], db_path: Path) -> list[Unit]:
    out = _out_dir(lang)
    units: list[Unit] = []

    if "words" in parts:
        done = _load_json(out / "words.json")
        todo = [(e, uk) for e, uk in word_sources(db_path).items() if e not in done]
        for n, chunk in _chunks(todo, CHUNK["words"]):
            # value: "translation  ‹english›" so the model sees what the word means
            units.append(Unit(f"words-{n:04d}", "words", {e: uk for e, uk in chunk}))

    if "notes" in parts:
        done = _load_json(out / "notes.json")
        notes = {}
        for path in sorted((CONTENT / "vocab_notes").glob("*.json")):
            notes.update({i["word"]: i["note"] for i in _load_json(path)})
        todo = [(w, n) for w, n in notes.items() if w not in done]
        for n, chunk in _chunks(todo, CHUNK["notes"]):
            units.append(Unit(f"notes-{n:04d}", "notes", dict(chunk)))

    if "sentences" in parts:
        done = _load_json(out / "sentences.json")
        todo = []
        for path in sorted((CONTENT / "vocab_sentences").glob("*.json")):
            for item in _load_json(path).get("words", []):
                for s in item["sentences"]:
                    if s["en"] not in done:
                        todo.append((s["en"], s["uk"], s["answer"]))
        for n, chunk in _chunks(todo, CHUNK["sentences"]):
            # keys are short ids; the full English sentence is given as context
            items = {f"s{i}": {"en": en.replace("___", answer), "uk": uk} for i, (en, uk, answer) in enumerate(chunk)}
            units.append(Unit(f"sentences-{n:04d}", "sentences", items, {"keys": {f"s{i}": c[0] for i, c in enumerate(chunk)}}))

    if "grammar" in parts:
        for path in sorted((CONTENT / "grammar").glob("unit_*.json")):
            data = _load_json(path)
            unit_no = data["unit"]
            if (out / "grammar" / path.name).exists():
                continue
            theory = {f"t{i}": {k: b[k + "_uk"] for k in ("title", "body") if b.get(k + "_uk")}
                      for i, b in enumerate(data.get("theory", []))}
            exercises = {}
            for ex in data.get("exercises", []):
                fields = {k: ex[k + "_uk"] for k in ("prompt", "explanation", "items", "options") if ex.get(k + "_uk")}
                if fields:
                    exercises[ex["ref"]] = fields
            pieces, current, size = [], {}, 0
            for key, value in [*(("T:" + k, v) for k, v in theory.items()), *(("E:" + k, v) for k, v in exercises.items())]:
                length = len(json.dumps(value, ensure_ascii=False))
                if current and size + length > GRAMMAR_CHUNK_CHARS:
                    pieces.append(current)
                    current, size = {}, 0
                current[key] = value
                size += length
            if current:
                pieces.append(current)
            for i, piece in enumerate(pieces):
                units.append(Unit(f"grammar-{unit_no:03d}-{i}", "grammar", piece,
                                  {"unit": unit_no, "file": path.name, "pieces": len(pieces),
                                   "theory_count": len(data.get("theory", []))}))

    if "practice" in parts:
        cyr = re.compile("[а-яіїєґ]", re.IGNORECASE)
        for path in sorted((CONTENT / "practice").glob("*.json")):
            done = _load_json(out / "practice" / path.name)
            todo = []
            for task in _load_json(path).get("tasks", []):
                fields = {f: task[f] for f in ("uk", "explanation", "situation", "q")
                          if isinstance(task.get(f), str) and cyr.search(task[f])}
                if fields and task["id"] not in done:
                    todo.append((task["id"], fields))
            for n, chunk in _chunks(todo, CHUNK["practice"]):
                units.append(Unit(f"practice-{path.stem}-{n:03d}", "practice", dict(chunk), {"mode": path.stem}))

    return units


# --- requests -------------------------------------------------------------------


def _model_key(model: str) -> str:
    return next((k for k in PRICES if model.startswith(k)), model)


def request_params(unit: Unit, model: str, lang: str) -> dict:
    text = json.dumps(unit.items, ensure_ascii=False, indent=0)
    params = {
        "model": model,
        "max_tokens": min(16000, 1000 + len(text)),  # Cyrillic ~2-3 chars per token: generous
        "system": SYSTEM.format(lang_name=LANG_NAMES[lang]),
        "messages": [{"role": "user", "content": text}],
    }
    if not _model_key(model).startswith("claude-haiku-4-5"):
        params["output_config"] = {"effort": "low"}  # adaptive-thinking models: a translation needs little
    return params


def estimate(units: list[Unit], model: str) -> dict:
    """Rough token counts from characters (Cyrillic ~2.3 chars/token, Latin ~4)."""
    def tokens(s: str) -> float:
        cyr = len(re.findall("[а-яіїєґА-ЯІЇЄҐёЁыЫэЭъЪ]", s))
        return cyr / 2.3 + (len(s) - cyr) / 4

    system_tokens = tokens(SYSTEM) + 20
    inp = sum(system_tokens + tokens(json.dumps(u.items, ensure_ascii=False)) for u in units)
    out = sum(tokens(json.dumps(u.items, ensure_ascii=False)) * 1.05 for u in units)
    price_in, price_out = PRICES.get(_model_key(model), PRICES["claude-haiku-4-5"])
    standard = inp / 1e6 * price_in + out / 1e6 * price_out
    by_part = {}
    for u in units:
        by_part[u.part] = by_part.get(u.part, 0) + 1
    return {"requests": len(units), "by_part": by_part, "input_tokens": int(inp), "output_tokens": int(out),
            "standard_usd": round(standard, 2), "batch_usd": round(standard / 2, 2)}


# --- results ----------------------------------------------------------------------

_MARKERS = ("___", "*", "`", "\n")


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def _same_shape(src, dst) -> bool:
    if isinstance(src, dict):
        return isinstance(dst, dict) and src.keys() == dst.keys() and all(_same_shape(src[k], dst[k]) for k in src)
    if isinstance(src, list):
        return isinstance(dst, list) and len(src) == len(dst) and all(_same_shape(a, b) for a, b in zip(src, dst))
    return isinstance(dst, str) and bool(dst.strip())


def validate(src, dst) -> str | None:
    """None if `dst` is a usable translation of `src`, else why not."""
    if not _same_shape(src, dst):
        return "different keys/structure"
    for a, b in zip(_strings(src), _strings(dst)):
        for marker in _MARKERS:
            if a.count(marker) != b.count(marker):
                return f"{marker!r} count changed in {a[:40]!r}"
        if "🇺🇦" in b:
            return "Ukrainian flag left"
    return None


def parse_json(text: str):
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned)
    return json.loads(cleaned)


def apply_result(unit: Unit, translated: dict, lang: str) -> tuple[int, list[str]]:
    """Writes the valid items of one unit; returns (written, problems)."""
    out = _out_dir(lang)
    problems, good = [], {}
    if unit.part == "sentences":
        src_for = {k: v["uk"] for k, v in unit.items.items()}
        for key, uk in src_for.items():
            value = translated.get(key)
            value = value.get("uk") if isinstance(value, dict) else value
            why = validate(uk, value)
            if why:
                problems.append(f"{key}: {why}")
            else:
                good[unit.meta["keys"][key]] = value
    else:
        for key, src in unit.items.items():
            why = validate(src, translated.get(key))
            if why:
                problems.append(f"{key}: {why}")
            else:
                good[key] = translated[key]

    if unit.part in ("words", "notes", "sentences"):
        path = out / f"{unit.part}.json"
        data = _load_json(path)
        data.update(good)
        _write(path, data)
    elif unit.part == "practice":
        path = out / "practice" / f"{unit.meta['mode']}.json"
        data = _load_json(path)
        data.update(good)
        _write(path, data)
    elif unit.part == "grammar":
        # pieces of one unit are collected in a temp file until all arrived
        partial_path = out / "grammar" / f".{unit.meta['file']}.partial"
        partial = _load_json(partial_path)
        partial.setdefault("pieces", {})[unit.custom_id] = good
        partial["meta"] = unit.meta
        _write(partial_path, partial)
        if len(partial["pieces"]) == unit.meta["pieces"] and not problems:
            merged = {k: v for piece in partial["pieces"].values() for k, v in piece.items()}
            theory = [merged.get(f"T:t{i}", {}) for i in range(unit.meta["theory_count"])]
            exercises = {k[2:]: v for k, v in merged.items() if k.startswith("E:")}
            _write(out / "grammar" / unit.meta["file"], {"unit": unit.meta["unit"], "theory": theory, "exercises": exercises})
            partial_path.unlink()
    return len(good), problems


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=isinstance(data, dict)) + "\n", encoding="utf-8")


# --- commands ---------------------------------------------------------------------


def _client():
    import anthropic

    import config

    return anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY or None)


def cmd_submit(units: list[Unit], model: str, lang: str) -> str:
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request

    client = _client()
    batch = client.messages.batches.create(
        requests=[Request(custom_id=u.custom_id, params=MessageCreateParamsNonStreaming(**request_params(u, model, lang)))
                  for u in units]
    )
    state = _load_json(STATE_FILE) if STATE_FILE.exists() else {}
    state[batch.id] = {"lang": lang, "model": model, "units": [u.__dict__ for u in units]}
    _write(STATE_FILE, state)
    return batch.id


def cmd_collect(batch_id: str, poll_seconds: int = 60) -> None:
    state = _load_json(STATE_FILE).get(batch_id)
    if state is None:
        raise SystemExit(f"Unknown batch {batch_id} (not in {STATE_FILE})")
    units = {u["custom_id"]: Unit(**u) for u in state["units"]}
    client = _client()
    while True:
        batch = client.messages.batches.retrieve(batch_id)
        if batch.processing_status == "ended":
            break
        print(f"{batch.processing_status}: {batch.request_counts.processing} processing, "
              f"{batch.request_counts.succeeded} done", flush=True)
        time.sleep(poll_seconds)
    written, problems, usage_in, usage_out = 0, [], 0, 0
    for result in client.messages.batches.results(batch_id):
        unit = units[result.custom_id]
        if result.result.type != "succeeded":
            problems.append(f"{unit.custom_id}: {result.result.type}")
            continue
        message = result.result.message
        usage_in += message.usage.input_tokens
        usage_out += message.usage.output_tokens
        text = next((b.text for b in message.content if b.type == "text"), "")
        try:
            translated = parse_json(text)
        except json.JSONDecodeError:
            problems.append(f"{unit.custom_id}: not JSON (stop_reason={message.stop_reason})")
            continue
        n, unit_problems = apply_result(unit, translated, state["lang"])
        written += n
        problems.extend(f"{unit.custom_id}/{p}" for p in unit_problems)
    price_in, price_out = PRICES.get(_model_key(state["model"]), PRICES["claude-haiku-4-5"])
    cost = (usage_in / 1e6 * price_in + usage_out / 1e6 * price_out) / 2
    print(f"Written: {written} items. Tokens: {usage_in} in / {usage_out} out ≈ ${cost:.2f} (batch price).")
    if problems:
        print(f"{len(problems)} problems (left untranslated; a new `submit` retries them):")
        for p in problems[:50]:
            print("  ", p)


def main(argv=None) -> int:
    import config

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["estimate", "submit", "collect"])
    parser.add_argument("batch_id", nargs="?")
    parser.add_argument("--lang", default="ru")
    parser.add_argument("--model", default=config.LLM_MODEL)
    parser.add_argument("--parts", default="words,notes,sentences,grammar,practice")
    parser.add_argument("--limit", type=int, help="only the first N requests (a trial run)")
    parser.add_argument("--db", default=config.DB_PATH)
    args = parser.parse_args(argv)

    if args.command == "collect":
        if not args.batch_id:
            parser.error("collect needs a batch id")
        cmd_collect(args.batch_id)
        return 0
    units = build_units(args.lang, set(args.parts.split(",")), Path(args.db))
    if args.limit:
        units = units[: args.limit]
    est = estimate(units, args.model)
    print(json.dumps(est, indent=1))
    if args.command == "submit":
        if not units:
            print("Nothing to translate.")
            return 0
        print(f"Submitted batch: {cmd_submit(units, args.model, args.lang)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
