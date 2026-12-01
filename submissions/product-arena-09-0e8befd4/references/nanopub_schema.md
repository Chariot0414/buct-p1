# Nanopublication schema and check-flag dictionary

Field dictionary for the assertion set, the exact meaning of every flag, and the
shape of the TriG / JSON export.

## 1. `assertions.json`

```json
{
  "case_id": "…",
  "source": {"title": "…", "authors": ["…"], "year": 2020, "doi": "10.…",
             "file": "paper.txt", "version": "1"},
  "assertions": [
    {"id": "a1",
     "text": "Dapagliflozin lowered fasting glucose in streptozotocin-treated rats.",
     "subject": "dapagliflozin", "predicate": "decreases", "object": "fasting glucose",
     "polarity": "positive",
     "conditions": ["streptozotocin-treated rats", "twelve weeks"],
     "confidence": "high", "type": "direct",
     "evidence": {"quote": "Dapagliflozin lowered fasting glucose in streptozotocin-treated rats.",
                  "section": "Abstract", "page_or_line": "p.1 l.4"}}
  ]
}
```

Tolerated spellings: `assertions` / `assertion_set` / `claims` / `statements`;
`subject`/`s`, `predicate`/`p`/`relation`, `object`/`o`; `conditions`/`qualifiers`/
`scope`; `evidence`/`support`; `type`/`assertion_type`/`kind` (`analysis`,
`inference`, `derived` are normalised to `inferred`); `page_or_line`/`page`/
`line`/`locator`. A bare list of assertions is accepted, but then the source
metadata is missing and `provenance_incomplete` fires — supply the wrapper.

| Field | Allowed values / expected content |
|---|---|
| `text` | one declarative claim, in the paper's terms, qualifiers kept |
| `subject` / `predicate` / `object` | the triple; all three required |
| `polarity` | `positive` / `negative` / `neutral` / `uncertain` |
| `conditions` | the scope that makes the claim true (species, dose, time, tissue, cohort) |
| `confidence` | `high` / `medium` / `low` (see SKILL.md §5 for the operational reading) |
| `type` | `direct` (the source states it) or `inferred` (plus `inference_note`) |
| `evidence.quote` | verbatim source span, ≤ 400 chars, minimal |
| `evidence.section` | section id/name the span sits in |
| `evidence.page_or_line` | page or line, e.g. `p.3 l.14` |

## 2. Flags → repair

| Flag | Severity | Meaning | Repair |
|---|---|---|---|
| `compound_assertion` | critical | two relation classes, or two clauses each with a relation **and** a number | split into one assertion per claim |
| `missing_condition` | critical | scoped text with empty `conditions[]`, or the quote's qualifier is absent from `text`+`conditions` | move the qualifier back, add the condition |
| `evidence_quote_absent` | critical | quote not found in `--source` (whitespace-normalised) | re-copy the span verbatim from the text layer |
| `evidence_too_long` | critical | quote > 400 chars | cut to the sentence that carries the claim |
| `evidence_normalised` | warning | matched only after punctuation/ellipsis tolerance | use the contiguous verbatim span |
| `analysis_without_inference_flag` | critical | interpretive wording added by the assertion, `type` not `inferred` | re-type and add `inference_note` |
| `duplicate_assertion` | critical | identical text to an earlier assertion | merge, keep the better evidence |
| `near_duplicate_assertion` | warning | token Jaccard > 0.85 | merge (see `--dedupe`) |
| `duplicate_id` | critical | `id` reused | renumber |
| `missing_evidence` | critical | no `evidence.quote` | bind the supporting span |
| `missing_provenance` | critical | no `section` and no `page_or_line` | add the locator |
| `provenance_incomplete` | critical | source metadata lacks title/authors/year | fill from the paper, never guess |
| `missing_spo` | critical | subject/predicate/object incomplete | complete the triple |
| `missing_text` | critical | assertion has no text | write the claim |
| `invalid_polarity` / `invalid_type` / `invalid_confidence` | warning | value outside the allowed set | use an allowed value |
| `empty_assertion_set` | critical | nothing supplied | extract at least the abstract's claims |

## 3. TriG export

One nanopublication per assertion, four **named** graphs each:

```
<np#head>        np:hasAssertion / hasProvenance / hasPublicationInfo, a np:Nanopublication
<np#assertion>   <np#claim> a np:Assertion ; subject, predicate, object, polarity,
                 confidence, assertionType, statement, evidenceQuote,
                 evidenceSection, evidenceLocator, [relation], condition*
<np#provenance>  <np#claim> prov:wasDerivedFrom <source> ;
                 prov:wasGeneratedBy <np#activity> . <np#activity> a prov:Activity ;
                 prov:used <source> ; prov:wasAssociatedWith "author"
<np#pubinfo>     dcterms:title / creator / created / identifier / hasVersion
```

- ids: `urn:nanopub:np-<sha256(assertion + source uri)[:16]>`, so re-running the
  same input reproduces identical ids and identical bytes; no timestamps are
  emitted.
- predicates a parser can act on: `urn:nanopub:vocab#subject|predicate|object|
  polarity|confidence|assertionType|statement|evidenceQuote|evidenceSection|
  evidenceLocator|condition|relation`.
- literals: quotes, backslashes, newlines, tabs and control characters are
  escaped; the file is UTF-8, so non-ASCII claims stay readable.
- `trig.balanced` in the report is a brace scan outside literals, IRIs and
  comments — a structural sanity check, not a full schema validation.
- The JSON export (`--json-out`) repeats every graph as arrays of
  `{subject, predicate, object}` triples with fully expanded IRIs, so a downstream
  program needs no prefix resolution and no TriG parser. Ship both.

## 4. Stats the agent should read

`--stats` reports `by_confidence`, `by_type`, `by_polarity`, `by_section`,
`top_predicates`, `with_conditions` / `without_conditions`,
`condition_coverage_pct`, `inferred_pct`, `evidence_quote_chars` (min/median/max)
and `sections_covered`. Use it to answer: does the Conclusion section have
assertions? is every claim conditional? is anything typed `inferred` at all when
the paper argues a mechanism? Are the quotes actually short?
