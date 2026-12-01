# Knowledge-graph schema and rule book

Binding for `scripts/kg_build.py`. Anything not listed here is not a relation, not a
node type, and not a severity level.

## 1. Node

| Field | Required | Meaning |
|---|---|---|
| `id` | yes (assigned by `--normalize`) | `<type>-<slug>-<sha1(type|canonical)[:8]>`; a hash of the canonical label, never a counter |
| `label` | yes | the canonical surface form; must occur in some source (label or alias) |
| `canonical` | written by `--normalize` | sticky canonical form, so re-runs and increments keep the same id |
| `type` | yes | `person / material / method / task / metric / conclusion / dataset / other` |
| `aliases` | no | other surface forms **present in the text**; folded case/hyphen/abbreviation/full-form |
| `evidence.quote` | yes | verbatim 30–200 char span copied from the paper |
| `evidence.source_id` | yes | paper id from `corpus-manifest.json` or the file's own id |
| `evidence.section` | yes | JATS `p id` / JSON `paragraph_id` — **not a PDF page number** |
| `evidence_all` | written on merge | every member's evidence, in stable order |
| `merged_from` | written on merge | ids/labels/types of the collapsed nodes |

Never invent an alias to make a query pass. A node with no attested surface form is
an `entity_not_in_source` violation and must be removed.

## 2. Edge

| Field | Required | Meaning |
|---|---|---|
| `source`, `target` | yes | node ids (labels are resolved by `--normalize`) |
| `relation` | yes | one of the nine values below |
| `direction` | yes | `a_to_b` / `b_to_a` / `symmetric` |
| `conditions` | yes, may be `[]` | temperature, atmosphere, sample, scale, metric definition; copied from the sentence |
| `strength` | yes | `direct` or `inferred` |
| `evidence.quote` | yes | verbatim span; elision with `…` is allowed only between attested fragments |
| `evidence.source_id`, `evidence.section` | yes | paper id + paragraph id |
| `evidence_all` | written on merge | all attestations of the same assertion |

## 3. Closed relation vocabulary

| Relation | Typical direction | Direct only when the sentence … |
|---|---|---|
| `uses` | a_to_b | says A uses/employs/adopts B |
| `compares_with` | symmetric | explicitly compares A and B |
| `outperforms` | a_to_b | states a better measured result, with the metric and conditions |
| `supports` | a_to_b | the claim/result supports the conclusion |
| `contradicts` | a_to_b | the result conflicts with the claim/conclusion |
| `measures` | a_to_b | the method/instrument measures the property |
| `part_of` | a_to_b | A is a component/subset of B |
| `applied_to` | a_to_b | the method/material is applied to the task/system |
| `improves` | a_to_b | the intervention improves the metric |

`inferred` is mandatory for: co-occurrence, review-sentence restatement, cross-paper
comparison whose quote does not name both endpoints, and any relation the reader
constructed by joining two sentences.

## 4. Validation codes and severity

Critical (`--fail-on-critical` exits 1):

| Code | Trigger |
|---|---|
| `entity_not_in_source` | label **and** every alias absent from the source text |
| `edge_missing_evidence` | edge has no `evidence.quote` |
| `edge_evidence_quote_absent` | quote not attested in the declared source (after NFKC + whitespace-collapse + ellipsis fragments) |
| `relation_type_invalid` | relation outside the nine values |
| `inferred_edge_flagged_as_direct` | `direct` edge with an inference marker, or cross-paper `direct` whose quote does not name both endpoints |
| `duplicate_node` | same normalised label/alias on two nodes **of the same type** |
| `dangling_edge` | endpoint not present in `nodes` |

Review (reported, never fatal):

| Code | Trigger |
|---|---|
| `suspect_merge` | aliases attested in clearly different type contexts; or same label on **different types** (homonym — do not merge) |
| `node_evidence_missing` / `node_evidence_quote_absent` | node has no evidence, or its quote is not attested |
| `evidence_source_mismatch` | quote attested only outside the declared `source_id` |
| `strength_undeclared` | no `direct`/`inferred` |
| `node_type_unknown`, `direction_invalid`, `node_id_missing` | schema drift |
| `cross_paper_condition_unstated` | explicit cross-paper comparison with no conditions |

## 5. Alias and merge policy

Fold in this order, and record every decision:

1. case, hyphens, underscores and surrounding punctuation (`fold_key`);
2. `full form (ABBR)` pairs, and a type-guarded abbreviation lexicon
   (`ABBREV_LEXICON`: only same-type merges; `CV` method vs `CV` metric never merge);
3. `--alias-map` pairs, including zh/en names supplied by the case.

Canonical label priority: explicit `canonical` (sticky) → `--alias-map` preferred value
→ longest surface form (full form beats abbreviation) → lexicographic. Canonical id is
`sha1(type|canonical)`; never a running counter.

Do **not** merge: same spelling on different types; different physical samples from
different papers; a paper's sample instance with the material class. Keep them as
separate nodes and explain in `change_record`.

## 6. Query contract

Every query result carries `nodes`, `edges`, `evidence` (quote + section + source_id +
strength per edge) and `undetermined` (unresolved aliases, empty results, inferred-only
edges, cross-paper caveats). A query that cannot be answered returns an empty subgraph
**and** the reason; it never fabricates a path.

## 7. Maintenance

- Add a relation → `RELATIONS` + table above + SKILL list.
- Add an abbreviation → `ABBREV_LEXICON` with its node type.
- Add an issue → `CRITICAL_CODES` / `REVIEW_CODES` + table above.
- Keep the self-test offline and `tempfile`-only; every new code needs a fixture.
