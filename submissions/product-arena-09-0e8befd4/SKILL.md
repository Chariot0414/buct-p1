---
name: assertion-level-nanopublications
description: Split a paper's conclusions into atomic, individually checkable assertions, bind each to a minimal verbatim evidence span with a locatable position, complete the provenance chain, and export a deterministic TriG nanopublication set plus a plain JSON fallback. Use when a task mentions Nanopublication / 纳米出版物 / 断言拆解 / 证据绑定 / 来源元数据 / assertion-level extraction / "make the paper's claims machine-readable" / TriG / RDF export / semantic publishing, or asks for claims with evidence spans and confidence. Do NOT use for free-form summarising, a single-question answer about a paper, literature review across papers, or prose polishing.
---

# Assertion-level nanopublications

## 1. What this skill changes about the job

A bare model asked for a "nanopublication" writes one paragraph into one `assertion` field, attaches a page of text as "evidence", names the paper and stops. Nothing in that output can be checked: the paragraph mixes three claims, the evidence span proves none of them specifically, the qualifier that limited the claim is gone, and no downstream program can parse the result as a graph. This skill replaces it with a mechanical loop:

1. draft **one claim per assertion** — subject, predicate, object, polarity, conditions, confidence, and `direct` vs `inferred`;
2. bind each assertion to a **minimal verbatim quote** (≤ 400 chars) plus section and page/line;
3. let `--validate` flag compound assertions, dropped qualifications, absent quotes, over-long quotes, unflagged interpretation and missing provenance;
4. merge near-duplicates (`--dedupe`), check coverage (`--stats`), and export **TriG** (4 named graphs per nanopublication, content-addressed `urn:nanopub:` ids) plus a plain JSON export that always parses.

You supply the claims. `scripts/nanopub_build.py` decides whether each one is atomic, located, qualified and machine-readable.

## 2. When to invoke / when not to

Invoke when the case contains any of: Nanopublication / 纳米出版物 / 断言拆解 / 断言校验 / 证据绑定 / 证据片段 / 来源元数据 / 溯源 / TriG / RDF / JSON-LD / "machine-readable claims" / "assertion set" / "claim-evidence pairs" / semantic publishing — with a paper or a draft assertion set in `/input/`.

Do **not** invoke for a summary, a single factual question, a cross-paper review, or prose work. If the case wants nanopublications **and** another artifact, produce the assertion set here and say in `status_note` what the other artifact covers.

## 3. Inputs at run time

| Item | Where | Notes |
|---|---|---|
| Case contract | `/input/case.json` | `case_id` + `output_contract`; **read it first**, field names vary |
| Task statement | `/input/task.md` | how many assertions, which sections, required fields, target serialisation |
| Paper / materials | under `/input/` | glob it; both the paper text and any supplied draft belong here |
| Working dir | `/app/work` | extracted text, `assertions.json`, validation reports, `.trig` |
| Deliverables | `/app/output/` | `result.json` mandatory; `assertions.json`, `nanopubs.trig`, `export.json` beside it |

Budget: **64 model requests, 900 s wall clock, 16384 tokens per response**. **Save an honest partial deliverable early** — a validated 12-assertion set in `result.json` beats an unfinished 40-assertion plan. If `case.json` is absent, do the work and record `status="partial"` with the missing path in `uncertainty`; never invent a contract.

## 4. Procedure (in order; step 6 is not optional)

**Step 1 — Read the contract (≈1 request).** `python3 /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --scaffold /app/work/result.skeleton.json` lists the fields the grader reads. Copy them into `/app/work/plan.md`.

**Step 2 — Get the paper's text and its section ids (≈2 requests).** Probe `shutil.which` for `pdftotext`; if there is no text layer, say so and stop pretending (`status="unable"` for assertion extraction). Fix the source metadata once, at the top of `/app/work/assertions.json`:

```json
{"case_id": "…",
 "source": {"title": "…", "authors": ["…"], "year": 2020, "doi": "…", "file": "paper.txt", "version": "1"},
 "assertions": []}
```

