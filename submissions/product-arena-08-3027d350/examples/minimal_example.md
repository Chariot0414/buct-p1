# Minimal example — synthetic two-column page

> **Illustrative synthetic example only — not an evaluation case, not a prepared answer.**

The input below is a hand-written PDF built by `pdf_layout.py --self-test`
(`_stream_pdf` / `_txt`). It is not a hidden case and contains no case data.

## Input

One page, US Letter, two columns plus a running header, a table row and a page
number (stream order puts the right column first on purpose):

```
BT /F1 9 Tf 1 0 0 1 72 760 Tm (JOURNAL OF TESTING VOL 1) Tj ET
BT /F1 10 Tf 1 0 0 1 320 650 Tm (RIGHT 0 alpha beta) Tj ET
BT /F1 10 Tf 1 0 0 1 320 636 Tm (RIGHT 1 alpha beta) Tj ET
BT /F1 10 Tf 1 0 0 1 320 622 Tm (RIGHT 2 alpha beta) Tj ET
BT /F1 10 Tf 1 0 0 1 72 650 Tm (LEFT 0 gamma delta) Tj ET
BT /F1 10 Tf 1 0 0 1 72 636 Tm (LEFT 1 gamma delta) Tj ET
BT /F1 10 Tf 1 0 0 1 72 622 Tm (LEFT 2 gamma delta) Tj ET
```

## Commands

```bash
python3 /skills/weekly-skill/scripts/pdf_layout.py --pdf example.pdf \
        --json-out layout.json --text-out paper.txt
```

## Output shape (abbreviated)

```json
{
  "tool": "pdf_layout.py", "version": "1.0", "status": "success",
  "input": {"path": "example.pdf", "bytes": 1043, "pdf_version": "1.4",
            "sha256": "...", "encrypted": false},
  "engine": {"builtin": "pdf_layout-1.0", "accelerators": {"pdftotext": null},
             "text_source": "builtin"},
  "document": {"pages_in_tree": 1, "pages_selected": [1],
               "reading_order_mode": "auto"},
  "summary": {"pages_processed": 1, "pages_with_text": 1,
              "pages_without_text_layer": [], "lines": 7,
              "dropped_running_lines": 1, "tables": 0, "table_candidates": 0,
              "heading_candidates": 0, "equation_candidates": 0,
              "continuations": 0, "unmapped_glyphs": 0},
  "pages": [{
    "page": 1, "width": 612.0, "height": 792.0, "layout": "two-column",
    "text_layer_present": true, "text_layer_absent": false,
    "char_count": 116, "block_count": 6,
    "dropped": [{"page": 1, "text": "JOURNAL OF TESTING VOL 1",
                 "bbox": [72.0, 751.0, 184.5, 763.0],
                 "reason": "repeated_running_text:journal of testing # ..."}],
    "lines": [
      {"page": 1, "block_index": 1, "column": "left",
       "text": "LEFT 0 gamma delta", "bbox": [72.0, 640.0, 162.0, 653.0],
       "source": "pdf:Tj", "size": 10.0},
      {"page": 1, "block_index": 2, "column": "left", "text": "LEFT 1 gamma delta", "...": "..."},
      {"page": 1, "block_index": 3, "column": "left", "text": "LEFT 2 gamma delta", "...": "..."},
      {"page": 1, "block_index": 4, "column": "right", "text": "RIGHT 0 alpha beta", "...": "..."},
      {"page": 1, "block_index": 5, "column": "right", "text": "RIGHT 1 alpha beta", "...": "..."},
      {"page": 1, "block_index": 6, "column": "right", "text": "RIGHT 2 alpha beta", "...": "..."}
    ],
    "tables": []
  }],
  "tables": [], "continuations": [],
  "uncertainty": [],
  "warnings": []
}
```

`paper.txt` starts with `--- page 1 (two-column, 6 block(s)) ---` and lists the
three `LEFT` lines before the three `RIGHT` lines — which is the whole point: the
stream order was right-column-first, the reading order is left-then-right.

## What a result entry would look like

```json
{"case_id": "example-001", "status": "partial",
 "answer": "The page reports six body lines under the heading 'JOURNAL OF TESTING VOL 1'.",
 "evidence": [{"page": 1, "block": 1, "quote": "LEFT 0 gamma delta", "source": "layout.json"}],
 "uncertainty": ["table detection not exercised on this page"],
 "change_record": "pdf_layout.py --pdf example.pdf --json-out layout.json"}
```

The quote is a verbatim substring of `lines[].text`; `page` is the PDF page tree
index. Replace with real case content when running a real case.
