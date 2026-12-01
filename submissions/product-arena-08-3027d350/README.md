# pdf-layout-evidence-reader — README

## What this is

A Harbour Agent Skill for "文献文档解析 / PDF document parsing": research PDF → page/block-anchored
lines in reading order, and answers that can only quote extracted text, with page anchors.

## Architecture (file → role)

| File | Role |
|---|---|
| `SKILL.md` | the procedure: contract → extract → answer with evidence → mark unreadable → assemble `result.json` → gate |
| `scripts/pdf_layout.py` | the domain tool (pipeline below); `--self-test` builds synthetic PDFs in a temp dir and asserts 23 behaviours |
| `scripts/verify_contract.py` | deterministic `result.json` gate; copied verbatim from the shared spec, never edited |
| `references/layout_checklist.md` | per-page / per-item verification checklist and known failure modes |
| `examples/minimal_example.md` | synthetic PDF → commands → output shape |

`pdf_layout.py`, in pipeline order: object tokenizer and `N M obj` scan (no xref needed, so a damaged
xref still parses) plus `/Type /ObjStm` expansion; page tree walk with inherited `/Resources` and
`/MediaBox`; FlateDecode (`zlib.decompress`, with fallbacks), ASCIIHex, ASCII85; `Tj`/`TJ`/`'`/`"`
with text/graphics matrices, `cm/q/Q`, `/Fm` form XObjects; `/ToUnicode` bfchar/bfrange for 1- and
2-byte codes (unmapped → U+FFFD, counted); spans → y rows → x segments → lines; vertical-whitespace
gutter search for 1–3 column order (head → left → right → tail); repeated top/bottom text and lone
page numbers stripped into `pages[].dropped`; 3+ short-cell runs emitted as unverified table rows;
cross-column / cross-page / hyphenation continuation candidates; accelerator probing.

## Dependencies

None required — Python 3.8+ standard library only (`zlib` is the only non-trivial one). Probed, never
required: `pdftotext`, `pdftoppm`, `mutool`, `tesseract` (binaries) and `pypdf`, `pdfminer`, `fitz`
(imports). When present they give a per-page character cross-check (`pages[].accelerator_chars`) and
fill a page the built-in parser reads as no-text; coordinates, column order and anchors always come
from the built-in engine.

## How to run

```bash
python3 scripts/pdf_layout.py --input-dir /input --json-out /app/work/layout.json
python3 scripts/pdf_layout.py --pdf paper.pdf --text-out /app/work/paper.txt
python3 scripts/pdf_layout.py --pdf paper.pdf --pages 1-8 --reading-order two-column
python3 scripts/pdf_layout.py --pdf paper.pdf --fail-on-unreadable   # exit 1 on a scan
python3 scripts/pdf_layout.py --check-evidence result.json --layout layout.json  # quotes must exist
python3 scripts/verify_contract.py --case /input/case.json --result /app/output/result.json
```

`--json-out` writes the report and stdout carries a one-line summary; without it the full JSON goes to
stdout. Exit codes: `0` ok, `1` with `--fail-on-unreadable` (or a contract violation), `2` usage error.

## Self-tests

```bash
python -B scripts/pdf_layout.py --self-test      # 23 fixtures, offline, temp files only
python -B scripts/verify_contract.py --self-test # 5 fixture results + 2 shape probes
```

Both exit 0. Fixtures include the anti-false-positive cases (single-column page not called two-column;
one-off top line not stripped; numeric table cell not dropped as a page number; numbered prose not a
heading) and the must-flag cases (no text operators → `text_layer_absent`; non-PDF → `unable`; a
fabricated quote → `EVIDENCE FAILED`).

## Scope and limits (deliberate)

- No OCR: a page without a text layer is reported, not recognised. No glyph recovery beyond
  `/ToUnicode` and cp1252; unusual `/Differences` encodings appear as U+FFFD and are counted.
- No vector/line table structure: tables are runs of 3+ x-separated short cells; merged cells,
  multi-row headers and cross-page tables are not reconstructed, and every table is `verified: false`.
- Column order covers 1–3 columns; rotated text is measured, not re-oriented; it answers no questions.

## Maintenance

- Thresholds each live in one place: `_split_group` (`2.4 × font size` cell gap), `_find_gutter`
  (`0.25–0.80 × page width`, ≤20% coverage), `_cluster_lines` (`median segment ≤ 18 chars` = table
  cell), `_strip_running` (`0.88 / 0.12` bands, ≥50% of pages). Tune there, rerun `--self-test`.
- To add an accelerator, write `_acc_<name>` returning `{page: text}` and append it to the tuple in
  `accelerator_text`, wrapped in `try/except`. To teach a heading style, extend `_HEAD_NUM` /
  `_HEAD_WORD`; headings stay `heading_candidate`, never asserted.

## Licence

MIT. Original standard-library-only code; no case data or prepared answer is bundled.