Title, authors, year are mandatory for the provenance graph; a DOI is strongly preferred. Never guess any of them.

**Step 3 — Split the paper's conclusions into assertions (≈4–12 requests, budget-aware).** Work section by section (Abstract, then Results, then Discussion/Conclusion), 3–6 assertions per section. One assertion = one claim that can be true or false on its own:

```json
{"id": "a7", "text": "Dapagliflozin lowered fasting glucose in streptozotocin-treated rats.",
 "subject": "dapagliflozin", "predicate": "decreases", "object": "fasting glucose",
 "polarity": "positive", "conditions": ["streptozotocin-treated rats", "twelve weeks"],
 "confidence": "high", "type": "direct",
 "evidence": {"quote": "Dapagliflozin lowered fasting glucose in streptozotocin-treated rats.",
              "section": "Abstract", "page_or_line": "p.1 l.4"}}
```

Rules while drafting: split on `and` / `but` / `whereas` when each side has its own relation and number; carry every qualifier (`in vitro`, `tended to`, `not significant`, dose, time, species) into `text` **and** `conditions[]`; copy the quote from the source, do not retype it; mark interpretations `"type": "inferred"` and put the reasoning in `inference_note`. Write the file after each section.

**Step 4 — Validate (≈1 request).**

```
python3 /skills/weekly-skill/scripts/nanopub_build.py --input /app/work/assertions.json \
        --source /app/work/paper.txt --validate --json-out /app/work/validate.json
```

Exit 0 means it ran; `summary.critical_count` is what matters. Critical flags: `compound_assertion`, `missing_condition`, `evidence_quote_absent`, `evidence_too_long`, `analysis_without_inference_flag`, `duplicate_assertion`, `missing_provenance`, `provenance_incomplete`, `missing_evidence`, `missing_spo`, `duplicate_id`, `empty_assertion_set`. Warnings (`evidence_normalised`, `near_duplicate_assertion`, `invalid_polarity`) cost one repair each.

**Step 5 — Repair only the flagged assertions (≈1–3 requests).** Split compound ones into two; shorten over-long quotes to the sentence that carries the claim; replace an absent quote with the real span; move the dropped qualifier back into `text` and `conditions[]`; re-type an interpretation as `inferred`; add the missing section / page_or_line; fill the missing source metadata. Never "fix" a flag by editing the quote to match your claim or by deleting the qualifier.

**Step 6 — Deduplicate, then check coverage (≈1–2 requests).**

```
python3 /skills/weekly-skill/scripts/nanopub_build.py --input /app/work/assertions.json \
        --source /app/work/paper.txt --dedupe --stats --json-out /app/work/coverage.json
```

Merge every pair at Jaccard > 0.85 into the clearer assertion — padding the count is a scored failure, not a shortcut. Then read `stats`: if the paper's Conclusion or Discussion section has no assertions (`sections_covered`), or `inferred_pct` is 0 while the paper argues a mechanism, go back to step 3 for that section only. Re-validate after every merge.

**Step 7 — Export, then assemble `result.json` (≈2 requests).**

```
python3 /skills/weekly-skill/scripts/nanopub_build.py --input /app/work/assertions.json \
        --source /app/work/paper.txt --validate --trig /app/output/nanopubs.trig \
        --json-out /app/work/export.json
```

`/app/output/result.json` must contain **every** field named by `output_contract`, plus:

- `case_id` — verbatim from `case.json`;
- `status` — `success` / `partial` / `unable` (never `success` over an unvalidated or cut-short set);
- `assertions[]` — the domain record, exactly the objects in `assertions.json`;
- `nanopublications` — `{count, trig_path, graphs_per_nanopub: ["head","assertion","provenance","publication_info"], balanced}`;
- `stats` — the `--stats` block (per confidence, per type, per section, condition coverage);
- `uncertainty[]` — quotes you could not verify, sections with no extractable claim, metadata the paper does not report;
- `evidence[]` — `{assertion_id, section, page_or_line, quote}` per assertion;
- `source` — title/authors/year/doi/version/uri as used in the provenance graph;
- `check` — `{critical_count, critical_flags, assertions}` from the final validate run; `change_record[]` — merges, splits and re-quotes with reasons;
- `needs_author_confirmation[]` — claims whose polarity or scope the source leaves ambiguous.

