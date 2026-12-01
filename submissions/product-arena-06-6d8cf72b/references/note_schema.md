# Note schema and check-flag dictionary

Field dictionary for `notes.json` (the domain record), the anchor rules the
checker enforces, and the exact repair for every flag.

## 1. `notes.json`

```json
{
  "case_id": "…",
  "source_file": "paper.txt",
  "paper_card": {
    "research_question": {"text": "…", "anchor": {"section_id": "sec-001", "quote": "…"}},
    "data":              {"text": "…", "anchor": {"section_id": "sec-004", "quote": "…"}},
    "methods":           {"text": "…", "anchor": {"section_id": "sec-005", "quote": "…"}},
    "conditions":        {"text": "…", "anchor": {"section_id": "sec-004", "quote": "…"}},
    "key_findings":      [{"text": "…", "anchor": {"section_id": "sec-006", "quote": "…"}}],
    "limitations":       [{"text": "…", "anchor": {"section_id": "sec-007", "quote": "…"}}],
    "reported_numbers":  [{"text": "…", "anchor": {"section_id": "sec-006", "quote": "…"}}]
  },
  "section_notes": [
    {"section_id": "sec-003", "heading": "2 Materials and Methods", "kind": "methods",
     "points": [{"text": "…", "anchor": {"section_id": "sec-004", "quote": "…"}}]}
  ]
}
```

`text` may also be spelled `claim` / `statement` / `value` / `number` / `summary`;
`anchor` may be spelled `evidence` / `locator`; a bare string anchor is read as a
quote. `--cards` emits this file with `TODO` placeholders; `--check` flags any
placeholder that survives.

**What each card field must hold, not what the template says:**

| Field | Content | Must not be |
|---|---|---|
| `research_question` | the question the paper itself poses, in its own terms | a field-level topic ("cancer research") |
| `data` | dataset / cohort / material actually analysed, with size | "the data" |
| `methods` | the decisive procedure (assay, model, estimator), named | "various methods" |
| `conditions` | the enabling conditions: species, dose, temperature, time, site, inclusion criteria | empty when the paper states them |
| `key_findings[]` | one separable finding per entry, with direction and magnitude | a paragraph containing three claims |
| `limitations[]` | stated limitations first; design-implied ones marked as inferred | generic "small sample" when n is adequate |
| `reported_numbers[]` | numbers that carry the conclusions, copied exactly | derived or re-rounded values |

## 2. Anchor rules

1. `section_id` must exist in `outline.json` (`sec-NNN`, document order).
2. `quote` must be a substring of the source after whitespace normalisation
   (curly quotes, en/em dashes, non-breaking spaces are normalised too). A match
   that needs punctuation-only or `...`-split tolerance is accepted with an
   `anchor_normalised` warning — prefer the exact span.
3. `quote` ≥ 40 characters. Exception: a short span that carries a number
   (`"n = 24"`, `"p < 0.001"`) is a precise anchor and is not flagged.
4. `quote` must not cover ≥ 70 % of a section longer than 400 characters: that
   points at the whole section, not at the supporting span.
5. The quote should sit inside the anchored section's span; if it verifies
   globally but sits elsewhere you get `anchor_section_mismatch` (warning) —
   re-anchor to the section the span actually belongs to.

## 3. Flags → repair

| Flag | Severity | Meaning | Repair |
|---|---|---|---|
| `anchor_missing` | critical | entry has no anchor/quote | copy the supporting span from the outline line range |
| `anchor_unverified` | critical | quote does not occur in the source | re-copy verbatim, or drop the claim |
| `anchor_too_coarse` | critical | quote < 40 chars (no number) or ≈ whole section | extend to the full supporting clause |
| `anchor_normalised` | warning | matched only after punctuation/ellipsis tolerance | replace with the exact contiguous span |
| `anchor_section_mismatch` | warning | quote is real but outside the anchored section | change `section_id` to the right section |
| `number_not_in_source` | critical | numeric claim absent from the source (bare 1–2 digit integers in note text are warnings) | copy the source number or delete the claim |
| `section_not_noted` | critical for methods/results/conclusion, warning otherwise | a section the paper has is not covered | add a section note, or explain the omission in `uncertainty` |
| `unknown_section_id` | critical | id not in the outline | use the id from `--outline`, never guess |
| `card_field_missing` | critical for the first five fields | fixed card field empty | fill it, or state "not reported in the source" |
| `placeholder_left` | critical | a `TODO` survived | replace with source content |
| `note_text_missing` | critical | entry has no text | write the claim or remove the entry |
| `notes_empty` | critical | nothing to check | produce at least the card |

`structure_inferred: true` is not a violation but a report field: no headings were
found and the section boundaries were clustered from lexical shift. Verify them
by hand before anchoring, and repeat the caveat in `uncertainty`.

## 4. Stable note ids (Markdown)

`card-<field-with-dashes>-NN` for card entries (`card-key-findings-01`) and
`<section_id>-pNN` for section points (`sec-004-p01`). Ids depend only on field
order and section ids, so re-rendering the same `notes.json` with the same source
reproduces the same file, and a downstream citation can quote an id verbatim.
