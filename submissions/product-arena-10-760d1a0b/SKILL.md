---
name: literature-knowledge-graph-evidence-builder
description: Build, validate, query, export and incrementally update an evidence-bound literature knowledge graph from real paper text (JATS XML / JSON paragraph indexes / plain text). Use when a task asks for 文献知识图谱 / 知识图谱构建 / 实体关系抽取 / 实体对齐 / 关系抽取 / 证据绑定 / 图谱查询 / 增量更新 / literature knowledge graph / entity-relation extraction / provenance binding / graph query — especially when the deliverable must trace every node and edge to a paper id, paragraph id and verbatim quote. Do NOT use for free-form literature summaries, single-paper question answering with no graph artifact, or bibliometric statistics that do not need entity/relation evidence.
---

# Evidence-bound literature knowledge graph

## 1. What this skill changes about the job

A whiteboard model asked to "build a knowledge graph from these papers" produces a
plausible graph: training-data concepts as nodes, `compares_with` inferred from
co-occurrence, aliases merged by common sense, and no span behind any node. Four
failures are graded: 抽得准 (text-attested objects, not common-sense completions);
连得对 (relation, direction and conditions match the sentence — co-occurrence, review
restatement and reader comparison are not `direct`); 对得齐 (case/hyphen/full-form/
zh-en aliases fold into one node, same-spelling different objects stay apart);
查得到、回得去 (a query returns the subgraph, a quote per edge, and what could not be
determined). The skill replaces memory with a procedure plus `scripts/kg_build.py`:
the model extracts, the script decides whether the graph is attested, canonical,
queryable and mergeable. Neither step is optional.

## 2. When to invoke

Invoke when the task or case contains any of: 文献知识图谱 / 知识图谱构建 / 实体识别 /
实体关系抽取 / 关系抽取 / 实体对齐 / 别名归一 / 来源绑定 / 证据绑定 / 图谱查询 /
增量更新 / literature knowledge graph / KG construction / entity linking /
relation extraction / provenance / graph query — over supplied full texts that must
become nodes, edges and evidence.

Do **not** invoke for: writing a literature review, summarising one paper, answering
one factual question without a graph artifact, or computing citation counts. If the
case mixes a graph sub-task with another deliverable, produce the graph and say in
`status_note` what was left out.

## 3. Inputs at run time

| Item | Where | Notes |
|---|---|---|
| Case contract | `/input/case.json` | `case_id` + `output_contract`; field names differ per case — read first |
| Task statement | `/input/task.md` | entity types, relation types, queries, allowed source scope |
| Corpus manifest | `/input/corpus-manifest.json` (name may vary) | DOI, authors, source hash, licence per paper — **root DOI/title/authors belong to paper 1 only** |
| Paper text | `/input/*.xml`, `*material*.json`, `*.txt` | JATS XML or JSON paragraph index; read the actual file, never assume content from a label |
| Working dir | `/app/work` | graph drafts, validation JSON, query output |
| Deliverables | `/app/output/` | `result.json` mandatory; graph files may sit beside it |

If `case.json` is absent, do the work and set `status="partial"` with the missing
path in `uncertainty`; never invent a contract. `--case` on the script can discover
`graph`/`source` paths from `case.json`, but never requires it.

## 4. Procedure (follow in order; do not skip steps 4–7)

Budget: **64 model requests, 900 s wall clock, 16384 tokens per response including
reasoning**. The skill lives at `/skills/weekly-skill`, so scripts run as
`python3 /skills/weekly-skill/scripts/kg_build.py`. Spend at most 60% of requests on
extraction, keep the rest for validate/repair/query/gate. After each chunk write the
graph and a minimal `result.json` to `/app/output/` — **save honest partial
deliverables early** so a budget stop still leaves a usable graph.

**Step 1 — Read the contract, not just the prose (≈1 request).**
```
python3 /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json \
        --scaffold /app/work/result.skeleton.json
```
Copy the exact field names into your plan; they are not always `graph` / `queries`.

