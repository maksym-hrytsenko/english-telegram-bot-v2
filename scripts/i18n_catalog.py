"""Developer tool: collects every bot text that has to be translated (the
Ukrainian source strings) and reports the ones missing from a catalog.

    python -m scripts.i18n_catalog ru            # list missing keys
    python -m scripts.i18n_catalog ru --json     # missing keys as a JSON skeleton

Sources: first arguments of t()/tr()/label()/ctx.t() calls, module constants
translated at their use site, and data shown through menu.label()/t()
(menu labels, study/practice modes, medals, writing criteria).
"""

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN = ["interfaces", "core"]
CALLS = {"t", "tr", "label"}
# module constants that are passed to t() where they are used
CONSTANTS = {
    "interfaces/telegram/bot.py": {"HELP_TEXT", "GREETING_TEXT"},
    "interfaces/telegram/keyboards.py": {"NOTE_LABEL"},
    "interfaces/telegram/handlers/practice.py": {"SKIP_LABEL", "MIX_TEXT"},
    "interfaces/telegram/handlers/vocab.py": {"CARD_HIDDEN_TEXT", "MATCH_TITLE"},
    "interfaces/telegram/handlers/grammar.py": {"_ANSWER_HINTS", "_DEFAULT_ANSWER_HINT"},
    "interfaces/telegram/menu.py": {"MENU_HINT"},
}


def _strings(node):
    for n in ast.walk(node):
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            yield n.value


def from_code() -> set[str]:
    keys = set()
    for folder in SCAN:
        for path in (ROOT / folder).rglob("*.py"):
            rel = str(path.relative_to(ROOT))
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
                    if name in CALLS and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                        keys.add(node.args[0].value)
                if isinstance(node, ast.Assign) and rel in CONSTANTS:
                    targets = {t.id for t in node.targets if isinstance(t, ast.Name)}
                    if targets & CONSTANTS[rel]:
                        value = node.value
                        if isinstance(value, ast.Dict):
                            keys.update(v.value for v in value.values if isinstance(v, ast.Constant))
                        else:
                            keys.update(_strings(value))
    return keys


def from_data() -> set[str]:
    sys.path.insert(0, str(ROOT))
    from core.motivation.streak import MEDALS
    from core.practice.modes import PRACTICE_MODES
    from core.vocab.study_modes import STUDY_MODES
    from core.writing.models import CRITERIA
    from interfaces.telegram import menu

    keys = set()
    for m in menu._MENUS.values():
        keys.update(m.labels)
    for mode in STUDY_MODES:
        keys.update({mode.label, mode.description})
        for v in mode.variants:
            keys.update({v.title, v.description})
    for mode in PRACTICE_MODES:
        keys.update({mode.label, mode.description})
    keys.update(m.title for m in MEDALS)
    keys.update(title for _, title in CRITERIA)
    return keys


CYRILLIC = set("абвгґдеєжзиіїйклмнопрстуфхцчшщьюяАБВГҐДЕЄЖЗИІЇЙКЛМНОПРСТУФХЦЧШЩЬЮЯ")


def all_keys() -> set[str]:
    return {k for k in from_code() | from_data() if CYRILLIC & set(k)}


def missing(lang: str) -> list[str]:
    path = ROOT / "locales" / f"{lang}.json"
    catalog = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return sorted(k for k in all_keys() if not catalog.get(k))


if __name__ == "__main__":
    lang = sys.argv[1]
    keys = missing(lang)
    if "--json" in sys.argv:
        print(json.dumps({k: "" for k in keys}, ensure_ascii=False, indent=1))
    else:
        print(f"{len(keys)} missing")
        for k in keys:
            print(repr(k))
