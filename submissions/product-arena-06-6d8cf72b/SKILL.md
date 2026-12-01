---
name: structure-anchored-reading-notes
description: Turn one real paper into structure-aligned, field-complete, anchor-verified reading notes (paper card + per-section notes + reusable Markdown). Use when a task asks for 文献总结 / 结构化笔记 / 论文卡片 / 章节摘要 / 阅读笔记 / 知识点提取 / 证据回链 / "read this paper and give me notes", or asks which sections a paper has, what its data/methods/conditions/limitations were, or where in the source a claim comes from. Do NOT use for cross-paper literature reviews, translation, polishing existing prose, or a single factual question that one quote can answer.
---

# Structure-anchored reading notes

## 1. What this skill changes about the job

A bare model asked for "structured notes" pours the paper into a generic Background/Methods/Results template even when the paper's own skeleton differs, keeps the claim but drops the conditions that made it true (species, n, dose, assay, cohort), and cites "the Methods section" instead of a span anyone can check. This skill replaces that with a mechanical loop:

1. detect the paper's own structure (`--outline`) and accept its `sec-NNN` ids as the only legal anchors — never a heading you invented;
2. fill a fixed seven-field paper card plus per-section notes, every entry carrying `anchor {section_id, quote}` with a verbatim quote ≥ 40 chars;
3. let `--check` list the sections you skipped, the quotes absent from the source, the numbers the source never reports, the anchors too coarse to locate anything;
4. repair only what it flagged, then render one reusable Markdown note.

You write the sentences. `scripts/note_builder.py` decides whether each sentence can be traced back. Neither step is optional.

## 2. When to invoke / when not to

Invoke when the case contains any of: 文献总结 / 结构化笔记 / 阅读笔记 / 论文卡片 / 章节摘要 / 知识点提取 / 证据回链 / 精读 / "summarise this paper into notes" / "paper card" / "section-by-section summary" / "which sections does this paper have" / "where does this claim come from" — with a paper (PDF, text, markdown) attached or named in `/input/`.

Do **not** invoke for a cross-paper review, translation, polishing, or a single factual question. If the case wants notes **and** another deliverable, do the notes here and say in `status_note` which procedure produced which part.

## 3. Inputs at run time

| Item | Where | Notes |
|---|---|---|
| Case contract | `/input/case.json` | `case_id` + `output_contract`; **read it first**, field names vary per case |
| Task statement | `/input/task.md` | what the notes must contain, audience, language, extra fields |
| Paper / materials | under `/input/` | glob it (`*.pdf`, `*.txt`, `*.md`); the paper is the only source of truth |
| Working dir | `/app/work` | extracted text, outline, notes JSON, check report |
| Deliverables | `/app/output/` | `result.json` mandatory; note `.md` and card `.json` beside it |

Budget: **64 model requests, 900 s wall clock, 16384 tokens per response**. **Save an honest partial deliverable early** — a card with three real sections beats a perfect plan that never lands. If `case.json` is absent, do the work and record `status="partial"` with the missing path in `uncertainty`; never invent a contract.

## 4. Procedure (in order; step 6 is not optional)

**Step 1 — Read the contract (≈1 request).** `python3 /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --scaffold /app/work/result.skeleton.json` lists the exact fields the grader reads. Copy them into `/app/work/plan.md`.

**Step 2 — Get text, then the paper's own skeleton (≈2 requests).** Probe `shutil.which` for `pdftotext` / `pdftoppm`; if absent use the text layer the case supplies, and if there is no text layer say so (`unable`). `--source` accepts a text file, a materials directory, or a JSON file whose longest string field is the paper text. Then:

```
python3 /skills/weekly-skill/scripts/note_builder.py --source /app/work/paper.txt \
        --outline --json-out /app/work/outline.json
```

Read the printed tree: `sec-NNN` ids, line+char spans, `section_kind` guesses, `structure_inferred`. **Rewrite the plan around those ids.** If `structure_inferred` is true the document had no detectable headings: verify the cluster boundaries before anchoring to them.

**Step 3 — Build the card skeleton (≈1 request).**

```
python3 /skills/weekly-skill/scripts/note_builder.py --source /app/work/paper.txt \
        --cards --json-out /app/work/notes.json
```

It pre-points each card field at a plausible section. Replace every `TODO`.

**Step 4 — Fill the card and the section notes (≈4–10 requests, budget-aware).** One section at a time, in paper order, in the paper's vocabulary:

- `research_question`, `data`, `methods`, `conditions` — one entry each;
- `key_findings[]` — one entry per separable finding;
- `limitations[]` — what the paper states, plus what its design makes unavoidable (mark the latter as inferred);
- `reported_numbers[]` — the numbers that carry the conclusions, copied exactly;
- `section_notes[]` — `{section_id, points:[{text, anchor}]}` for abstract, methods (incl. subsections), results, discussion, conclusion.

Every entry is `{"text": "...", "anchor": {"section_id": "sec-003", "quote": "..."}}`. The quote is a verbatim span ≥ 40 characters copied from the `--outline` line range: the smallest span that still supports the claim. Never paraphrase inside `quote`, never use the section heading as the quote. Write `notes.json` after each section so a budget stop still leaves a usable partial.

**Step 5 — Run the checker (≈1 request).**

```
python3 /skills/weekly-skill/scripts/note_builder.py --source /app/work/paper.txt \
        --notes /app/work/notes.json --check \
        --json-out /app/work/check.json --md-out /app/work/repair.md
```