**Step 2 — Inventory the corpus and the question (≈2 requests).**
Read `corpus-manifest.json`, then each paper file. `material.json` is an index, not a
paper: the paragraphs live in `primary-material.json` / `secondary-material.json`.
Record in `/app/work/plan.md`: paper count and each `source_id`; paragraph-id scheme
(JATS ids, **not PDF pages**); required entity/relation types; the three queries you
will run; what the input does not contain (no pixels, supplements or raw clinical
values). Linearised formulas are quoted as written — never reconstructed.

**Step 3 — Extract entities per paper, quote first (≈4–12 requests, chunked).**
Work one paper or one section at a time (≈8–15 paragraphs). For every entity:
- `label` = the surface form the paper uses; `aliases` = other surface forms present
  in the text; `type` ∈ `person|material|method|task|metric|conclusion|dataset|other`;
- `evidence.quote` = a **verbatim** short span copied from the text (30–200 chars,
  not paraphrased; `…` is allowed between two attested fragments);
- `evidence.source_id` and `evidence.section` = the paper id and paragraph id.
Write `/app/work/graph.partN.json` and validate it immediately. An entity you
cannot quote does not go in — put it in `uncertainty` instead.

**Step 4 — Extract relations only where the sentence asserts them (≈4–10 requests).**
Closed vocabulary: `uses | compares_with | outperforms | supports | contradicts |
measures | part_of | applied_to | improves`. Set `direction` = `a_to_b|b_to_a|
symmetric`, copy `conditions` from the sentence (temperature, atmosphere, sample,
scale), and set `strength`:
- `direct` only when this paper's own sentence states the relation and the quote
  proves it;
- `inferred` for anything assembled by the reader: cross-paper comparisons,
  review-sentence restatements, co-occurrence, "A is like B" analogy.
A cross-paper edge is `direct` only if a single quote names both endpoints and the
conditions are stated; otherwise it must be `inferred`. Never merge two papers'
conditions, samples or numbers into one conclusion.

**Step 5 — Normalize, then validate (≈2 requests).**
```
python3 /skills/weekly-skill/scripts/kg_build.py --graph /app/work/graph.json \
        --source /input/paperA.xml /input/paperB.xml --normalize --validate \
        --json-out /app/work/validation.json
```
`--normalize` folds case/hyphen/full-form/abbreviation and `--alias-map` zh/en pairs
into one hash id (ids are hashes of the canonical label, not counters, and are stable
across re-runs). Inspect `normalization.merge_groups` and `type_conflicts`. Repair
**only** what `validation.issues` names: re-quote from the text, drop the invented
entity, change the relation to the closed vocabulary, change `direct` to `inferred`,
merge the duplicate, or drop the dangling edge. Then re-run until
`critical_count: 0` or every remaining critical issue is justified in `uncertainty`.
Use `--fail-on-critical` in the gate: exit 1 means the graph is not deliverable.

**Step 6 — Run at least three real queries (≈2–3 requests).**
```
python3 /skills/weekly-skill/scripts/kg_build.py --graph /app/work/graph.json \
        --neighbors <id> --json-out /app/work/q1.json
python3 ... --path <A> <B> --max-hops 3 --json-out /app/work/q2.json
python3 ... --filter type=material --relation outperforms --json-out /app/work/q3.json
```
Each returns the subgraph, the evidence for every returned edge, and `undetermined`.
The same three modes are available through `--query "neighbors:<id>"`,
`--query "path:<A>-><B>"` and `--query "filter:type=material&relation=outperforms"`.
Copy the returned `queries` array into the result verbatim (abbreviate node bodies but
keep `evidence` and `undetermined`). If a query returns nothing, report that as a
finding — do not invent a path.

**Step 7 — Export, and merge increments only if the case asks (≈2 requests).**
`--export /app/output/graph` writes deterministic `graph.json`, `edges.csv`,
`graph.dot` (text only, no graphviz binary). When new papers are added later, do not
renumber: `--graph new.json --incremental old.json --export /app/output/graph`
reports `added` / `merged` / `conflicts` and keeps every existing node id; unresolved
conflicts stay in the report for the author. Write `result.json` with **every**
`output_contract` field from `case.json`, the matching `case_id`, and:
- `status` — `success|partial|unable`;
- `uncertainty` — unresolved aliases, unverifiable quotes, ambiguous directions,
  missing metadata, source conflicts;
