# BUCT P1 — reading-challenge skills

Harbor-format skills built for the Bohrium × BUCT joint contest (P1), reading track.
Each directory is a self-contained skill: the platform installs it at
`/skills/weekly-skill` and runs the official agent on its own three fixed cases.

| Challenge | Topic | Skill | Directory |
|---|---|---|---|
| `product-arena-08-3027d350` | 阅读01 文献文档解析 (PDF layout parsing) | `pdf-layout-evidence-reader` | [submissions/product-arena-08-3027d350](submissions/product-arena-08-3027d350) |
| `product-arena-01-5a9928c1` | 阅读03 文献翻译 (term-locked translation) | `sci-translation-term-lock` | [submissions/product-arena-01-5a9928c1](submissions/product-arena-01-5a9928c1) |
| `product-arena-06-6d8cf72b` | 阅读10 文献总结与结构化笔记 | `structure-anchored-reading-notes` | [submissions/product-arena-06-6d8cf72b](submissions/product-arena-06-6d8cf72b) |
| `product-arena-09-0e8befd4` | 阅读14 Nanopublication | `nanopub-assertion-builder` | [submissions/product-arena-09-0e8befd4](submissions/product-arena-09-0e8befd4) |
| `product-arena-10-760d1a0b` | 阅读15 文献知识图谱构建 | `literature-knowledge-graph-evidence-builder` | [submissions/product-arena-10-760d1a0b](submissions/product-arena-10-760d1a0b) |

## What is in each directory

```
SKILL.md                     # YAML frontmatter (name, description) + the procedure the agent follows
scripts/<domain_tool>.py     # deterministic checker / parser for the domain (Python 3.8+, stdlib only)
scripts/verify_contract.py   # shared gate: case_id + every output_contract field of /input/case.json
README.md                    # architecture, dependencies, scope and limits, maintenance
examples/minimal_example.md  # synthetic input -> commands -> output shape (illustrative only)
references/<notes>.md        # the domain's rule list / checklist / schema
GITHUB_URL.txt               # this directory's public URL, then the SKILL.md path
```

## Design in one paragraph

Every skill in this set is built on the same three-part shape: a **procedure** that
spends the run's 64-request budget in a fixed order (read the output contract first,
plan, produce the artifact in budget-sized chunks, verify, repair only what the
verifier flagged, gate the deliverable), a **deterministic domain checker** whose
findings the model cannot talk itself out of, and a **contract gate**
(`verify_contract.py`) that refuses to let a run finish with a missing field or a
mismatched `case_id`. The domain checkers cover, respectively: PDF container parsing
with column reading order and page anchors; terminology locking plus protected-element
preservation in translation; section-tree and evidence-anchor verification for
reading notes; assertion atomicity and evidence binding for nanopublications; and
entity/relation/alias validation with evidence-bound edges for knowledge graphs.

## Dependencies

None beyond the Python standard library (3.8+). The PDF reader probes optional
accelerators (`pdftotext`, `pypdf`, `pdfminer`, `fitz`) and falls back to its own
PDF parser when none is present, so every script runs offline in the evaluation
container unchanged.

## Verification

Each script ships a `--self-test` with positive fixtures and anti-false-positive
fixtures; `verify_contract.py` has its own. Run any of them directly:

```bash
python3 submissions/product-arena-08-3027d350/scripts/pdf_layout.py --self-test
python3 submissions/product-arena-08-3027d350/scripts/verify_contract.py --self-test
```

No prepared answers are included: the contest's cases are supplied by the platform,
and these skills only carry procedure, checks and rules.
