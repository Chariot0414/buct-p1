# kg_build.py — evidence-bound literature knowledge graph toolchain

## Architecture

| File | Role |
|---|---|
| `SKILL.md` | the procedure the agent follows: contract → extract → normalize → validate → query → export → gate |
| `scripts/kg_build.py` | the domain engine: source loading, graph adaptation, validation, alias folding, canonical ids, three query modes, deterministic export, incremental merge |
| `scripts/verify_contract.py` | copied verbatim; checks `result.json` against `case.json`'s `output_contract` and `case_id` |
| `references/kg_schema.md` | schema, closed relation vocabulary, issue-severity table, maintenance notes |
| `examples/minimal_example.md` | synthetic paper → commands → abbreviated output shape |

`kg_build.py` imports only the Python 3.8+ standard library: no network, no pip, no
graphviz binary (the `.dot` is text), no XML/CSV dependency beyond `re`/`html`/`csv`.

## Running locally

```
# validate a graph against the actual papers
python3 scripts/kg_build.py --graph graph.json \
        --source paperA.xml paperB.json --validate --json-out validation.json

# fold aliases + canonical hash ids, validate, export graph.json/edges.csv/graph.dot
python3 scripts/kg_build.py --graph graph.json --normalize \
        --source paperA.xml paperB.json --validate --export out/

# query: neighbours / path / typed subgraph (also via --query "path:<a>-><b>")
python3 scripts/kg_build.py --graph out/graph.json --neighbors graphene
python3 scripts/kg_build.py --graph out/graph.json --path graphene copper --max-hops 3
python3 scripts/kg_build.py --graph out/graph.json --filter type=material --relation outperforms

# merge a new paper without renumbering existing nodes
python3 scripts/kg_build.py --graph new.json --incremental out/graph.json --export merged/

# gate the run
python3 scripts/kg_build.py --graph graph.json --source papers... --validate --fail-on-critical
python3 scripts/verify_contract.py --case /input/case.json --result /app/output/result.json
```

Exit codes: `0` ran (validation findings are data), `1` critical violations **and**
`--fail-on-critical`, `2` usage/unreadable input. `--help` lists every flag, including
`--alias-map`, `--json-out`, `--case` and `--self-test`.

## Self-tests

```
python -B scripts/kg_build.py --self-test
python -B scripts/verify_contract.py --self-test
```

The domain self-test runs 10 offline `tempfile` fixtures: clean graph, absent quote,
invented entity, invalid relation, SEM full-form folding with stable ids across a
re-run, three query modes, byte-identical export, incremental merge with id
preservation, elided-quote attestation plus exit codes, and explicit vs inferred
cross-paper comparison.

## Scope and limits

- Validates structure and span attestation, not scientific truth; it cannot read PDFs.
- Alias folding is mechanical: case/hyphen, `full form (ABBR)`, a type-guarded
  abbreviation lexicon, and the caller's `--alias-map`. It never invents an alias.
- `suspect_merge` is a review signal, not a verdict; same-spelling different-type
  homonyms are kept separate.
- Cross-paper `direct` edges pass only when one quote names both endpoints; conditions
  are never reconciled — conflicts stay for the author.
- Graph JSON is read leniently (`entities`/`relations`, `name`/`from`/`to`/`predicate`,
  nested `knowledge_graph`) and sources may be files or directories, so odd case
  formats do not traceback.

## Maintenance

- Add a relation → `RELATIONS` + `references/kg_schema.md` + the SKILL list.
- Add an abbreviation → `ABBREV_LEXICON` as `ABBR: (node_type, full form)`; the type
  guard prevents cross-type merges. zh/en pairs go through `--alias-map`.
- Add an issue code → `CRITICAL_CODES` or `REVIEW_CODES` + the severity table; every
  new code needs a self-test fixture.
- Keep the self-test offline and `tempfile`-only.

## Licence
Skill text CC BY 4.0; code MIT. Examples are illustrative, not prepared answers.
