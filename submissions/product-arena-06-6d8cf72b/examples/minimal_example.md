# Minimal example (synthetic)

> **Illustrative synthetic example only — not an evaluation case, not a prepared answer.**

The paper below is invented for this file. Everything else is the real interface.

## Input

`/app/work/paper.md` (excerpt; headings kept, body abridged):

```markdown
# Glucose handling in mice

## Abstract

We asked whether a high-fat diet changes hepatic glucose output in C57BL/6J mice.
We fed 24 mice for 12 weeks and measured fasting glucose every fortnight.

## 2 Methods

### 2.1 Participants

Male C57BL/6J mice (n = 24) were housed at 22 degrees Celsius on a 12 h light cycle.

## 3 Results

Fasting glucose rose from 8.1 mmol/L to 11.4 mmol/L in the high-fat group over 12
weeks, whereas the control group stayed near 8.0 mmol/L for the whole period.

## 5 Conclusion

A high-fat diet raised fasting glucose in this cohort, and the effect appeared
within eight weeks of the diet switch.
```

## Commands

```bash
python3 /skills/weekly-skill/scripts/note_builder.py \
        --source /app/work/paper.md --outline --json-out /app/work/outline.json

python3 /skills/weekly-skill/scripts/note_builder.py \
        --source /app/work/paper.md --cards --json-out /app/work/notes.json
# ... fill notes.json ...
python3 /skills/weekly-skill/scripts/note_builder.py \
        --source /app/work/paper.md --notes /app/work/notes.json \
        --check --json-out /app/work/check.json --md-out /app/work/repair.md

python3 /skills/weekly-skill/scripts/note_builder.py \
        --source /app/work/paper.md --notes /app/work/notes.json \
        --to-markdown --md-out /app/output/note.md

python3 /skills/weekly-skill/scripts/verify_contract.py \
        --case /input/case.json --result /app/output/result.json
```

`--outline` prints, and `outline.json` carries:

```json
{"structure_inferred": false, "section_count": 5,
 "sections": [
   {"id": "sec-001", "level": 1, "heading": "Abstract", "kind": "abstract",
    "line_start": 3, "line_end": 7, "char_start": 25, "char_end": 210},
   {"id": "sec-003", "level": 2, "heading": "2.1 Participants", "kind": "methods",
    "parent_id": "sec-002", "line_start": 15, "line_end": 17, "...": "..."}],
 "tree": [{"id": "sec-001", "heading": "Abstract", "children": []}, "..."]}
```

A filled `notes.json` entry (the quote is a verbatim span, ≥ 40 characters):

```json
{"text": "Fasting glucose rose from 8.1 to 11.4 mmol/L over 12 weeks.",
 "anchor": {"section_id": "sec-004",
            "quote": "Fasting glucose rose from 8.1 mmol/L to 11.4 mmol/L in the high-fat group over 12"}}
```

`--check` output (abbreviated; a clean note next to one broken entry):

```json
{"mode": "check", "entries": 9, "anchors_verified": 8,
 "summary": {"critical_count": 1, "critical_flags": ["anchor_unverified"],
             "warning_count": 0},
 "coverage": [{"section_id": "sec-001", "kind": "abstract", "noted": true, "...": "..."}],
 "numbers": {"source_distinct_numbers": 12, "not_in_source": []},
 "violations": [{"flag": "anchor_unverified", "severity": "critical",
                 "where": "paper_card.key_findings[0]",
                 "detail": "anchor quote does not occur in the source (whitespace-normalised)"}]}
```

`--to-markdown` produces (abbreviated):

```markdown
# Structured reading note — paper.md

## Paper card

### Key findings

- `card-key-findings-01` Fasting glucose rose from 8.1 to 11.4 mmol/L over 12 weeks.
  - anchor `sec-004`: "Fasting glucose rose from 8.1 mmol/L to 11.4 mmol/L in the high-fat group over 12"

## Section notes

### `sec-004` · 3 Results  (results)

- `sec-004-p01` Glucose rose from 8.1 to 11.4 mmol/L.
  - > Fasting glucose rose from 8.1 mmol/L to 11.4 mmol/L in the high-fat group over 12
  - anchor `sec-004`

## Anchor index
| note id | section | kind | quote (first 80 chars) |
|---|---|---|---|
| `card-key-findings-01` | `sec-004` | results | Fasting glucose rose from 8.1 mmol/L to 11.4 mmol/L… |
```

Then `result.json` carries the contract fields from `case.json` plus `case_id`,
`status`, `uncertainty`, `evidence`, `paper_card`, `section_notes`, and `check`;
`verify_contract.py` must print `CONTRACT OK`.
