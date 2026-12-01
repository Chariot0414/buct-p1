# Layout checklist — what to verify before quoting a PDF page

This is the human/agent checklist that goes with `scripts/pdf_layout.py`. The
script greps the page; this list decides whether the result can be trusted.
Every check maps to a field in `layout.json`, so a failure is a field to read,
not a feeling.

## Per page

| Check | Where in `layout.json` | If it fails |
|---|---|---|
| Did the page have a text layer at all? | `pages[].text_layer_absent`, `summary.pages_without_text_layer` | report "page N unreadable (scan)" in `uncertainty`; never write text for it |
| Is the column order right? | `pages[].layout`, `pages[].reading_order_note` | rerun with `--reading-order single` / `two-column`; compare the first and last block of each column |
| Did headers/footers get removed? | `pages[].dropped`, `summary.dropped_running_lines` | if a body line was dropped, it will be listed; cite it back from `dropped` |
| Are there lines whose position is uncertain? | `lines[].order_uncertain` | keep the order, mark the block in evidence |
| Are there unmapped glyphs? | `pages[].unmapped_glyphs`, `summary.unmapped_glyphs` | do not "repair" a U+FFFD; quote around it or report the gap |
| Is the page number the PDF page or the printed folio? | `pages[].page` vs `dropped[].text` | always cite `pages[].page` |

## Column order

- Two columns: every left-column block index is lower than every right-column
  block index on that page. Spot-check by reading the last left line and the
  first right line — if the last left line ends mid-sentence and the first right
  line starts lowercase, the `cross_column` candidate should be in
  `continuations`.
- Three columns: `layout: "multi-column"`, `column` values `col1`/`col2`/`col3`,
  and `col1` blocks all before `col2` all before `col3`.
- A full-width title/abstract is `column: "full"` and comes first. A full-width
  caption below the column top is `order_uncertain: true` — do not trust its
  position in the sequence; locate it by bbox instead.
- A table row is three or more short cells on one y: they are `column: "table"`
  and appended after the columns on a two-column page, in row-major order. Use
  `pages[].tables`, not the line order, to rebuild rows.

## Tables

- `confidence: "high"` means ≥3 rows, equal cell counts, and ≥30% numeric cells.
  It still is not verified: `verified` is always `false`.
- `table_candidate: true` (low confidence) must appear in `uncertainty`.
- Check the caption line (`role` = heading/keyword or text starting `Table`/`表`)
  against the first row: if the caption promises 4 columns and the rows have 3,
  the extraction merged or lost a cell — report it, do not invent the missing
  one.
- Multi-row headers and merged cells are not reconstructed; a two-level header
  will appear as two ordinary rows.

## Sections, formulas, references

- `role: "heading_candidate"` + `heading_level` is a *candidate*. Confirm the
  numbering against the text (`2.1` → level 2). Do not promote a line that merely
  starts with a number ("2020 was …").
- `role: "equation_candidate"` only means the line contains math symbols and ends
  with `(n)`. Copy the symbols exactly; never rewrite them as LaTeX. A formula
  whose number sits on a separate line will not be flagged — check the right
  margin.
- References: the reference list is body text; `[12]` markers are part of the
  line and must survive into any quote. If the case asks for a reference count,
  count `lines[]` entries in the References block and state the page range.

## When the page looks wrong

1. Re-run the page alone: `--pages N --reading-order two-column` (or `single`).
2. Check `pages[].notes` and `pages[].reading_order_note` — a forced mode that
   found no gutter says so there.
3. Check `input.encrypted`, `document.pages_in_tree` (a truncated page tree looks
   like a short paper) and `summary.dropped_running_lines` (an over-eager strip
   would show the body line in `dropped`).
4. If an accelerator is installed, compare `pages[].char_count` with
   `pages[].accelerator_chars`; a large gap is a `--engine` re-run, not a guess.
5. Anything still unresolved goes into `uncertainty` with the page number. It is
   always better to report "page 7, column 2, lines 3–5 unreadable" than to write
   a plausible sentence.
