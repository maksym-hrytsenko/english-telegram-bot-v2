"""Local (no AI) checks of a written text: word count and whether each
target word appears in some form ("went" for "go", "studies" for "study")."""

import re

_WORD = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)?")
_FILLERS = {"sb", "sth", "smb", "smth", "someone", "something", "one's", "oneself"}


def words(text: str) -> list[str]:
    return [w.lower().replace("’", "'") for w in _WORD.findall(text or "")]


def count_words(text: str) -> int:
    return len(words(text))


def _forms(base: str) -> set[str]:
    """Regular inflections of one English word, good enough for "was the
    word used": plurals, 3rd person, -ed, -ing, comparatives."""
    b = base.lower()
    forms = {b, b + "s", b + "es", b + "ed", b + "d", b + "ing", b + "er", b + "est", b + "ly"}
    if b.endswith("e"):
        forms |= {b[:-1] + "ing", b[:-1] + "er", b[:-1] + "est"}
    if b.endswith("y") and len(b) > 2 and b[-2] not in "aeiou":
        forms |= {b[:-1] + "ies", b[:-1] + "ied", b[:-1] + "ier", b[:-1] + "iest", b[:-1] + "ily"}
    if len(b) >= 3 and b[-1] not in "aeiouwxy" and b[-2] in "aeiou" and b[-3] not in "aeiou":
        forms |= {b + b[-1] + "ed", b + b[-1] + "ing", b + b[-1] + "er"}  # stop -> stopped
    if b.endswith("ie"):
        forms.add(b[:-2] + "ying")  # lie -> lying
    return forms


def _variants(entry: str) -> list[list[str]]:
    """A base entry like "break (broke, broken)" or "look up sth" -> token
    sequences to look for; the forms in brackets count too."""
    entry = entry.lower().replace("’", "'")
    extra = re.findall(r"\(([^)]*)\)", entry)
    main = re.sub(r"\([^)]*\)", " ", entry)
    alternatives = [main] + [part for group in extra for part in re.split(r"[,/;]", group)]
    result = []
    for alt in alternatives:
        tokens = [t for t in words(alt) if t not in _FILLERS]
        if tokens:
            result.append(tokens)
    return result


def is_used(entry: str, text: str) -> bool:
    """True if every token of the entry appears in the text, in order, each
    in some form, with at most 3 other words between neighbours (so "look
    it up" counts for "look up")."""
    tokens = words(text)
    for variant in _variants(entry):
        if len(variant) == 1:
            if _forms(variant[0]) & set(tokens) or variant[0] in tokens:
                return True
            continue
        options = [_forms(t) | {t} for t in variant]
        for start, token in enumerate(tokens):
            if token not in options[0]:
                continue
            position, ok = start, True
            for needed in options[1:]:
                window = tokens[position + 1 : position + 5]
                hit = next((i for i, t in enumerate(window) if t in needed), None)
                if hit is None:
                    ok = False
                    break
                position += hit + 1
            if ok:
                return True
    return False
