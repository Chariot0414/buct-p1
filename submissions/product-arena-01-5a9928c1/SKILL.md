---
name: sci-translation-term-lock
description: Paragraph-aligned scientific literature translation (ZH↔EN) that locks one rendering per term, keeps paragraph/sentence ids (P03-S2) on both sides, and mechanically audits coverage and protected elements (numbers, units, negation, hedges, citation markers, figure/table pointers, inline math). Invoke when a case asks to translate a paper, abstract, methods section, figure caption or excerpt; to produce a bilingual 双语对照/中英对照/对照表; to build or enforce a 术语表/术语一致性; to do 逐段翻译/长文分段翻译/分段续译; or to verify an existing translation (译文核验/漏译/术语不统一/数字丢失). Do NOT invoke for summarising, single-language polishing, OCR-only extraction, or answering questions about a paper, and never use it to invent a rendering the source does not support.
---

# Scientific translation with a locked term table and a coverage gate

## 1. What this skill changes about the job

A bare agent translating a paper produces fluent text that fails in two invisible ways:
**term drift** (one term, three renderings — abstract 细胞凋亡, body 凋亡, caption
程序性死亡; or "apoptosis" → 凋亡 in §2 and 细胞凋亡 in §4) and **silent loss**
(`12.5 mg/mL` loses `mg/mL`, `does not inhibit` becomes `inhibits`, `may` becomes 证明,
`[12]` disappears, `图 2a` becomes `图 2`, `$p<0.05$` becomes `p<0.05`, one of five
paragraphs is never translated).

Both are chunking artefacts: each chunk is translated in isolation, so nothing in the
context can contradict it. Four constraints close that hole, and a script enforces them:

1. the term table is **built and frozen before** any sentence is translated and
   re-attached to every chunk — not written in the prompt once and forgotten;
2. every source paragraph/sentence owns a stable id (`P03-S2`) that **must also appear in
   the target**, so alignment is a file, not a memory;
3. the target is split into the same ids, paired against the source, and audited per
   unit: `--align` proves nothing was dropped, `--check` proves nothing was silently
   changed;
4. only flagged units are repaired and passing units stay byte-identical, so a second
   pass cannot start a fresh drift.

`scripts/term_bilingual.py` never translates and never proposes a rendering. The model
translates; the script decides whether the translation is still the paper's.

## 2. When to invoke / when not to

Invoke when the case contains any of: 文献翻译 / 翻译 / 译文 / 双语对照 / 中英对照 /
对照表 / 术语表 / 术语一致性 / 分段翻译 / 长文翻译 / 逐段翻译 / 摘要翻译 / 图表题注翻译 /
文献阅读 / 精读 / translate this paper / bilingual translation / term consistency /
glossary / segment-by-segment translation / verify a translation — over a supplied paper,
abstract, caption set, methods section, excerpt, or an existing translation to be verified.

Do **not** invoke for: summarising, polishing text that stays in one language, data
extraction or OCR only, or answering content questions. If a case asks for translation
*and* another deliverable, translate only the requested range and say so in `status_note`.

## 3. Inputs at run time

| Item | Where | Notes |
|---|---|---|
| Case contract | `/input/case.json` | `case_id` + `output_contract`; **read it before translating** — field names differ per case |
| Task statement | `/input/task.md` | direction, audience, sections, caption/table requirements, requested extras |
| Paper / material | wherever the case says; look under `/input/` | PDF, LaTeX, Markdown, DOCX or plain text; a PDF arrives without an answer layer |
| Supplied glossary | optional | if present it outranks anything you infer |
| Working dir | `/app/work` | `plan.md`, `terms.json`, `source.units.md`, `target.partNN.md`, reports |
| Deliverables | `/app/output/` | `result.json` mandatory; the bilingual text may sit beside it |

If `case.json` is absent, do the translation anyway, set `status="partial"` and name the
missing path in `uncertainty` — never invent a contract.

## 4. Procedure

Budget for the whole case: **64 model requests, 900 s wall clock, 16384 tokens per
response including reasoning**. Anything kept only in your head is lost when the budget
stops, so **save honest partial deliverables early** and improve incrementally. The skill
lives at `/skills/weekly-skill`; every command below runs as
`python3 /skills/weekly-skill/scripts/<name>.py`.

**Step 1 — Read the contract (≈1 request).**
`verify_contract.py --case /input/case.json --scaffold /app/work/result.skeleton.json`
gives the exact field names the grader reads; copy them into `plan.md`. Do not assume they
are `translation` / `pairs`.

**Step 2 — Fix direction, audience, scope (≈1 request).** Record in `plan.md`: language
direction (zh→en / en→zh), audience (specialist vs general), register (journal / thesis /
report), and the **exact scope** — sections, whether figure captions, table headers and
footnotes are included, and whether the deliverable is full text, an excerpt or a paragraph
range. Wrong scope is unrecoverable; wrong wording is not.

