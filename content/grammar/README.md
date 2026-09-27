# Grammar content

One file per curriculum unit: `unit_001.json` … `unit_145.json`. Loaded by
`core/grammar/content.py`; the unit number and `title` must match
`CURATED_TOPICS` in `core/grammar/topics.py`.

```json
{
  "unit": 1,
  "title": "…",
  "version": 1,
  "theory": [
    {"title": "…", "body": "…", "title_uk": "…", "body_uk": "…"}
  ],
  "exercises": [
    {"ref": "1.4", "type": "fill_blank", "prompt": "Instruction\n\nSentence with ___",
     "prompt_uk": "…", "answers": ["is working", "'s working"],
     "explanation": "…", "explanation_uk": "…"},
    {"ref": "1.2", "type": "multiple_choice", "prompt": "…", "prompt_uk": "…",
     "options": ["…", "…"], "correct_index": 1}
  ]
}
```

- `type`: `fill_blank` (prompt contains `___`), `multiple_choice`,
  `transform`, `error_correction`.
- `ref` is the book's exercise number; a sentence with several blanks is
  split into one item per blank (`2.5a`, `2.5b`, …) with the other blanks
  filled in.
- Theory text is sent with Telegram legacy Markdown: `*bold*` only, no `_`,
  backticks or `[`.
- Every answer must be accepted by `check_curated_text`
  (`core/grammar/exercises.py`); list alternative forms explicitly
  (e.g. both "I'd" and "I would").
- `explanation`/`explanation_uk` are optional but must come in pairs.

`tests/test_grammar_content.py` validates all of the above.