**Step 8 — Gate (≈1 request, always last).**

```
python3 /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json \
        --result /app/output/result.json
```

It must print `CONTRACT OK`. On `CONTRACT FAILED`, fix the named fields — never reword the message into prose.

## 5. Hard rules

1. **One claim per assertion.** Two relations, two numbers with different directions, or two subjects joined by a conjunction = two assertions. `--validate` enforces this; do not argue with it.
2. **Evidence is minimal and verbatim.** A quote is a substring of the source (whitespace-normalised), ≤ 400 chars, the smallest span that still proves the claim. Never a paragraph, never a paraphrase, never two distant spans glued together.
3. **Every qualifier survives.** `may`, `tended to`, `not significant`, `in vitro`, dose, species, time, tissue, cohort: if the evidence says it, `text` or `conditions[]` says it.
4. **`direct` means the source states it.** Any inference, mechanism, generalisation or synthesis is `"type": "inferred"` with `inference_note` naming what it was inferred from.
5. **Provenance is complete and real.** Title, authors, year, section and page_or_line for each assertion; DOI when the paper has one. Never invent a DOI, an author or a page.
6. **Polarity is a claim, not decoration.** `negative` only when the source reports absence/no effect; `uncertain` when the source hedges.
7. **Confidence is evidence-based**: `high` = direct measurement with the statistic reported; `medium` = direct but single condition or small n; `low` = inferred or qualified.
8. **No duplicate padding** and no assertions about content the paper does not contain — an empty set with honest `uncertainty` beats invented claims.

## 6. Output contract for the file layout

```
/app/output/result.json       # contract fields + extras above (mandatory)
/app/output/assertions.json   # the validated assertion set
/app/output/nanopubs.trig     # TriG, 4 named graphs per nanopublication
/app/output/export.json       # JSON-LD-style export (guaranteed parseable fallback)
```

`case.json` outranks this list. `nanopub_build.py` exits 0 (ran), 1 (critical violations with `--fail-on-critical`), 2 (unreadable input / usage).

## 7. Failure handling

| Situation | Action |
|---|---|
| `case.json` missing / unparsable | produce the assertion set, `status="partial"`, list the path in `uncertainty`, still write `result.json` |
| PDF without a text layer | probe `pdftotext`; if empty, `status="unable"`, report the pages, never invent quotes |
| Two-column text out of order | quote only spans you can read in order; if a sentence interleaves, note it in `uncertainty` |
| A conclusion spans a figure or table | assert only what the caption/text states; put "value only in Fig. 3" in `uncertainty` |
| Quote cannot be found in the text layer | do not reword the claim to match a guess; drop the assertion and record why |
| Two assertions overlap | merge at Jaccard > 0.85, keep the one with the tighter evidence |
| Paper longer than the budget | cover Abstract + Results + Conclusion first, write the file, extend if budget allows, leave the rest in `uncertainty` |
| Non-English paper | keep `text` and `quote` in the source language (or translate `text` and keep the quote verbatim); never translate inside `quote` |
| TriG must be parsed downstream | ship `export.json` as well — it is the guaranteed-parseable fallback |

## 8. Files in this skill

- `SKILL.md` — this file.
- `scripts/nanopub_build.py` — assertion validation (compound, condition, evidence, inference, duplicate, provenance), deterministic TriG + JSON export, dedupe, stats, `--self-test`.
- `scripts/verify_contract.py` — contract gate for `result.json` (verbatim copy of the shared spec file; do not edit).
- `references/nanopub_schema.md` — field dictionary, flag → repair table, TriG shape, id scheme.
- `examples/minimal_example.md` — synthetic assertion set → commands → output shape.
- `README.md` — usage, dependencies, scope, limits, maintenance.

Both scripts are Python 3.8+ standard library only — no rdflib, no pip, no network.