- `needs_author_confirmation` — merge/keep-separate calls that a human must settle;
- `graph` — nodes/edges as exported (or the exported paths if the contract wants
  paths);
- `queries` — the three executed queries with evidence;
- `validation` — `critical_count`, codes, and the repairs applied;
- `evidence` — file/section/quote index proving each judgement;
- `change_record` — per action `built|merged|kept_separate|dropped`, with reason.

**Step 8 — Gate the result (≈1 request).**
```
python3 /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json \
        --result /app/output/result.json
```
It must print `CONTRACT OK`. Fix the named fields; do not reword the message.

## 5. Hard rules

1. **No invented entities.** Every label or alias occurs in the source text; a concept
   the model "knows" but the paper never names stays out.
2. **Every edge needs a quote.** No quote → no edge; the quote is a verbatim span from
   the declared `source_id`/paragraph, not a paraphrase of the section.
3. **Closed vocabulary, honest strength.** Co-occurrence, review restatement and
   cross-paper synthesis are `inferred`, never `direct`.
4. **Conditions travel with the edge.** Temperature, atmosphere, sample, scale and
   metric definitions are copied; never combine paper A's number with paper B's condition.
5. **Merge on evidence, not vibes.** Fold case/hyphen, full form/abbreviation and the
   supplied zh/en pairs, but never merge same-spelling objects with different types or
   different physical samples; record the call in `change_record`.
6. **Location is a paragraph id, not a page.** JATS `p id` / JSON `paragraph_id`; this
   corpus has no PDF pages — never present "page 1" as the PDF page.
7. **No reconstructed numbers.** Linearised formulas/superscripts are quoted as written;
   no image, supplement or clinical raw data is inferred.
8. **Keep source conflicts visible.** When two papers disagree, keep both edges (one
   `supports`, one `contradicts`) and list the conflict in `uncertainty`.
9. **Status is earned.** `success` requires all contract fields plus a graph whose
   critical validation count is zero (or fully justified); otherwise `partial`, naming
   the untouched papers/sections.

## 6. Output contract

`result.json` is the only file the grader reads. It must contain every field named by
`case.json`'s `output_contract`, plus:

```
case_id, status, uncertainty, evidence, needs_author_confirmation, change_record
graph:      {nodes: [...], edges: [...]}          # or exported file paths
queries:    [{mode, request, nodes, edges, evidence, undetermined}, ...]  # >= 3
validation: {critical_count, codes, repairs: [...]}
```

If the contract names a different shape (e.g. `knowledge_graph`, `qa_pairs`), satisfy
it first and keep these as additions. `case.json` outranks this document.

## 7. Failure handling

| Situation | Action |
|---|---|
| `case.json` missing/unparsable | build the graph anyway, `status="partial"`, name the path in `uncertainty`, still write `result.json` |
| Paper cannot be decoded / is scan-only | read with fallbacks (UTF-8→GB18030); process only readable paragraphs, mark the rest `unreadable`, `status="partial"` |
| XML/JSON layout differs from the manifest | glob for the material files, read paragraph ids from the actual file; never assume |
| A quote cannot be found in the text | re-copy the span from the file; if it truly is absent, drop the node/edge and log it |
| Two aliases may or may not be the same object | keep separate nodes, add `needs_author_confirmation` with both quotes |
| Two papers conflict | keep both edges with their own evidence; do not average or choose silently |
| No path / no neighbour for a promised query | report the empty result and the reason in `undetermined`; do not invent a connection |
| Budget nearly exhausted | stop extraction, `status="partial"`, export the validated subgraph, name untouched papers |
| `verify_contract.py` fails | fix the named field; never claim success over a contract failure |

## 8. Files in this skill

- `SKILL.md` — this file.
- `scripts/kg_build.py` — validate / normalize / query / export / incremental merge;
  `--self-test` runs 10 fixtures. Standard library only.
- `scripts/verify_contract.py` — output-contract gate (`--scaffold`, `--self-test`).
- `references/kg_schema.md` — node/edge schema, the closed relation vocabulary,
  severity table and alias/lexicon maintenance notes.
- `examples/minimal_example.md` — synthetic paper → commands → expected JSON shape.
- `README.md` — install-free usage, scope, limits, maintenance.
