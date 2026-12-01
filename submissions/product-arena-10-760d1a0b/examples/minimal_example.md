> Illustrative synthetic example only — not an evaluation case, not a prepared answer.

# Minimal example: two nodes, one attested edge

## Input (synthetic)

`paper.txt`:

```
Silicon carbide (SiC) films were deposited on silicon substrates.
SEM images were acquired on a field-emission scanning electron microscope.
Raman spectroscopy measured the SiC band at 790 cm-1.
```

`graph.json`:

```json
{
  "nodes": [
    {"id": "n1", "label": "silicon carbide", "type": "material", "aliases": ["SiC"],
     "evidence": {"quote": "Silicon carbide (SiC) films were deposited",
                  "source_id": "paper", "section": "p1"}},
    {"id": "n2", "label": "SEM", "type": "method", "aliases": [],
     "evidence": {"quote": "SEM images were acquired", "source_id": "paper", "section": "p2"}}
  ],
  "edges": [
    {"source": "n2", "relation": "measures", "target": "n1", "direction": "a_to_b",
     "conditions": ["SiC band"], "strength": "direct",
     "evidence": {"quote": "Raman spectroscopy measured the SiC band at 790 cm-1.",
                  "source_id": "paper", "section": "p3"}}
  ]
}
```

## Commands

```
python3 /skills/weekly-skill/scripts/kg_build.py \
        --graph graph.json --source paper.txt --normalize --validate \
        --json-out validation.json

python3 /skills/weekly-skill/scripts/kg_build.py \
        --graph graph.json --source paper.txt --normalize \
        --neighbors "silicon carbide" --path "SEM" "silicon carbide" \
        --filter type=method --relation measures --export out/
```

## Output shape (abbreviated)

`validation.json`:

```json
{
  "graph_stats": {"nodes": 2, "edges": 1, "strengths": {"direct": 1}},
  "normalization": {
    "nodes_before": 2, "nodes_after": 2,
    "merge_groups": [],
    "id_map": {"n1": "material-silicon-carbide-…", "n2": "method-sem-…"}
  },
  "validation": {"ok": true, "critical_count": 0, "review_count": 0,
                 "codes": [], "issues": []},
  "coverage": {"nodes_with_evidence": 2, "edges_with_quote": 1,
               "sections_not_matching_a_paragraph_id": []}
}
```

`queries[0]` (neighbours):

```json
{
  "mode": "neighbors", "node": "material-silicon-carbide-…",
  "nodes": [{"id": "material-silicon-carbide-…", "type": "material",
             "label": "silicon carbide", "aliases": ["SiC"], "...": "..."}],
  "edges": [{"source": "method-sem-…", "relation": "measures",
             "target": "material-silicon-carbide-…", "direction": "a_to_b",
             "conditions": ["SiC band"], "strength": "direct",
             "evidence": {"quote": "Raman spectroscopy measured the SiC band at 790 cm-1.",
                          "section": "p3", "source_id": "paper"}}],
  "evidence": [{"edge": "method-sem-… -[measures]-> material-silicon-carbide-…",
                "quote": "Raman spectroscopy measured the SiC band at 790 cm-1.",
                "section": "p3", "source_id": "paper", "strength": "direct"}],
  "undetermined": []
}
```

`exports`: `graph.json`, `edges.csv`, `graph.dot` under `out/`, byte-identical on a
second run. A node that never occurs in the text, or an edge whose quote is absent,
would appear under `validation.issues` with `critical_count: 1` — that is the
repair signal, not something to explain away.
