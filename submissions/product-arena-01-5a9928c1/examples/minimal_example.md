# Minimal example — term lock, alignment, audit

> **Illustrative synthetic example only — not an evaluation case, not a prepared answer.**

## 1. Input snippet (synthetic, `/app/work/source.md`)

```markdown
## 3.1 细胞凋亡

细胞凋亡在 12.5 mg/mL 处理组中显著增加（图 2a）[12]。
与对照组相比，凋亡指数由 3.1% 升至 18.7%（$p<0.05$）。
```

## 2. Frozen term table (`/app/work/terms.json`)

```json
[
  {"source": "细胞凋亡", "target": "apoptosis"},
  {"source": "凋亡指数", "target": "apoptotic index"},
  {"source": "处理组",   "target": "group"},
  {"source": "对照组",   "target": "control"}
]
```

## 3. Commands (exact)

```bash
# a. propose candidate terms, then confirm the ones the material pins down
python3 scripts/term_bilingual.py --source source.md --extract --json-out terms.candidates.json

# b. freeze the table you confirmed
python3 scripts/term_bilingual.py --terms terms.json --glossary-out glossary.json

# c. the translation is written by the agent, one line per source sentence:
#    id | source | target
#    P02-S1 | 细胞凋亡在 12.5 mg/mL 处理组中显著增加（图 2a）[12]。 | Apoptosis increased significantly in the 12.5 mg/mL group (Fig. 2a) [12].
#    P02-S2 | 与对照组相比，凋亡指数由 3.1% 升至 18.7%（$p<0.05$）。 | Compared with the control, the apoptotic index rose from 3.1% to 18.7% ($p<0.05$).

# d. prove nothing was dropped
python3 scripts/term_bilingual.py --source source.md --target target.md --align --json-out align.json

# e. audit term lock + protected elements, repair only what is flagged
python3 scripts/term_bilingual.py --source source.md --target target.md --terms terms.json \
        --check --json-out check.json --md-out check.md

# f. gate the deliverable
python3 scripts/verify_contract.py --case case.json --result result.json
```

## 4. Output shape (abbreviated)

`align.json`:

```json
{
  "mode": "align", "method": "index", "source_units": 3, "target_units": 3,
  "pairs": [{"source_id": "P01-S1", "target_id": "P01-S1", "source": "## 3.1 细胞凋亡",
             "target": "## 3.1 Apoptosis"}, "..."],
  "missing_translation": [], "extra_target": [],
  "summary": {"paired": 3, "missing": 0, "extra": 0}
}
```

`check.json` (a clean pair; a drifted one differs only in `flags`):

```json
{
  "mode": "check",
  "inputs": {"source_units": 3, "target_units": 3, "terms": 4},
  "alignment": {"method": "index", "missing_translation": [], "extra_target": []},
  "terms": [
    {"source": "细胞凋亡", "target": "apoptosis", "status": "locked",
     "occurrences": 1, "rendered": 1, "units_rendered": ["P02-S1"],
     "units_unrendered": [], "renderings_seen": ["apoptosis"], "flags": []},
    "..."
  ],
  "units": [
    {"source_id": "P02-S2", "target_id": "P02-S2",
     "source": "与对照组相比，凋亡指数由 3.1% 升至 18.7%（$p<0.05$）。",
     "target": "Compared with the control, the apoptotic index rose from 3.1% to 18.7% ($p<0.05$).",
     "flags": []},
    "..."
  ],
  "document_flags": [],
  "summary": {"units_source": 3, "units_target": 3, "paired": 3, "missing_translation": 0,
              "extra_target": 0, "critical_count": 0, "warning_count": 0, "flags_by_kind": {}}
}
```

What one drifted unit looks like instead (same table, target says `programmed cell
death` in P04-S1 and drops `mg/mL` in P02-S1):

```json
{"source_id": "P02-S1", "target_id": "P02-S1",
 "flags": [
   {"flag": "unit_lost", "severity": "critical",
    "evidence": {"source_unit": "P02-S1", "target_unit": "P02-S1",
                 "quote": "细胞凋亡在 12.5 mg/mL 处理组中显著增加（图 2a）[12]。",
                 "detail": "unit 'mg/mL' missing from target unit"}},
   {"flag": "term_not_rendered", "severity": "critical",
    "evidence": {"source_unit": "P02-S1", "target_unit": "P02-S1", "quote": "…",
                 "detail": "locked rendering 'apoptosis' for source term '细胞凋亡' is absent"}}]},
"summary": {"critical_count": 2, "flags_by_kind": {"term_inconsistent": 1, "unit_lost": 1,
                                                   "term_not_rendered": 1}}
```

## 5. `result.json` (abbreviated, contract fields elided as `...`)

```json
{
  "case_id": "DEMO-000",
  "...": "every field named by output_contract",
  "status": "success",
  "pairs": [{"id": "P02-S1", "source": "细胞凋亡在 12.5 mg/mL …", "target": "Apoptosis increased …"}],
  "term_table": [{"source": "细胞凋亡", "target": "apoptosis", "variants": [],
                  "rejected": [], "status": "locked", "note": ""}],
  "uncertainty": [],
  "needs_author_confirmation": [],
  "evidence": [{"source_file": "source.md", "unit": "P02-S1", "flag": "unit_lost",
                "decision": "restored mg/mL from the source"}],
  "audit": {"align": {"paired": 3, "missing": 0, "extra": 0},
            "check": {"critical_count": 0, "flags_by_kind": {}}}
}
```