Exit 0 means it ran; `summary.critical_count` is the number that matters. Critical: `anchor_unverified`, `anchor_missing`, `anchor_too_coarse`, `number_not_in_source`, `section_not_noted`, `unknown_section_id`, `card_field_missing`, `placeholder_left`, `notes_empty`. Warnings (`anchor_section_mismatch`, `anchor_normalised`, bare-integer numbers) are one repair each, not a rewrite.

**Step 6 — Repair only what was flagged (≈1–3 requests).** For each critical item, copy the real quote from the flagged line range, or drop the claim and record why. Never "fix" a flag by shortening a quote under 40 chars or by inventing a number that matches the note. Re-run step 5 until `critical_count` is 0, or every remaining hit is listed in `uncertainty` with its reason. Keep `check.json` — attach it as `evidence`.

**Step 7 — Render, then assemble `result.json` (≈2 requests).**

```
python3 /skills/weekly-skill/scripts/note_builder.py --source /app/work/paper.txt \
        --notes /app/work/notes.json --to-markdown --md-out /app/output/note.md \
        --json-out /app/work/check-final.json
```

`/app/output/result.json` must contain **every** field named by `output_contract`, plus:

- `case_id` — verbatim from `case.json`;
- `status` — `success` / `partial` / `unable` (never `success` over a guessed, truncated or unreadable paper);
- `uncertainty[]` — what the material could not settle (no text layer, figure-only results, inferred boundaries, conflicting sections);
- `evidence[]` — `{section_id, line_start, line_end, quote}` per key claim;
- `paper_card` — the seven fixed fields, same object as `notes.json`;
- `section_notes[]` — `{section_id, heading, kind, points[]}` in paper order;
- `note_markdown` — the rendered note, or its path `/app/output/note.md`;
- `check` — `{critical_count, critical_flags, anchors_verified, coverage}` from the final check; `change_record[]` — what you repaired and why;
- `needs_author_confirmation[]` — claims the source leaves open.

**Step 8 — Gate (≈1 request, always last).**

```
python3 /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json \
        --result /app/output/result.json
```

It must print `CONTRACT OK`. On `CONTRACT FAILED`, fix the named fields — never reword the message into prose.

## 5. Hard rules

1. **Anchors come from `--outline`.** Never write a `section_id` absent from `outline.json`, never invent a page number, never quote text you did not copy from the source file.
2. **Quotes are verbatim and minimal** — substring after whitespace normalisation, ≥ 40 chars, one supporting span (not the whole section, not the heading alone).
3. **The claim keeps its conditions.** If the source says "male C57BL/6J mice, n = 24, at 10 nM", the note carries strain, n and dose. A finding without its enabling conditions is a different, stronger claim.
4. **Numbers are copied, not computed.** No unit conversion, no re-rounding, no derived percentages unless the paper states them.
5. **Absence is reported, not filled.** Missing limitation, sample size or statistic → "not reported in the source" plus an `uncertainty` entry. Never use outside knowledge about the paper, its authors or its field.
6. **No sections invented, none silently dropped**; if a section is figure-only or unreadable, say so in `uncertainty`.
7. **Reference lists and acknowledgements are not note content.**
8. **Honest status**: `unable` with no readable text, `partial` when sections are missing, inferred or unreadable, `success` only when the card is complete, every anchor verifies and the required sections are covered.

## 6. Output contract for the file layout

```
/app/output/result.json      # contract fields + extras above (mandatory)
/app/output/note.md          # rendered note (from --to-markdown)
/app/output/paper_card.json  # the seven-field card
```

`case.json` outranks this list: satisfy it and keep these as additions. `note_builder.py` exits 0 (ran), 1 (critical violations with `--fail-on-critical`), 2 (unreadable input / usage).

## 7. Failure handling

| Situation | Action |
|---|---|
| `case.json` missing / unparsable | do the notes, `status="partial"`, list the path in `uncertainty`, still write `result.json` |
| PDF without a text layer | probe `pdftotext`; if empty, `status="unable"`, report which pages are image-only, never OCR-guess numbers |
| Two-column PDF read out of order | inspect `--outline` spans; if sentences interleave, re-read that span and note it in `uncertainty` |
| No headings at all | use inferred clustering, carry `structure_inferred: true` into the result, verify boundaries yourself |
| Paper too long for the budget | abstract + methods + results + conclusion first, write the file, then extend; rest goes to `uncertainty` |
| Notes and source disagree on a number | keep the source number, repair the note, log it in `change_record` |
| A flagged anchor cannot be fixed honestly | drop the claim, record `needs_author_confirmation`, do not fake a quote |
| Non-Chinese / non-English paper | keep quotes in the source language, note text in the task language, never translate inside `quote` |

## 8. Files in this skill

- `SKILL.md` — this file.
- `scripts/note_builder.py` — outline detection (markdown / numbered / named headings, multi-level tree, paragraph-clustering fallback), card skeleton, anchor / coverage / numeric verification, Markdown rendering, `--self-test`.
- `scripts/verify_contract.py` — contract gate for `result.json` (verbatim copy of the shared spec file; do not edit).
- `references/note_schema.md` — field dictionary, anchor rules, flag → repair.
- `examples/minimal_example.md` — synthetic input → commands → output shape.
- `README.md` — usage, dependencies, scope, limits, maintenance.

Both scripts are Python 3.8+ standard library only — no pip, no network.
