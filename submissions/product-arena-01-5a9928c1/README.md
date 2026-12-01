# Bilingual term-lock translation skill — README

Two scripts and a procedure for translating scientific literature between Chinese and
English so the result stays **checkable**: one locked rendering per term, a stable
paragraph/sentence id on both sides, and a mechanical audit that proves nothing was dropped
or silently changed.

## Architecture (file → role)

| File | Role |
|---|---|
| `SKILL.md` | Procedure: contract → direction/audience/scope → term table → chunked translation → `--align` → `--check` → `result.json` → `verify_contract.py`. |
| `scripts/term_bilingual.py` | Domain tool: `--extract` (candidate terms, never translations), `--align` (ids + `missing_translation`/`extra_target`), `--check` (term lock + protected elements, per unit with evidence), `--glossary-out` (frozen table), `--self-test` (13 fixtures). |
| `scripts/verify_contract.py` | Contract gate for `result.json` against `case.json`. Copied verbatim from the shared harness — do not edit. |
| `references/translation_rules.md` | Preserve/repair checklist with zh↔en examples; usable as a human reviewer's key. |
| `examples/minimal_example.md` | One synthetic snippet → commands → output shape. Not an evaluation case. |

## Dependencies

None. Python 3.8+, standard library only (`argparse`, `difflib`, `json`, `os`, `re`,
`sys`, `tempfile`). No pip, no network, no external binary. Degrades gracefully: an
unreadable file exits 2 with a message, an empty file yields an empty report, a binary
(PDF) file warns and asks for extracted text, and a missing `--terms` table downgrades term
checking to a warning instead of failing.

## Run it locally

```
python3 scripts/term_bilingual.py --source src.md --extract --json-out terms.json
python3 scripts/term_bilingual.py --source src.md --target tgt.md --align \
        --json-out align.json --md-out align.md
python3 scripts/term_bilingual.py --source src.md --target tgt.md --terms terms.json \
        --check --json-out check.json --md-out check.md --fail-on-critical
python3 scripts/term_bilingual.py --terms terms.json --glossary-out glossary.json
python3 scripts/verify_contract.py --case /input/case.json --result result.json
```

Exit codes: `0` report produced (flags are data, not failures), `1` a critical flag exists
**and** `--fail-on-critical` was passed, `2` unreadable input or usage error. `--json-out`
writes JSON to a file and prints a one-line summary to stdout; without it the JSON goes to
stdout and the summary to stderr, so `... | jq .` stays clean.

## Self-tests

```
python3 -B scripts/term_bilingual.py --self-test      # 13 fixtures, exit 0
python3 -B scripts/verify_contract.py --self-test     # 5 fixtures + 2 shape probes
```

The fixtures pair positives and negatives per failure mode: consistent zh→en pair (clean),
one term rendered two ways (`term_inconsistent`), a dropped `mg/mL` (`unit_lost`), `does not
inhibit` → `inhibits` (`negation_lost`), a paragraph missing from the target
(`missing_translation`), reformatted math (`math_changed`), plus anti-false-positive
(equivalent units, 不同, scientific notation, lexical negation), extraction, glossary and
GB18030/empty-input probes. All use `tempfile`, run offline, leave no state.

## Scope and limits (what it deliberately does not do)

- It does **not** translate and never proposes a rendering. `--extract` proposes *terms*;
  the agent pins each rendering to the material and marks the rest
  `needs_author_confirmation`.
- It does **not** judge style, fluency or register — only consistency and preservation,
  which is what a script can decide.
- Unit equivalence covers SI symbols and common translated words (`h`↔`小时`, `%`,
  `mg/mL`↔`mg·mL⁻¹`, `5×10^4`↔`5×10⁴`). A missing unit is critical; an unrecognised but
  equivalent form is a false positive you fix by extending `UNIT_EQUIV`.
- Numbers written as Chinese numerals or `百分之X` are not recognised (`50%` → `百分之五十`
  reads as a lost number); values reformatted beyond the recognised equivalences
  (`1.5 × 10^3` vs `1500`) are reported on purpose — keep the source form or extend the map.
- Alignment falls back to protected-element signatures when unit counts differ; a document
  whose paragraph boundaries were destroyed is reported as `missing_translation` /
  `extra_target`, never silently guessed.
- Hedges, negation and citations are lexicon-based (zh and en); unknown words are ignored,
  never guessed. Fenced code is excluded from splitting and checks; display math is one unit
  and must be preserved byte-identically.

## Maintenance

- **Term table**: extend by adding entries to the JSON given to `--terms`. Optional keys:
  `variants` (accepted renderings), `rejected` (must not appear), `status`
  (`locked` / `needs_author_confirmation`), `note`. Commit the sorted `--glossary-out` form
  next to the papers it serves.
- **Lexicons**: `HEDGE_B1..B3`, `NEG_STRONG`, `NEG_SKIP`, `HEDGE_STRICT`, `UNIT_TOKENS`,
  `UNIT_EQUIV` at the top of `term_bilingual.py` are plain lists. Add a word only together
  with a fixture proving it fires (or does not); a checker that cries wolf gets ignored.
- **New protected element**: add a regex constant, a helper, one check in `check_report`,
  and a positive *and* a negative fixture.

## Licence

MIT for the two scripts in this directory, matching the contest submission terms.
Third-party content: none — every lexicon entry and fixture sentence was written for this
skill; no paper text, evaluation case or prepared answer is included.