**Step 3 — Build and freeze the term table BEFORE translating (≈2 requests).**
`term_bilingual.py --source /app/work/source.md --extract --json-out
/app/work/terms.candidates.json` proposes candidates (repeated Latin phrases, `full form
(ABBR)` definitions, capitalised nouns, zh terms beside them, repeated zh n-grams). Keep
only terms the **material itself pins down** — its own definition, a supplied glossary, a
rendering the source repeats — and write `/app/work/terms.json`:
`[{"source":"细胞凋亡","target":"apoptosis","variants":[],"rejected":["programmed cell
death"],"status":"locked"}]`. One rendering per term; no invented renderings; a term you
cannot pin down gets `"target": null, "status": "needs_author_confirmation"` and is never
decided silently later; prefer the longest form of a term. Freeze it with `--terms
/app/work/terms.json --glossary-out /app/work/glossary.json`; that file is re-attached to
`result.json` as `term_table`.

**Step 4 — Assign ids once (≈1 request).** Split the source into numbered units and never
renumber: headings, table rows and display formulas are single units; a paragraph is one or
more sentences. `term_bilingual.py --source /app/work/source.md --align` prints the unit
list (against itself while the target is still empty). Write `/app/work/source.units.md`
with the id in front of every source sentence — the work order for every chunk.

**Step 5 — Translate in budget-sized chunks (≈30–40 requests).** One chunk = one section
or 3–6 paragraphs, sized to fit one response: roughly 600–900 zh characters or 400–700 en
words of source, never more than ~1200 characters. Carry exactly three things:
1. the **locked glossary** — all of it, or the subset used in this chunk, copied from
   `glossary.json` rather than paraphrased;
2. the **last sentence of the previous paragraph** as context only — for cohesion, never
   to re-translate it;
3. the **paragraph ids** to emit.

Emit one line per source sentence, id first: `P03-S2 | 凋亡指数由 3.1% 升至 18.7%（$p<0.05$）。 | the apoptotic index rose from 3.1% to 18.7% ($p<0.05$).`
Write each chunk to `/app/work/target.partNN.md` **immediately**. One target sentence per
source sentence: no merging, splitting or reordering — the ids are the coverage contract.
Never re-translate a unit that already passed the audit (id stability); passing units stay
byte-identical.

