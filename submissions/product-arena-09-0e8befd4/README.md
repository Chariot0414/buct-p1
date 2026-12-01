# nanopub_build — assertion-level nanopublications

`nanopub_build.py` takes an assertion set drafted from one paper, checks that each assertion is atomic, qualified, evidenced and traceable, and exports a deterministic TriG nanopublication set plus a plain JSON export that always parses.

## Architecture

| File | Role |
|---|---|
| `SKILL.md` | the procedure the agent follows (contract → draft → validate → repair → dedupe/stats → export → result.json → gate) |
| `scripts/nanopub_build.py` | assertion validation, TriG + JSON export, dedupe, stats, self-test |
| `scripts/verify_contract.py` | deterministic `result.json` gate against `case.json` (verbatim copy of the shared spec file; do not edit) |
| `references/nanopub_schema.md` | field dictionary, flag → repair table, TriG shape, id scheme |
| `examples/minimal_example.md` | synthetic assertion set → commands → output shape |

## Dependencies

- Python 3.8+ **standard library only**: `json` plus hand-written TriG. No rdflib, no pip install, no network call.
- `pdftotext` / `pdftoppm` are *probed* for PDF input, never required: the script consumes text and reports `status="unable"` when no text layer exists.
- Input decoding: UTF-8, UTF-8-BOM, GB18030; latin-1 as a documented last resort.
- TriG is UTF-8 with escaped quotes, backslashes and control characters. A parser is not needed to use the file, but if one is absent downstream, `--json-out` carries the same graph as arrays of triples with expanded IRIs.

## Run locally

```bash
# validate the assertion set against the paper text
python3 scripts/nanopub_build.py --input assertions.json --source paper.txt \
        --validate --json-out validate.json
# near-duplicates and coverage
python3 scripts/nanopub_build.py --input assertions.json --source paper.txt \
        --dedupe --stats --json-out coverage.json
# export TriG + JSON (deterministic: re-running reproduces the same bytes)
python3 scripts/nanopub_build.py --input assertions.json --source paper.txt \
        --validate --trig nanopubs.trig --json-out export.json
# contract gate (last action of every run)
python3 scripts/verify_contract.py --case case.json --result result.json
```

Exit codes: `0` ran, `1` critical violations with `--fail-on-critical`, `2` unreadable input / usage. JSON goes to `--json-out` or stdout.

## Self-tests (offline, tempfile-based)

```
python3 -B scripts/nanopub_build.py --self-test
python3 -B scripts/verify_contract.py --self-test
```

The first prints `SELF-TEST PASS` after 12 checks over 11 fixtures: a clean 3-assertion set, four-graph deterministic TriG (balanced braces, stable ids), an `inferred` analysis accepted, a compound assertion, an absent quote, a 900-char quote, a truncated qualification, an analysis typed `direct`, near-duplicate merging, per-band/per-type/per-section stats, missing provenance, and an empty set.

## Scope and limits

- It does **not** read PDFs itself, does **not** OCR, does **not** translate, and does **not** decide what the paper means.
- Checks are lexical: `compound_assertion` uses relation classes and conjunction structure, `missing_condition` uses a qualifier lexicon, `evidence_quote_absent` uses whitespace-normalised substring matching. A cleaner wording can still be wrong — semantic correctness stays with the model and the reviewer.
- `direct` vs `inferred` is detected from interpretation markers; a paraphrase that avoids all markers passes as `direct`. Use `inference_note` honestly.
- TriG is checked by a brace scanner, not a full parser: the shape (4 named graphs per nanopublication, escaped literals, balanced braces) is guaranteed, but no schema validation is performed. Ship `export.json` alongside the `.trig`.
- Ids are `sha256(assertion + source identity)[:16]`; changing that seed changes every `urn:nanopub:` id.

## Maintenance

- New relation classes: extend `RELATION_GROUPS` and, if it should map to an IRI, `PREDICATE_CLASS`.
- New qualifiers: extend `HEDGE_TERMS` (approximations) or `SCOPE_TERMS` (conditions), never both for the same word; add a fixture for each.
- New flags: add them in `check_assertion` with an explicit severity and a self-test fixture, and keep `references/nanopub_schema.md` in sync.

## Licence

Provided for the Bohrium × BUCT P1 submission. Standard-library-only code; reuse and adapt freely with attribution. `scripts/verify_contract.py` is a verbatim copy of the shared contest file and keeps its own terms.
