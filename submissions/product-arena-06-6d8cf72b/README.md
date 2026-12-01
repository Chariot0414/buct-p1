# note_builder — structure-anchored reading notes

`note_builder.py` turns one paper (text extracted from a PDF, or supplied as `.txt` / `.md`) into a section-aligned reading note whose every claim carries a verifiable anchor, and checks the note against the source mechanically.

## Architecture

| File | Role |
|---|---|
| `SKILL.md` | the procedure the agent follows (contract → plan → fill → check → repair → result.json → gate) |
| `scripts/note_builder.py` | outline detection, card skeleton, anchor/number/coverage checks, Markdown rendering, self-test |
| `scripts/verify_contract.py` | deterministic `result.json` gate against `case.json` (verbatim copy of the shared spec file; do not edit) |
| `references/note_schema.md` | field dictionary, anchor rules, flag → repair table |
| `examples/minimal_example.md` | synthetic input → commands → output shape |

## Dependencies

- Python 3.8+ **standard library only**. No pip install, no network call.
- `pdftotext` / `pdftoppm` are *probed* (`shutil.which`) for PDF input, never required: the script consumes text, so any extractor works and its absence is a documented fallback (report `status="unable"` when no text layer exists).
- Input decoding: UTF-8, UTF-8-BOM, GB18030; latin-1 is a last-resort fallback and is recorded in the report as `decode_encoding`.

## Run locally

```bash
# 1. the paper's own structure, section ids and spans
python3 scripts/note_builder.py --source paper.md --outline --json-out outline.json
# 2. paper-card skeleton pre-pointed at plausible sections
python3 scripts/note_builder.py --source paper.md --cards --json-out notes.json
# 3. after filling notes.json: check it against the source
python3 scripts/note_builder.py --source paper.md --notes notes.json \
        --check --json-out check.json --md-out repair.md
# 4. render the reusable Markdown note
python3 scripts/note_builder.py --source paper.md --notes notes.json \
        --to-markdown --md-out note.md
# 5. contract gate (last action of every run)
python3 scripts/verify_contract.py --case case.json --result result.json
```

Exit codes: `0` ran, `1` critical violations with `--fail-on-critical`, `2` unreadable input / usage. JSON goes to `--json-out` or stdout; use `--fail-on-critical` in scripts that must stop on a broken note. `--source` also accepts a materials directory (largest text file wins), a `paper.json` whose longest string field holds the extracted text, and refuses binary documents with a `pdftotext` hint instead of tracebacking.

## Self-tests (offline, tempfile-based)

```
python3 -B scripts/note_builder.py --self-test
python3 -B scripts/verify_contract.py --self-test
```

The first prints `SELF-TEST PASS` after 16 checks over 14 fixtures: nested outline, valid card accepted, number-format tolerance, absent quote, invented number, coarse anchor, unnoted section, inferred structure, Markdown ids, card skeleton, empty notes, GB18030 + BOM decoding, reference-list suppression, directory resolve, binary refusal, blank input.

## Scope and limits

- It does **not** read PDFs itself, does **not** OCR, does **not** translate.
- Heading detection covers markdown (`#`), numbered (`2.1`), Roman/letter, named and Chinese `一、`/`1 ` headings; a document with no headings falls back to paragraph clustering and says `structure_inferred: true`.
- The checker verifies *traceability*, not *truth*: a verified quote can still be misread. Semantic adequacy (does the note capture the argument?) remains the model's job and the human's review.
- Number comparison uses the numeric core only, so unit reformatting (`12.5 mg/mL` vs `12.5 mg ml-1`, `1,200` vs `1200`) is not flagged.
- The 40-char anchor floor is character-based, so it is stricter for CJK than for English (40 CJK characters ≈ a full sentence).

## Maintenance

- New section kinds: append `(kind, keywords)` to `SECTION_KINDS` — first match wins, so put specific kinds first.
- New card fields: extend `CARD_FIELDS` / `CARD_LIST_FIELDS` / `CARD_LABELS` / `CARD_KIND_HINT`; `--cards` and `--check` pick them up with no other change.
- New flag: add it in `check_notes` with an explicit `severity`, then add one fixture that triggers it and one legitimate input that must not. Keep `references/note_schema.md` in sync — it is the contract a human reviewer reads.

## Licence

Provided for the Bohrium × BUCT P1 submission. Standard-library-only code; reuse and adapt freely with attribution. `scripts/verify_contract.py` is a verbatim copy of the shared contest file and keeps its own terms.