**Step 6 — Prove coverage (≈1 request).**
`term_bilingual.py --source /app/work/source.md --target /app/work/target.md --align
--json-out /app/work/align.json --md-out /app/work/align.md`.
`missing_translation` must be empty and every `extra_target` explained (a duplicated
paragraph is a defect; a translator's note in `[...]` is not). Repair by translating the
missing ids or re-cutting the boundary, never by deleting rows.

**Step 7 — Audit, then repair only what is flagged (≈2–4 requests).** Add `--terms
/app/work/terms.json --check --json-out /app/work/check.json --md-out /app/work/check.md`;
add `--fail-on-critical` when you want exit 1 as a hard gate. Read
`summary.critical_count` and `flags_by_kind`. For each critical hit either fix the flagged
unit (restore the number/unit/negation/hedge/citation/pointer/math, or replace a drifted
rendering with the locked one) or, when the fix needs a scientific decision, record it in
`needs_author_confirmation` with the source quote and the reason. Re-run until
`critical_count` is 0 or every remaining hit is explained. Do not rewrite units the audit
did not flag; keep `check.json` as evidence.

**Step 8 — Assemble `result.json` (≈1–2 requests).** Include **every** field named by
`output_contract`, plus: `case_id` (verbatim); `status` (`success`/`partial`/`unable`);
`pairs` (or the contract's name for it) as `[{"id":"P03-S2","source":"…","target":"…"}]`
for every translated unit with source-identical ids; `term_table` from `--glossary-out`
including entries with `"target": null`; `uncertainty`; `needs_author_confirmation`
(source quote, unit id, decision needed); `evidence` (per judgement: `source_file`, unit
id, page/line if available, the audit flag that forced it); `audit` (the `align`/`check`
summaries copied from the reports, not retyped); `status_note` (coverage, what to review
first). Fields the contract does not name are additions, so prefix their keys with `_`
(e.g. `_audit`) if a strict gate would report them as extras.

If the budget runs out mid-document: set `status="partial"` **first**, translate nothing
further, and record in `uncertainty` the exact ids left untranslated (`P07-S1 … P09-S3`)
and the reason (`budget exhausted at request 58`). A partial with correct ids and a clean
audit outscores a complete-looking file that drifted.

**Step 9 — Gate the deliverable (≈1 request, always last).**
`verify_contract.py --case /input/case.json --result /app/output/result.json` must print
`CONTRACT OK`. On `CONTRACT FAILED`, fix the named fields — do not reword the message into
prose.

## 5. Hard rules (what the audit enforces)

1. **One rendering per term** everywhere — title, abstract, body, captions, table headers,
   conclusion. A second rendering is `term_inconsistent`, even if it is also correct.
2. **Never invent a term translation.** Not in the paper, not in the supplied glossary, not
   repeated in the source → `needs_author_confirmation` with `target: null`; keep the source
   form in the target and list it. A plausible rendering the material does not support is a
   fabrication.
3. **Numbers and units are read-only**: `12.5 mg/mL`, `pH 7.4`, `n = 24`, `3.1%`, `500 K`
   keep their value; SI symbols stay (`mg/mL`), word units may be translated (`3 h` →
   `3 小时`). Never turn a number into a quantifier ("several", "大部分").
4. **No negation flip, no hedge drift**: `does not inhibit` ≠ `inhibits`; may / might /
   suggest / possible and 可能 / 约 / 多数 / 提示 keep their strength; 显著 / 证明 /
   demonstrate / confirm may not appear where the source made no such claim.
5. **Citation markers keep position and content**: `[12]`, `(Smith et al., 2020)`,
   `\cite{key}` stay on the claim they support. Never add or drop one.
6. **Figure/table/equation pointers keep their number**: `图 2a` = `Fig. 2a`, `式(5)` =
   `Eq. (5)`, `表 1` = `Table 1`. Captions and table headers are in scope.
7. **Inline math and LaTeX commands are byte-identical**: `$p<0.05$`, `$k_{cat}/K_M$`,
   `\alpha`, `\cite{...}` — no reformatting, no added spaces inside `$...$`.
8. **Ids appear in the target**, one target sentence per source sentence, same order: no
   merging, splitting, reordering or renumbering.
9. **No re-translation of units that already pass** (id stability), no new content, no
   dropped captions, footnotes or references.
10. **Language and scope match the task**: never answer a zh→en request in Chinese, never
    silently translate only half of the requested range.

## 6. Output contract

```
/app/output/result.json          # mandatory: every output_contract field + the extras above
/app/output/bilingual.md         # the id | source | target table actually delivered
/app/output/glossary.json        # the frozen term table (--glossary-out)
/app/output/audit_check.json     # --check report, kept as evidence
/app/output/audit_align.json     # --align report, kept as evidence
```
`case.json` outranks this list: satisfy its field names and keep the extras as additions.
Every `pairs` entry must be traceable to a source unit id.

## 7. Failure handling

| Situation | Action |
|---|---|
| `case.json` missing / unparsable | translate, `status="partial"`, name the path in `uncertainty`, still write `result.json` |
| PDF has no text layer / scan only | probe `pdftotext`, `pdftoppm`/`tesseract` with `shutil.which`; say so per page if OCR is used, mark low-confidence regions, never guess missing text |
| Formula/table region is an image | keep the unit with a placeholder (`P05-S1 [formula image, not translated]`) and list it in `uncertainty` |
| Mixed or broken encoding | the script falls back UTF-8 → GB18030; translate the readable span, mark the rest `unreadable` |
| Material contradicts itself (two glossaries) | follow the supplied glossary, log the conflict in `needs_author_confirmation` |
| A term cannot be pinned down | `target: null` + `needs_author_confirmation`; keep the source term in the target |
| `--align` reports `missing_translation` | translate those ids; if a unit is untranslatable (image/blank), say so, do not drop it silently |
| `--check` critical needing a scientific decision | keep the source wording, log unit + flag + reason in `needs_author_confirmation` |
| Tool absent in the container | the scripts are stdlib-only and need no install; if `python3` is missing use `python`, and record it |
| Budget nearly exhausted | `status="partial"` at once, deliver finished ids, name untouched ones in `uncertainty`, still run step 9 |
| Ambiguous instruction (sections, language) | do the smallest defensible range, state the interpretation in `status_note` and `uncertainty` |

## 8. Files in this skill

- `SKILL.md` — this file.
- `scripts/term_bilingual.py` — `--extract` (candidate terms, never translations),
  `--align` (unit ids + `missing_translation`/`extra_target`), `--check` (term lock,
  numbers/units, negation, hedges, citations, pointers, math, per unit with evidence),
  `--glossary-out` (frozen table); `--self-test` runs 13 fixtures.
- `scripts/verify_contract.py` — contract gate for `result.json` (`--scaffold`,
  `--self-test`); copied verbatim from the shared harness, do not edit.
- `references/translation_rules.md` — the preserve/repair checklist with zh↔en examples.
- `examples/minimal_example.md` — one synthetic snippet → commands → output shape.
  Illustrative only, not an evaluation case or a prepared answer.
- `README.md` — install-free usage, scope, limits, maintenance of the table and lexicons.

Both scripts are Python 3.8+ standard library only — no pip, no network — so they run
unchanged inside the evaluation container.
