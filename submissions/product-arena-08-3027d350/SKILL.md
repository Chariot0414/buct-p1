---
name: pdf-layout-evidence-reader
description: Layout-aware reading of a scientific PDF (single, two- or multi-column) that returns page/block-anchored text with column reading order, running-header removal, table candidates and honest no-text-layer flags, then answers the case's questions with per-item evidence {page, block, quote}. Use when a case supplies a PDF and asks to 阅读/解析/提取/翻译/问答/核验 a paper — 文献解析, 文献文档解析, PDF 解析, 全文提取, 多栏/双栏阅读顺序, 章节层级, 表格解析, 公式与特殊字符, 参考文献, 页码定位, 给出依据, "extract the text", "parse this paper", "reading order", "two-column", "page anchors", "table extraction", "answer with evidence". Do NOT use for creating or editing PDFs/Office files, for translating an already-extracted text file, for OCR of a standalone image, or when the supplied material cannot answer the question.
---

# Reading a paper so every sentence can be traced back

## 1. What this skill changes about the job

The whiteboard failure is not "cannot read PDF". It is that a bare agent runs one text dump and then
answers from prose it cannot locate: a two-column page arrives interleaved so a sentence that never
existed gets quoted; the dump has no page or block, so page numbers are guessed from the printed
folio; headers sit inside the body; and a scanned page returns `""`, which the model reads as
"empty" and then skips a section or invents it.

This skill replaces that with three mechanical steps: resolve the contract first, extract **page by
page with anchors** using `scripts/pdf_layout.py` (it parses the PDF container itself), and answer
only with quotes that exist in the extracted `lines[].text`. Unreadable regions are reported, never
filled: the model writes the answer, the script decides what text exists and where, the gate decides
whether the shape is right.

## 2. When to invoke / when not to

Invoke when the case has a PDF and asks for any of: 全文提取 / 文字提取 / 阅读顺序 / 多栏双栏 /
章节结构 / 标题摘要 / 表格行列 / 公式与特殊符号 / 图表题注 / 参考文献 / 页码与区块定位 /
回答并给出依据 — or in English: extract text, parse a paper, fix reading order, get page anchors,
parse a table, answer from the document with evidence.

Do **not** invoke for: generating a PDF or Office file; translating an extracted text file; OCR of a
standalone image; rewriting a manuscript; or a question the material cannot answer — return
`status: "unable"` with the reason instead of guessing.

## 3. Inputs at run time

| Item | Where | What to do with it |
|---|---|---|
| Case contract | `/input/case.json` | `case_id` + `output_contract`; **read first**, field names differ per case |
| Task statement | `/input/task.md` | pages/sections, questions, answer language, evidence granularity |
| The PDF | `/input/**/*.pdf` (name not fixed), sometimes beside `task.md` | never assume a filename; glob with `--input-dir /input` |
| Work / output | `/app/work`, `/app/output` | work: `layout.json`, `paper.txt`, `evidence.md`; `result.json` is mandatory in output |

If `case.json` is missing or unparsable: read the PDF anyway, write `result.json` with
`status: "partial"`, list the missing path in `uncertainty`; never invent contract fields.

## 4. Procedure (in order; do not skip step 7)

Budget: **64 model requests, 900 s wall clock, 16384 tokens per response**. Save honest partial
deliverables early — after step 4 write what you have to `/app/output/result.json` with
`status: "partial"`, then improve it. Scripts live at `/skills/weekly-skill/scripts/` and run as
`python3 /skills/weekly-skill/scripts/<name>.py`.

**Step 1 — Contract before prose (≈1 request).**
```
python3 /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json \
        --scaffold /app/work/result.skeleton.json
```
Copy the field names into your plan — they are not always `answer` / `evidence`. Expect `case_id`,
`status`, `uncertainty`, `evidence`, and possibly `parsed_text`, `sections`, `tables`, `formulas`,
`references`, `needs_author_confirmation`.

**Step 2 — Locate the PDF by globbing and extract with anchors (≈1 request).**
```
python3 /skills/weekly-skill/scripts/pdf_layout.py --input-dir /input \
        --json-out /app/work/layout.json --text-out /app/work/paper.txt
```
Add `--reading-order two-column` when the case says the paper is two-column, and `--pages 1-8` for a
specified range. Read the one-line stderr summary plus `summary` and `uncertainty`. `--engine auto`
probes `pdftotext`/`pypdf`/`pdfminer`/`fitz`; when none is installed the built-in parser still works
— that is the documented degradation path, not a failure.

**Step 3 — Read the layout JSON, not the whole dump (≈1–2 requests).**
In order: `pages[].layout`, `pages[].text_layer_absent`,
`summary.pages_without_text_layer`, `summary.dropped_running_lines`, `pages[].tables` (+
`confidence`, `table_candidate`, `verified`), `continuations`, `lines[].order_uncertain`,
`summary.unmapped_glyphs`, `document.pages_in_tree`.

**Step 4 — Answer the case's questions with per-item evidence (≈3–8 requests).**
Work question by question, not page by page. For each item — title/authors, abstract, section
hierarchy, a table's rows, a formula number, a figure caption, a reference — produce
`{"page": <PDF page>, "block": <lines[].block_index>, "quote": "<verbatim substring>"}`. The quote is
copied from `lines[].text` (or `tables[].rows[*][*]`), never paraphrased. `page` is the PDF page tree
index (`pages[].page`), **not** the printed folio the header strip removed. Chunk long papers with
`--pages` so no response overflows 16384 tokens.

**Step 5 — Mark what cannot be read (≈1 request).**
Every `text_layer_absent` page, every `order_uncertain` line, every `table_candidate: true` table
and every U+FFFD glyph goes into `uncertainty` with what a human should check. Never write a
sentence for a page that produced no text — the honest line is "page N has no text layer (scan), not
reported".

