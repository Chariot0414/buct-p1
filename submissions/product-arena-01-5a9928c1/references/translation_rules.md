# Translation preserve/repair rules (zh ↔ en scientific literature)

Use this as a checklist while translating, and as the reviewer's key when reading
`check.md`. Each rule names the flag `scripts/term_bilingual.py --check` raises, so a
flagged unit points at exactly one rule.

## 1. Term lock — `term_inconsistent`, `term_missing`, `term_not_rendered`

The locked rendering is used **everywhere** the source term appears, including title,
abstract, body, captions, table headers and conclusion.

| source | locked | drifted renderings that get flagged |
|---|---|---|
| 细胞凋亡 | apoptosis | 凋亡 / 程序性死亡 / programmed cell death |
| 扫描电镜 | scanning electron microscopy | SEM 显微镜 / electron microscope |
| oxidative stress | 氧化应激 | 氧化压力 / 氧化胁迫 |
| significantly | 显著 | 明显 / 大幅 (unless locked as a variant) |

- Title vs body drift is the most common failure: the title is translated first and
  never re-read. Re-check the title with the final table before delivering.
- A locked term that is a substring of another (`凋亡` inside `细胞凋亡`) will match
  everywhere; lock the longest form and give the short form its own entry only when
  the source treats it as a distinct concept.
- No rendering the material does not support. If only the source term exists, mark
  `"target": null, "status": "needs_author_confirmation"` and keep the source form in
  the target.
- `variants` = additional accepted renderings (e.g. first-use full form); `rejected` =
  renderings that must never appear.

## 2. Numbers and units — `number_lost`, `unit_lost`, `number_added`

| source | keep | not acceptable |
|---|---|---|
| 12.5 mg/mL | 12.5 mg/mL (or 12.5 mg·mL⁻¹) | 12.5 / a low concentration / 12.5 mg |
| pH 7.4 | pH 7.4 | neutral pH / pH 7 |
| n = 24 | n = 24 | 24 samples (drops the design) |
| 3.1% → 18.7% | 3.1% → 18.7% | 3% → 19% / a threefold rise |
| 3 h | 3 h or 3 小时 | 3 days / several hours |
| 500 K | 500 K | 500 °C / high temperature |

- Unit words may be translated (`h` → 小时, `d` → 天, `fold` → 倍); SI symbols may not
  (`mg`, `mL`, `mM`, `kDa`, `°C`, `%`, `eV`).
- Never convert a measurement into a qualitative phrase. "increased about 3-fold" is
  a claim, "increased markedly" is a different claim.
- Range dashes, ± and `<`/`>` are part of the value: `0.5–1.0 mM`, `37 ± 0.5 °C`,
  `> 90%` survive intact.

## 3. Negation — `negation_lost`, `negation_added`

| source | target | verdict |
|---|---|---|
| does not inhibit COX-2 | 不抑制 COX-2 / inhibits COX-2 | ok / **flip** |
| no significant difference | 无显著差异 / 差异显著 | ok / **flip** |
| failed to detect | 未检测到 / 检测到 | ok / **flip** |
| not only A but also B | 不仅 A 而且 B | ok (the 不 is not a negation) |

Ambiguous compounds (不同, 不仅, 无菌, 无机, 无定形) are masked by the checker so they
are not reported as lost negations. If you translate 无菌 as "sterile", that is
correct and is not a negation to preserve.

## 4. Hedges and claim strength — `hedge_lost`, `hedge_strengthened`, `hedge_softened`, `hedge_added`

| source | keeps its strength | overstates |
|---|---|---|
| may / might / could | 可能 / 或许 / 可 | 证明 / 表明 |
| suggest | 提示 / 表明 | 证实 / demonstrate |
| 约 / approximately | about / roughly | exactly |
| 多数 / most | 大多数 / most | all |
| 显著 / significantly | 显著 / significantly | (dropping it weakens the claim) |
| 证明 / demonstrate | 证明 / demonstrate | (must not appear without a source claim) |

A hedge is a scientific commitment, not a stylistic softener. When a sentence cannot be
translated without moving a hedge, keep the hedge and log the unit in
`needs_author_confirmation`.

## 5. Citations — `citation_lost`, `citation_added`, `citation_reordered`

`[12]`, `[3–5]`, `(Smith et al., 2020)`, `（Zhang，2019）`, `\cite{key}`, `doi:10.…`
stay on the claim they support, with the same numbering. Never renumber to the target
document's style, never merge `[12][13]` into `[12,13]` unless the style requires it
and you record the change, never drop a citation because the sentence was restructured.

## 6. Figure / table / equation pointers — `pointer_lost`

| source | target | verdict |
|---|---|---|
| 图 2a | Fig. 2a | ok (same number) |
| 图 2a | 图 2 | **lost the panel** |
| 式(5) | Eq. (5) | ok |
| 表 1 | Table 1 | ok |
| 附录 A | Appendix A | ok |

Captions are in scope: a translated caption without its figure number, or a table
header row dropped, is `missing_translation` / `pointer_lost`.

## 7. Inline math and LaTeX — `math_changed`, `command_changed`

`$p<0.05$`, `$k_{cat}/K_M$`, `$\mathrm{IC}_{50}$`, `\alpha`, `\cite{...}`, `\ref{...}`
are copied byte-identically. Adding a space inside `$...$`, converting `_` to a
subscript character, or "simplifying" `\mathrm{}` is a change to the formula.

## 8. Paragraph/sentence coverage — `missing_translation`, `extra_target`

- Every source unit has exactly one target unit with the same id; ids are never
  renumbered, merged, split or reordered.
- One source sentence → one target sentence. If the target needs two sentences, split
  the source unit first (and say so) rather than emitting an unpaired unit.
- A duplicated paragraph is `extra_target`; a translator's note in `[...]` is
  acceptable but should be listed in `uncertainty`.
- Captions, table headers, footnotes and the references list are units too.

## 9. Repair order (cheapest first)

1. `missing_translation` / `extra_target` — fix the id map before touching wording.
2. `unit_lost` / `number_lost` / `citation_lost` / `pointer_lost` / `math_changed` —
   mechanical restore from the source; no rewording of the sentence.
3. `negation_*` / `hedge_*` — restore the source's commitment.
4. `term_inconsistent` / `term_not_rendered` — replace with the locked rendering, then
   re-run; do not re-translate the whole paragraph.
5. Anything that needs a scientific decision → `needs_author_confirmation`, keep the
   source wording, and say why.
