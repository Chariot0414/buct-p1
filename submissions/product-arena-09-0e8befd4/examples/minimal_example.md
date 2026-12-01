# Minimal example (synthetic)

> **Illustrative synthetic example only — not an evaluation case, not a prepared answer.**

The paper and the assertions below are invented for this file. Everything else is
the real interface.

## Input

`/app/work/paper.txt` (excerpt):

```text
Abstract

Dapagliflozin lowered fasting glucose in streptozotocin-treated rats after twelve weeks of treatment.

3 Results

Fasting glucose fell from 14.2 mmol/L to 10.8 mmol/L in the treated group, while the vehicle
group rose from 14.0 mmol/L to 15.1 mmol/L over the same twelve weeks.

Urinary glucose excretion increased four-fold in the treated group.

4 Discussion

The glucose lowering is consistent with increased urinary glucose excretion, although
transporter abundance was not measured.
```

`/app/work/assertions.json` (two good assertions, one deliberately broken):

```json
{"case_id": "demo-np-001",
 "source": {"title": "Dapagliflozin and renal glucose handling in rats",
            "authors": ["Zhang S", "Doe J"], "year": 2020,
            "doi": "10.1000/example.2020.17", "file": "paper.txt", "version": "1"},
 "assertions": [
  {"id": "a1",
   "text": "Dapagliflozin lowered fasting glucose in streptozotocin-treated rats.",
   "subject": "dapagliflozin", "predicate": "decreases", "object": "fasting glucose",
   "polarity": "positive", "conditions": ["streptozotocin-treated rats", "twelve weeks"],
   "confidence": "high", "type": "direct",
   "evidence": {"quote": "Dapagliflozin lowered fasting glucose in streptozotocin-treated rats.",
                "section": "Abstract", "page_or_line": "p.1 l.4"}},
  {"id": "a2",
   "text": "Glucose fell by 3.4 mmol/L and body weight rose by 12 g.",
   "subject": "dapagliflozin", "predicate": "decreases", "object": "fasting glucose",
   "polarity": "positive", "conditions": [],
   "confidence": "high", "type": "direct",
   "evidence": {"quote": "Fasting glucose fell from 14.2 mmol/L to 10.8 mmol/L in the treated group",
                "section": "3 Results", "page_or_line": "p.3 l.14"}}
 ]}
```

## Commands

```bash
python3 /skills/weekly-skill/scripts/nanopub_build.py \
        --input /app/work/assertions.json --source /app/work/paper.txt \
        --validate --json-out /app/work/validate.json

python3 /skills/weekly-skill/scripts/nanopub_build.py \
        --input /app/work/assertions.json --source /app/work/paper.txt \
        --dedupe --stats --json-out /app/work/coverage.json

python3 /skills/weekly-skill/scripts/nanopub_build.py \
        --input /app/work/assertions.json --source /app/work/paper.txt \
        --validate --trig /app/output/nanopubs.trig --json-out /app/work/export.json

python3 /skills/weekly-skill/scripts/verify_contract.py \
        --case /input/case.json --result /app/output/result.json
```

## Output shape

`--validate` (abbreviated):

```json
{"mode": "validate", "assertions": 2, "quote_check": "against --source",
 "summary": {"critical_count": 1, "critical_flags": ["compound_assertion"],
             "warning_count": 0},
 "violations": [{"flag": "compound_assertion", "severity": "critical",
                 "where": "assertions[1] id=a2",
                 "detail": "one assertion carries more than one independently checkable claim: two relation classes in one assertion: decrease, increase. Split it so each assertion can be true or false on its own",
                 "value": ["decrease", "increase"]}]}
```

`--stats` (abbreviated):

```json
{"total": 2, "by_confidence": {"high": 2}, "by_type": {"direct": 2},
 "by_section": {"Abstract": 1, "3 Results": 1}, "sections_covered": ["3 Results", "Abstract"],
 "condition_coverage_pct": 50.0, "inferred_pct": 0.0,
 "evidence_quote_chars": {"min": 70, "median": 70, "max": 70}}
```

`nanopubs.trig` (abbreviated; one nanopublication shown, 4 graphs):

```trig
@prefix np: <http://www.nanopub.org/nschema#> .
@prefix prov: <http://www.w3.org/ns/prov#> .
@prefix dcterms: <http://purl.org/dc/terms/> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

<urn:nanopub:np-7747ff45c40313d8#head> {
  <urn:nanopub:np-7747ff45c40313d8> np:hasAssertion <urn:nanopub:np-7747ff45c40313d8#assertion> .
  <urn:nanopub:np-7747ff45c40313d8> np:hasProvenance <urn:nanopub:np-7747ff45c40313d8#provenance> .
  <urn:nanopub:np-7747ff45c40313d8> np:hasPublicationInfo <urn:nanopub:np-7747ff45c40313d8#pubinfo> .
  <urn:nanopub:np-7747ff45c40313d8> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> np:Nanopublication .
}

<urn:nanopub:np-7747ff45c40313d8#assertion> {
  <urn:nanopub:np-7747ff45c40313d8#claim> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> np:Assertion .
  <urn:nanopub:np-7747ff45c40313d8#claim> <urn:nanopub:vocab#subject> "dapagliflozin" .
  <urn:nanopub:np-7747ff45c40313d8#claim> <urn:nanopub:vocab#predicate> "decreases" .
  <urn:nanopub:np-7747ff45c40313d8#claim> <urn:nanopub:vocab#object> "fasting glucose" .
  <urn:nanopub:np-7747ff45c40313d8#claim> <urn:nanopub:vocab#evidenceQuote> "Dapagliflozin lowered fasting glucose in streptozotocin-treated rats." .
  <urn:nanopub:np-7747ff45c40313d8#claim> <urn:nanopub:vocab#evidenceLocator> "p.1 l.4" .
}

<urn:nanopub:np-7747ff45c40313d8#provenance> {
  <urn:nanopub:np-7747ff45c40313d8#claim> prov:wasDerivedFrom <https://doi.org/10.1000/example.2020.17> .
  <urn:nanopub:np-7747ff45c40313d8#claim> prov:wasGeneratedBy <urn:nanopub:np-7747ff45c40313d8#activity> .
}
```

`export.json` is the same graph as arrays of triples with fully expanded IRIs, so
a downstream program needs neither a TriG parser nor prefix resolution:

```json
{"nanopublications": [{"id": "urn:nanopub:np-7747ff45c40313d8",
   "graphs": {"head": "urn:nanopub:np-7747ff45c40313d8#head", "assertion": "…", "provenance": "…", "publication_info": "…"},
   "triples": {"assertion": [{"subject": "urn:nanopub:np-7747ff45c40313d8#claim",
                              "predicate": "urn:nanopub:vocab#subject",
                              "object": {"literal": "dapagliflozin"}}]}}],
 "trig": {"graphs_per_nanopub": ["head", "assertion", "provenance", "publication_info"],
          "nanopublication_count": 2, "balanced": true}}
```

Then `result.json` carries the contract fields from `case.json` plus `case_id`,
`status`, `assertions`, `nanopublications`, `stats`, `uncertainty`, `evidence`,
and `check`; `verify_contract.py` must print `CONTRACT OK`.