**Step 6 — Assemble `/app/output/result.json` (≈1–2 requests).**
Carry **every** `output_contract` field from `case.json` under the exact name used there, plus
`case_id` copied verbatim, plus the extras in section 6. Extracted text comes from `paper.txt` /
`lines[].text` unchanged; sections and tables come from the `role: "heading_candidate"` and
`pages[].tables` blocks with their page anchors. Anything inferred goes in `uncertainty`, not into
the text.

**Step 7 — Gate the deliverable (≈1–2 requests, always last).**
First prove the quotes are real (exit 1 on any quote that is not in the layout):
```
python3 /skills/weekly-skill/scripts/pdf_layout.py --check-evidence /app/output/result.json \
        --layout /app/work/layout.json
```
Then the contract gate:
```
python3 /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json \
        --result /app/output/result.json
```
It must print `EVIDENCE OK` and `CONTRACT OK`. On a failure, fix exactly what is named; do not
reword it into prose.

**Step 8 — Repair only what was flagged (≈0–2 requests).**
Rerun `pdf_layout.py` with the flag the finding implies (`--reading-order`, `--pages`,
`--engine builtin`). If a finding cannot be fixed without guessing, put it in `uncertainty` and lower
`status` to `partial`.

## 5. Hard rules (what is graded)

1. **No invented text.** A page with no text layer is absent from the answer; never rebuild it from
   the caption, the abstract, or a guess.
2. **Every quote exists.** A `quote` must be a verbatim substring of some `lines[].text`. No line, no
   claim.
3. **Page numbers are the PDF page indices** from `pages[].page`; the printed folio may differ and
   was stripped into `pages[].dropped`.
4. **Do not stitch across a gutter or page break on your own.** Use `continuations`; if you join a
   `cross_column` / `cross_page` / `hyphenation_split` pair, say so in the evidence note.
5. **Columns are read left first, then right**, exactly as `pdf_layout.py` ordered them — do not
   re-interleave because it "reads better".
6. **Tables are unverified machine candidates** (`verified: false`). Reproduce `rows` as found, keep
   `confidence`, never invent a cell or a merged span; a `table_candidate: true` table must be
   flagged in `uncertainty`.
7. **Formulas and special characters are copied, not normalised.** No LaTeX conversion, no "fixed"
   subscript; a missing formula number stays missing.
8. **Headers/footers stay removed but remain evidence** — cite `pages[].dropped` for page-number and
   journal-metadata questions.
9. **No silent success.** `success` only when every processed page has a text layer and nothing
   blocking is in `uncertainty`; otherwise `partial`, or `unable` when nothing is extractable.
   Scans, encrypted PDFs and unmapped glyphs are never `success`.
10. **Keep the artifacts** (`layout.json`, `paper.txt`, `evidence.md`) so a reviewer can re-run the gate.

## 6. Output contract of the deliverable

`/app/output/result.json` — the `case.json` contract fields (exact names and types), plus:

| Field | Requirement |
|---|---|
| `case_id` | verbatim from `case.json`; the gate fails on a mismatch |
| `status` | `success` / `partial` / `unable`, per rule 9 |
| `uncertainty` | list of strings: unreadable pages, low-confidence tables, order-uncertain lines, unmapped glyphs, fields you could not fill; never leave it `[]` — the gate reads an empty list as missing, so write one explicit line |
| `evidence` | list of `{page, block, quote, source}`; `quote` verbatim from `lines[].text` |
| `needs_author_confirmation` | items only the author/source can settle (illegible formula, ambiguous section boundary) |
| `change_record` | commands run, page ranges, repairs applied, and why; `layout_audit` copies `layout.json`'s `pages`/`tables`/`continuations` |

Extra artifacts: `/app/work/layout.json` (machine audit), `paper.txt` (reading-order text),
`evidence.md` (quote table). If the contract names a text field, fill it from `paper.txt`.

## 7. Failure handling

| Situation | Action |
|---|---|
| `case.json` absent / unparsable | read the PDF anyway; `status: "partial"`; name the missing path in `uncertainty` |
| No PDF under `/input` | `status: "unable"`; `uncertainty` names the searched dirs; do not answer from the task text |
| Scanned page (`text_layer_absent`) | report it unreadable; never OCR by guessing; `status: "partial"`; a missing `tesseract` only matters here |
| Encrypted PDF | `input.encrypted: true`; if no text, `status: "unable"` with that reason |
| Contradictory material (caption vs table) | report both with anchors under `needs_author_confirmation` |
| Budget nearly exhausted | stop analysing; write `result.json` with what is verified, `status: "partial"`, untouched pages in `uncertainty` |
| `CONTRACT FAILED` | fix the named fields, rerun the gate, do not paraphrase the failure |

## 8. Files in this skill

- `SKILL.md` — this file; `README.md` — architecture, dependencies, limits, maintenance.
- `scripts/pdf_layout.py` — the domain tool: object scan, FlateDecode, page tree, text operators,
  form XObjects, ToUnicode CMaps, 1/2/3-column order, header/footer removal, table and continuation
  candidates, accelerator probing, `--check-evidence` quote audit; 23 offline `--self-test` fixtures.
- `scripts/verify_contract.py` — contract gate (`--scaffold`, `--result`, `--self-test`), copied
  unchanged from the shared spec; standard library only.
- `references/layout_checklist.md` — per-page/per-item verification checklist and failure modes;
  `examples/minimal_example.md` — one synthetic PDF, the commands, the output shape (illustrative).

Both scripts are Python 3.8+ standard library only: no pip, no network, unchanged in the container.
