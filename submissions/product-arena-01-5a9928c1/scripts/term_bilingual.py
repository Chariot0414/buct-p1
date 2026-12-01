#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""term_bilingual.py -- term lock, paragraph coverage and protected-element audit
for scientific ZH<->EN translation.

Two failures survive every "reads fluently" translation and are invisible when you
re-read the target alone: term drift (one term, three renderings across title /
abstract / body / caption / conclusion) and silent loss (a number, unit, negation,
hedge, citation marker, figure pointer or formula that disappears or flips).

This tool never translates. It proposes the candidate terms a table must pin down,
gives every paragraph/sentence a stable id and reports the units with no
counterpart, and audits a finished pair against the locked table and protected
elements, per unit, with the source quote as evidence.

Modes: --extract | --align | --check | --glossary-out PATH
Usage:
  python3 term_bilingual.py --source src.md --extract --json-out terms.json
  python3 term_bilingual.py --source src.md --target tgt.md --align --json-out align.json
  python3 term_bilingual.py --source src.md --target tgt.md --terms terms.json \\
          --check --json-out check.json --md-out check.md --fail-on-critical
  python3 term_bilingual.py --terms terms.json --glossary-out glossary.json
  python3 term_bilingual.py --self-test

Exit codes: 0 report produced (flags are data, not failures); 1 a critical flag
exists and --fail-on-critical was passed; 2 unreadable input / usage error.
Python 3.8+ standard library only, no network, deterministic output. Decodes UTF-8 /
UTF-8-BOM / GB18030 and accepts Markdown, plain text and LaTeX-flavoured text.
"""

import argparse
import difflib
import json
import os
import re
import sys

# --------------------------------------------------------------------- lexicons
NEG_STRONG = ["not detected", "did not", "does not", "do not", "was not", "were not", "not",
              "no", "never", "none", "neither", "nor", "without", "cannot", "failed to",
              "unchanged", "unaffected", "unaltered", "undetectable", "insignificant",
              "non-significant", "unclear", "unknown", "unable",
              "未检测到", "并未", "未见", "尚未", "不存在", "没有", "无法", "不能", "未", "无"]
NEG_WEAK = ["不", "非", "lack", "lacks", "absent", "absence", "free of", "rather than"]
# compounds whose negating morpheme is lexicalised away: masking them stops 不同/无菌/无机
# from being reported as a negation the target "lost".
NEG_SKIP = ["不同", "不但", "不仅", "不断", "不久", "不少", "不足", "不可避免", "不锈钢",
            "无机", "无菌", "无水", "无定形", "无序", "无铅", "无线"]
HEDGE_B1 = ["可能", "或许", "也许", "似乎", "提示", "倾向于", "推测", "约", "大约", "左右",
            "在一定程度上", "部分", "或可", "可", "may", "might", "could", "can", "possibly",
            "perhaps", "presumably", "appear to", "appears to", "seem to", "seems to",
            "suggest", "suggests", "suggesting", "approximately", "roughly", "about", "up to",
            "somewhat", "tend to", "tends to"]
HEDGE_B2 = ["通常", "往往", "一般", "多数", "大多数", "常常", "主要", "表明", "符合", "typically",
            "generally", "often", "commonly", "largely", "mostly", "usually", "indicate",
            "indicates", "consistent with", "relatively"]
HEDGE_B3 = ["证明", "证实", "确证", "无疑", "必然", "显然", "毫无疑问", "完全", "所有",
            "总是", "一定", "显著", "明显", "大幅", "急剧", "prove", "proves", "proven",
            "demonstrate", "demonstrates", "confirm", "confirms", "establish", "establishes",
            "must", "always", "never", "clearly", "obviously", "certainly", "definitively",
            "significantly", "significant", "markedly", "notably", "substantially", "all of",
            "every"]
# bare modal 可/can/could do not trigger the "hedge dropped" verdict: "can be seen in
# Fig. 3" -> "见图 3" is not a lost hedge.
HEDGE_STRICT = set(HEDGE_B2 + HEDGE_B3 + [w for w in HEDGE_B1 if w not in ("可", "can", "could")])
CITE_PATS = [re.compile(r"\[\s*\d+(?:\s*[-–—,，]\s*\d+)*\s*\]"),
             re.compile(r"[\(（]\s*[A-Z][A-Za-z'’\-]+(?:\s+et\s+al\.?)?[^)）]{0,30}?\d{4}[a-z]?\s*[\)）]"),
             re.compile(r"\\cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{[^}]*\}"),
             re.compile(r"\bdoi:\s*10\.\d{4,9}/[^\s,;)]+", re.I)]
MATH = re.compile(r"\$\$.+?\$\$|\$[^$\n]+?\$|\\\[.+?\\\]|\\\(.+?\\\)", re.S)
CMD = re.compile(r"\\[A-Za-z]{2,}\*?(?:\s*\[[^\]]*\])*(?:\s*\{[^{}]*\})*")
POINTER = re.compile(
    r"(Fig(?:ure)?s?|Tables?|Tabs?|Eqs?|Equations?|Sections?|Secs?|Append(?:ix|ices)|图|表|式"
    r"|公式|附录)\s*[.．:：]?\s*[（(]?\s*([A-Z]?\d+[a-z]?|[A-Z](?![A-Za-z]))\s*[)）]?", re.I)
PTR_KIND = {"fig": "fig", "figs": "fig", "figure": "fig", "figures": "fig", "图": "fig",
            "table": "tab", "tables": "tab", "tab": "tab", "tabs": "tab", "表": "tab",
            "eq": "eq", "eqs": "eq", "equation": "eq", "equations": "eq", "式": "eq",
            "公式": "eq", "section": "sec", "sections": "sec", "sec": "sec", "secs": "sec",
            "appendix": "app", "appendices": "app", "附录": "app"}
NUM = re.compile(r"(?<![\w.\-])[-+−]?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?")
SUPERSCRIPTS = re.compile(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]+")
UNIT_TOKENS = ["mmol/l", "mol/l", "μmol/l", "µmol/l", "mg/ml", "μg/ml", "µg/ml", "mg/kg",
               "g/l", "mg/dl", "ng/ml", "pg/ml", "miu/ml", "cells/ml", "kj/mol", "kcal/mol",
               "g/mol", "ml/min", "l/min", "mmhg", "rpm", "kda", "wt%", "at%", "vol%", "v/v",
               "w/w", "m/z", "ppm", "ppb", "μg", "µg", "ng", "pg", "mg", "kg", "ml", "μl",
               "µl", "nm", "μm", "µm", "mm", "cm", "km", "ms", "min", "mol", "mmol", "μmol",
               "µmol", "nmol", "pmol", "kpa", "mpa", "gpa", "kev", "mev", "ev", "gy", "khz",
               "mhz", "ghz", "hz", "kcal", "kj", "kv", "mv", "ma", "pa", "bar", "atm", "da",
               "od", "au", "fold", "℃", "°c", "°", "%", "‰", "l", "g", "m", "s", "h", "d",
               "k", "w", "v", "a", "j", "t"]
UNIT_EQUIV = {"h": ["小时", "hour", "hours", "hr", "hrs"], "hour": ["h", "小时"],
              "hours": ["h", "小时"], "min": ["分钟", "minute", "minutes", "mins"],
              "s": ["秒", "second", "seconds", "sec"], "d": ["天", "day", "days"],
              "day": ["d", "天"], "days": ["d", "天"], "fold": ["倍"], "%": ["百分比"],
              "wt%": ["质量分数"], "at%": ["原子分数"], "rpm": ["转/分"], "od": ["光密度"],
              "au": ["任意单位"], "v/v": ["体积比"], "w/w": ["质量比"]}
ABBR_USE = re.compile(r"[\(（]\s*([A-Z][A-Za-z0-9\-]{1,11})\s*[\)）]")
MULTIWORD = re.compile(r"\b([A-Za-z][A-Za-z\-]{2,}(?:\s+[A-Za-z\-]{2,}){1,3})\b")
CAP_NOUN = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Za-z0-9\-]{1,11})(?![A-Za-z0-9])")
STOP = {"the", "and", "for", "with", "that", "this", "from", "were", "was", "are", "our",
        "their", "which", "these", "those", "such", "than", "then", "also", "have", "has",
        "had", "not", "but", "can", "may", "using", "used", "use", "study", "paper", "results",
        "result", "method", "methods", "we", "it", "in", "of", "to", "a", "an", "on", "by",
        "as", "is", "be", "at", "or", "figure", "table", "fig", "eq", "section"}
LEAD_FILLER = {"used", "using", "use", "called", "termed", "denoted", "referred", "as"}
ABBR_KEEP = {"AI", "ML", "NLP", "DNA", "RNA", "PDF", "URL", "API", "GPU", "CPU", "HTTP",
             "JSON", "XML", "HTML", "IEEE", "ACM", "SI", "US", "UK", "EU", "CN", "DOI", "OK",
             "II", "III", "IV", "I", "A", "B", "C", "D", "E"}
ABBREV_TAIL = {"al", "e.g", "i.e", "fig", "figs", "eq", "eqs", "ref", "refs", "no", "vs", "cf",
               "dr", "prof", "approx", "resp", "sec", "tab", "vol", "pp", "etc", "min", "max",
               "ca", "suppl", "st"}


# ------------------------------------------------------------------- reading/io
def read_text(path):
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                text = fh.read()
        except UnicodeDecodeError:
            continue
        except FileNotFoundError:
            sys.stderr.write("term_bilingual: not found: %s\n" % path)
            raise SystemExit(2)
        except OSError as exc:
            sys.stderr.write("term_bilingual: cannot read %s (%s)\n" % (path, exc))
            raise SystemExit(2)
        sample = text[:4000]
        if sample and sum(1 for ch in sample
                          if ord(ch) < 32 and ch not in "\n\r\t") > 0.05 * len(sample):
            sys.stderr.write("term_bilingual: %s looks binary -- extract its text first "
                             "(pdftotext/OCR); results below are unreliable\n" % path)
        return text
    sys.stderr.write("term_bilingual: cannot decode %s as text\n" % path)
    raise SystemExit(2)


def _clip(text, n=200):
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= n else text[:n] + "…"


def _write(path, text):
    parent = os.path.dirname(os.path.abspath(path))
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _write_json(path, obj):
    _write(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def mask(text, pats):
    for pat in pats:
        text = pat.sub(lambda m: " " * len(m.group(0)), text)
    return text


def mask_protected(text):
    return mask(text, [MATH, CMD] + CITE_PATS + [POINTER])


def find_words(text, words):
    hits, low = [], text.lower()
    for w in words:
        if w.isascii():
            if re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(w), low):
                hits.append(w)
        elif w in text:
            hits.append(w)
    return hits


# ------------------------------------------------------------------- unit split
def _blocks(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    out, buf, fence = [], [], None
    for line in text.split("\n"):
        s = line.strip()
        if s.startswith("```") or s.startswith("~~~"):
            if fence is None:
                if buf:
                    out.append(("text", "\n".join(buf)))
                    del buf[:]
                fence, buf = s[:3], [line]
            else:
                buf.append(line)
                out.append(("code", "\n".join(buf)))
                del buf[:]
                fence = None
        elif fence or s:
            buf.append(line)
        elif buf:
            out.append(("text", "\n".join(buf)))
            del buf[:]
    if buf:
        out.append(("code" if fence else "text", "\n".join(buf)))
    return out


def _classify(kind, block):
    if kind == "code":
        return [("code", block)]
    lines = [l for l in block.split("\n") if l.strip()]
    head = lines[0].strip()
    if head.startswith("#"):
        return [("heading", block.strip())]
    if all(l.strip().startswith("|") for l in lines):
        return [("table_row", l.strip()) for l in lines]
    if re.match(r"^\s*(?:\$\$|\\\[|\\begin\{)", head):
        return [("math", block.strip())]
    if len(lines) > 1 and all(re.match(r"^\s*(?:[-*+]|\d+[.)]|>)\s+", l) for l in lines):
        return [("list_item", l.strip()) for l in lines]
    return [("text", block.strip())]


def split_sentences(block):
    """Sentence split that survives Chinese punctuation, decimals, identifiers and
    Figure/et al. style abbreviations. Never splits inside a code span."""
    out, buf = [], ""
    for i, ch in enumerate(block):
        buf += ch
        if ch in "。！？；!?;":
            out.append(buf.strip())
            buf = ""
        elif ch == ".":
            nxt = block[i + 1] if i + 1 < len(block) else ""
            m = re.search(r"([A-Za-z][A-Za-z.]*)$", buf[:-1])
            word = m.group(1).lower().rstrip(".") if m else ""
            if nxt in ("", " ", "\n", "\t") and not (word in ABBREV_TAIL or
                                                     (len(word) == 1 and word.isalpha())):
                out.append(buf.strip())
                buf = ""
    if buf.strip():
        out.append(buf.strip())
    return [s for s in out if s.strip()]


def split_units(text):
    """Stable ids P03-S2. Headings, table rows, display math and fenced code are
    single units (no sentence splitting); text and list items are sentence-split."""
    units, pid = [], 0
    for kind, block in _blocks(text or ""):
        for bkind, btext in _classify(kind, block):
            pid += 1
            sents = split_sentences(btext) if bkind in ("text", "list_item") else [btext]
            for i, sent in enumerate(sents or [btext], 1):
                units.append({"id": "P%02d-S%d" % (pid, i), "kind": bkind,
                              "text": sent.strip()})
    return units


# ------------------------------------------------------- protected elements
def quantities_in(text):
    """(number, unit) pairs; units come from a curated list so that "3 samples"
    does not invent a unit "samples". Exponents are stripped from both sides first,
    so 5x10^4 and 5x10⁴ compare equal."""
    text = re.sub(r"\^\s*[-+]?\d+", "", SUPERSCRIPTS.sub("", text))
    out, toks = [], sorted(UNIT_TOKENS, key=len, reverse=True)
    for m in NUM.finditer(text):
        rest = text[m.end():m.end() + 12].lstrip()
        unit = None
        for tok in toks:
            if rest.lower().startswith(tok) and not re.match(r"[A-Za-z0-9]",
                                                            rest[len(tok):len(tok) + 1] or " "):
                unit = rest[:len(tok)]
                break
        out.append((m.group(0), unit))
    return out


def canon_num(tok):
    try:
        return "%.10g" % float(tok.replace(",", "").replace("−", "-"))
    except ValueError:
        return tok


def _norm_unit(s):
    s = s.lower().replace("µ", "μ").replace("·", "").replace("⋅", "").replace("*", "")
    s = s.replace("⁻¹", "-1").replace("^", "").replace("／", "/").replace("−", "-")
    s = re.sub(r"\s+", "", s).replace("℃", "°c")
    return re.sub(r"/([a-zμ]+)", r"\1-1", s)


def unit_present(unit, text):
    """Symbol, normalized or translated form: mg/mL == mg·mL−1, h == 小时, % == %."""
    if not unit:
        return True
    if not unit[0].isalpha():                      # % ‰ ° ℃ need no word boundary
        if unit in text or unit.lower() in text.lower():
            return True
    elif re.search(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(unit), text, re.I):
        return True
    nu, nt = _norm_unit(unit), _norm_unit(text)
    if len(nu) >= 2 and nu in nt:
        return True
    for alt in UNIT_EQUIV.get(unit.lower(), ()):
        if alt.isascii():
            if re.search(r"(?<![a-z])%s(?![a-z])" % re.escape(alt), nt):
                return True
        elif alt in text:
            return True
    return False


def citations_in(text):
    return [re.sub(r"\s+", " ", m.group(0)).strip()
            for pat in CITE_PATS for m in pat.finditer(text)]


def pointers_in(text):
    return ["%s:%s" % (PTR_KIND.get(m.group(1).lower(), m.group(1).lower()), m.group(2).lower())
            for m in POINTER.finditer(text)]


def math_in(text):
    return [m.group(0) for m in MATH.finditer(text)]


def cmds_in(text):
    return [m.group(0) for m in CMD.finditer(mask(text, [MATH]))]


def negations_in(text):
    masked = text
    for comp in NEG_SKIP:
        if comp in masked:
            masked = masked.replace(comp, "\u3000" * len(comp))
    return find_words(masked, NEG_STRONG), find_words(masked, NEG_WEAK)


def hedge_band(text):
    for band, words in ((3, HEDGE_B3), (2, HEDGE_B2), (1, HEDGE_B1)):
        hits = find_words(text, words)
        if hits:
            return band, hits
    return 0, []


def term_match(text, term):
    if not text or not term:
        return False
    if term.isascii():
        words = [w for w in re.split(r"[\s\-‑_]+", term) if w]
        pat = (r"(?<![A-Za-z0-9])" + r"[\s\-‑]*".join(re.escape(w) for w in words)
               + r"(?![A-Za-z0-9])")
        return re.search(pat, text, re.I) is not None
    return term in text


def target_present(text, entry):
    cands = [entry.get("target")] + list(entry.get("variants") or [])
    for term in cands:
        if not term:
            continue
        if term.isascii():
            if re.search(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(term), text, re.I):
                return True
        elif term in text:
            return True
    return False


# ------------------------------------------------------------------- extraction
def extract_terms(text):
    """Candidate terms only: no rendering is proposed, the agent must decide."""
    cands, spans = {}, []
    body = mask(text, [MATH])

    def add(term, kind, ctx, weight=1):
        term = re.sub(r"\s+", " ", term or "").strip(" .,;:()（）[]")
        if len(term) < 2:
            return
        e = cands.setdefault(term.lower() if term.isascii() else term,
                             {"term": term, "count": 0, "contexts": [], "kinds": set()})
        e["kinds"].add(kind)
        e["count"] += weight
        if len(e["contexts"]) < 2:
            e["contexts"].append(_clip(ctx, 120))

    for m in MULTIWORD.finditer(body):                      # repeated Latin phrases
        words = m.group(1).split()
        if words[0].lower() in STOP or words[-1].lower() in STOP:
            continue
        add(m.group(1), "latin_phrase", body[max(0, m.start() - 40):m.end() + 40])
        spans.append((m.start(1), m.end(1)))
    for m in ABBR_USE.finditer(body):                       # "full form (ABBR)"
        before, full = body[max(0, m.start() - 70):m.start()], None
        zh = re.search(r"([\u4e00-\u9fff]{2,20})\s*[（(]?\s*$", before)
        if zh:
            full = zh.group(1)
        else:
            en = re.search(r"([A-Za-z][A-Za-z0-9\-]*(?:\s+[A-Za-z0-9\-]+){0,5})\s*[（(]?\s*$",
                           before)
            if en:
                words = en.group(1).split()
                while words and (words[0].lower() in STOP or words[0].lower() in LEAD_FILLER):
                    words.pop(0)
                full = " ".join(words) or None
        ctx = body[max(0, m.start() - 40):m.end() + 40]
        if full:
            add(full, "abbreviation_full_form", ctx)
        add(m.group(1), "abbreviation", ctx)
        spans.append((m.start(1), m.end(1)))
    for m in CAP_NOUN.finditer(body):                       # capitalised domain nouns
        if m.group(1) in ABBR_KEEP:
            continue
        add(m.group(1), "capitalised_noun", body[max(0, m.start() - 40):m.end() + 40])
        spans.append((m.start(1), m.end(1)))
    for a, b in sorted(set(spans)):                         # zh terms beside a Latin one
        before = re.search(r"([\u4e00-\u9fff]{2,12})\s*[（(]?\s*$", body[max(0, a - 14):a])
        after = re.match(r"\s*[（(]\s*([\u4e00-\u9fff]{2,12})\s*[)）]", body[b:b + 20])
        for hit in (before, after):
            if hit:
                add(hit.group(1), "zh_adjacent", body[max(0, a - 40):b + 40])
    for term, count in _repeated_zh(body):                  # repeated zh n-grams
        pos = body.find(term)
        add(term, "zh_repeated", body[max(0, pos - 40):pos + len(term) + 40], weight=count)
    rows = sorted(cands.values(), key=lambda e: (-e["count"], e["term"]))
    for r in rows:
        r["kind"] = "+".join(sorted(r.pop("kinds")))
    return {"tool": "term_bilingual.py", "mode": "extract", "source_chars": len(text or ""),
            "count": len(rows), "candidates": rows,
            "notes": ["candidates only -- no translation is proposed",
                      "confirm each term against the source before locking it",
                      "terms the material does not pin down stay needs_author_confirmation"]}


ZH_STOP = set("的了和与及在是对被由为以从等该其此这那有种性化度率量中上下内外的并或而且但若则"
              "所应可即如若因故将已未不很更最再又还也都就才只把给对向自于起过使能会要")
ZH_GENERIC = set("结果 方法 讨论 引言 结论 显著 明显 增加 降低 升高 减少 处理 检测 分析 研究".
                 split()) | {"数据", "水平", "表达", "细胞", "蛋白", "组织", "样品", "样本",
                             "时间", "浓度", "温度", "作用", "影响", "实验", "意义", "差异"}


def _repeated_zh(text, max_len=6, limit=12, cap=40000):
    """Repeated Chinese n-grams (2..6 chars), keeping the longest maximal ones."""
    counts = {}
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text[:cap]):
        for n in range(2, min(max_len, len(run)) + 1):
            for i in range(len(run) - n + 1):
                g = run[i:i + n]
                counts[g] = counts.get(g, 0) + 1
    picked = []
    for g, c in sorted(((g, c) for g, c in counts.items() if c >= 2),
                       key=lambda kv: (-kv[1], -len(kv[0]), kv[0])):
        if g[0] in ZH_STOP or g[-1] in ZH_STOP or g in ZH_GENERIC:
            continue
        if any(g != s and g in s and c <= sc for s, sc in picked):
            continue
        picked.append((g, c))
        if len(picked) >= limit:
            break
    return picked


# -------------------------------------------------------------------- alignment
def unit_signature(unit):
    text = unit["text"]
    sig = ["n:" + canon_num(n) for n, _ in quantities_in(mask_protected(text))]
    sig += ["c:" + c.lower().replace(" ", "") for c in citations_in(text)]
    sig += ["p:" + p for p in pointers_in(text)] + ["m:" + s for s in math_in(text)]
    return tuple(sorted(sig))


def align_units(src, tgt):
    """Index pairing when the counts agree; otherwise anchor on protected-element
    signatures with difflib.SequenceMatcher, then pair remnants in order."""
    if len(src) == len(tgt):
        return [(i, i) for i in range(len(src))], "index"
    sm = difflib.SequenceMatcher(a=[unit_signature(u) for u in src],
                                 b=[unit_signature(u) for u in tgt], autojunk=False)
    pairs = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            pairs += [(i1 + k, j1 + k) for k in range(i2 - i1)]
        elif tag == "delete":
            pairs += [(k, None) for k in range(i1, i2)]
        elif tag == "insert":
            pairs += [(None, k) for k in range(j1, j2)]
        else:
            n = min(i2 - i1, j2 - j1)
            pairs += [(i1 + k, j1 + k) for k in range(n)]
            pairs += [(k, None) for k in range(i1 + n, i2)]
            pairs += [(None, k) for k in range(j1 + n, j2)]
    return pairs, "sequence"


def align_report(source, target):
    src, tgt = split_units(source), split_units(target)
    pairs, method = align_units(src, tgt)
    rows = []
    for si, ti in pairs:
        s, t = (src[si] if si is not None else None), (tgt[ti] if ti is not None else None)
        rows.append({"source_id": s["id"] if s else None,
                     "target_id": t["id"] if t else None,
                     "source": _clip(s["text"]) if s else "",
                     "target": _clip(t["text"]) if t else ""})
    missing = [r for r in rows if r["source_id"] and not r["target_id"]]
    extra = [r for r in rows if r["target_id"] and not r["source_id"]]
    return {"tool": "term_bilingual.py", "mode": "align", "method": method,
            "source_units": len(src), "target_units": len(tgt), "pairs": rows,
            "missing_translation": [{"source_id": r["source_id"], "quote": r["source"]}
                                    for r in missing],
            "extra_target": [{"target_id": r["target_id"], "quote": r["target"]}
                             for r in extra],
            "summary": {"paired": len(rows) - len(missing) - len(extra),
                        "missing": len(missing), "extra": len(extra)}}


# ------------------------------------------------------------------------ check
def check_report(source, target, terms):
    src, tgt = split_units(source), split_units(target)
    pairs, method = align_units(src, tgt)
    src_by_id = {u["id"]: u["text"] for u in src}
    tgt_by_id = {u["id"]: u["text"] for u in tgt}
    kind_by_id = {u["id"]: u["kind"] for u in src}
    pair_of, units = {}, []
    for si, ti in pairs:
        s = src[si] if si is not None else None
        t = tgt[ti] if ti is not None else None
        sid, tid = (s["id"] if s else None), (t["id"] if t else None)
        if sid and tid:
            pair_of[sid] = tid
        rec = {"source_id": sid, "target_id": tid, "source": _clip(s["text"]) if s else "",
               "target": _clip(t["text"]) if t else "", "flags": []}
        units.append(rec)
        seen = set()

        def add(kind, severity, detail):
            if (kind, detail) in seen:
                return
            seen.add((kind, detail))
            rec["flags"].append({"flag": kind, "severity": severity,
                                 "evidence": {"source_unit": sid, "target_unit": tid,
                                              "quote": _clip((s or t)["text"], 140),
                                              "detail": detail}})
        if s is None:
            add("extra_target", "critical" if len(t["text"].strip()) >= 40 else "warning",
                "target unit has no source counterpart (added, duplicated or mis-split)")
        elif t is None:
            add("missing_translation", "critical",
                "source unit has no target counterpart (dropped, merged or untranslated)")
        elif s["kind"] == "code":
            continue  # fenced code is excluded from sentence splitting and checks
        else:
            smask, tmask = mask_protected(s["text"]), mask_protected(t["text"])
            tq = quantities_in(tmask)
            tnums = {canon_num(n) for n, _ in tq}
            for num, unit in quantities_in(smask):
                if canon_num(num) not in tnums:
                    add("number_lost", "critical", "number %s missing from target unit" % num)
                elif unit and not unit_present(unit, tmask):
                    add("unit_lost", "critical", "unit %r missing from target unit" % unit)
            snums = {canon_num(n) for n, _ in quantities_in(smask)}
            for num, _u in tq:
                if canon_num(num) not in snums:
                    add("number_added", "warning", "target number %s has no source number" % num)
            sc, tc = citations_in(s["text"]), citations_in(t["text"])
            low = lambda xs: [x.lower().replace(" ", "") for x in xs]
            lost = [c for c in sc if c.lower().replace(" ", "") not in low(tc)]
            added = [c for c in tc if c.lower().replace(" ", "") not in low(sc)]
            if lost:
                add("citation_lost", "critical", "citation marker lost: %s" % ", ".join(lost[:4]))
            if added:
                add("citation_added", "warning", "citation marker added: %s" % ", ".join(added[:4]))
            if not lost and not added and sc and sc != tc:
                add("citation_reordered", "warning", "same citations, different order")
            lostp = [p for p in pointers_in(s["text"]) if p not in pointers_in(t["text"])]
            if lostp:
                add("pointer_lost", "critical",
                    "figure/table/equation pointer lost: %s" % ", ".join(sorted(set(lostp))))
            for seg in math_in(s["text"]):
                if seg not in t["text"]:
                    add("math_changed", "critical",
                        "inline math not byte-identical: %s" % _clip(seg, 60))
            for seg in cmds_in(s["text"]):
                if seg not in t["text"]:
                    add("command_changed", "critical",
                        "LaTeX command not byte-identical: %s" % _clip(seg, 60))
            ss, sw = negations_in(smask)
            ts, tw = negations_in(tmask)
            if (ss or sw) and not (ts or tw):
                add("negation_lost", "critical" if ss else "warning",
                    "source negation %s has no counterpart" % ", ".join((ss + sw)[:4]))
            elif (ts or tw) and not (ss or sw):
                add("negation_added", "critical" if ts else "warning",
                    "target negation %s has no source counterpart" % ", ".join((ts + tw)[:4]))
            sb, sh = hedge_band(smask)
            tb, th = hedge_band(tmask)
            strict = [h for h in sh if h in HEDGE_STRICT]
            if strict and not tb:
                add("hedge_lost", "critical",
                    "hedge %s dropped; target states the claim flatly" % ", ".join(strict[:3]))
            elif tb == 3 and sb <= 1:
                add("hedge_strengthened", "critical", "claim hardened: source %s -> target %s"
                    % (", ".join(sh[:3]) or "no hedge", ", ".join(th[:3])))
            elif tb > sb and tb >= 2 and not sb:
                add("hedge_added", "warning", "target adds hedge/strength %s"
                    % ", ".join(th[:3]))
            elif sb and tb and tb < sb - 1:
                add("hedge_softened", "warning", "claim softened: %s -> %s"
                    % (", ".join(sh[:3]), ", ".join(th[:3])))

    # ---- term table enforcement ------------------------------------------------
    by_sid = {u["source_id"]: u for u in units if u["source_id"]}
    term_rows, doc_flags = [], []
    for entry in terms:
        st, tt = entry.get("source"), entry.get("target")
        if not st:
            continue
        status = entry.get("status") or ("locked" if tt else "needs_author_confirmation")
        occ = sorted(sid for sid, txt in src_by_id.items()
                     if kind_by_id.get(sid) != "code" and term_match(txt, st))
        rendered, unrendered, variants = [], [], []
        for sid in occ:
            ttext = tgt_by_id.get(pair_of.get(sid), "")
            if not ttext:
                continue
            if target_present(ttext, entry):
                rendered.append(sid)
            else:
                bad = [v for v in entry.get("rejected") or [] if v and v in ttext]
                if bad:
                    variants.append((sid, bad[0]))
                else:
                    unrendered.append(sid)
        seen_r = ([tt] if rendered else []) + [v for _, v in variants]
        if unrendered:
            seen_r.append("<unconfirmed>")
        row = {"source": st, "target": tt, "status": status, "occurrences": len(occ),
               "rendered": len(rendered), "units_rendered": rendered,
               "units_unrendered": unrendered + [s for s, _ in variants],
               "renderings_seen": sorted(set(seen_r)), "flags": []}
        sev = "warning" if status == "needs_author_confirmation" else "critical"
        if not occ:
            row["flags"].append({"flag": "term_unused", "severity": "warning",
                                 "detail": "source term never appears; the table may be stale"})
        elif not tt:
            row["flags"].append({"flag": "needs_author_confirmation", "severity": "warning",
                                 "detail": "no locked rendering; absence is not a break"})
        elif not rendered:
            row["flags"].append({"flag": "term_missing", "severity": sev,
                                 "detail": "source term occurs %d time(s) but %r never appears"
                                           % (len(occ), tt)})
        elif unrendered or variants:
            row["flags"].append({"flag": "term_inconsistent", "severity": sev,
                                 "detail": "%d of %d occurrences do not use the locked "
                                           "rendering %r" % (len(unrendered) + len(variants),
                                                             len(occ), tt)})
        for f in row["flags"]:
            doc_flags.append({"flag": f["flag"], "severity": f["severity"],
                              "evidence": {"source_unit": (row["units_unrendered"]
                                                           or occ or [None])[0],
                                           "quote": st, "detail": f["detail"]}})
        for sid in row["units_unrendered"]:
            if sid in by_sid and by_sid[sid]["target_id"]:
                by_sid[sid]["flags"].append(
                    {"flag": "term_not_rendered", "severity": sev,
                     "evidence": {"source_unit": sid, "target_unit": by_sid[sid]["target_id"],
                                  "quote": _clip(src_by_id[sid], 140),
                                  "detail": "locked rendering %r for source term %r is absent"
                                            % (tt, st)}})
        term_rows.append(row)

    all_flags = [f for u in units for f in u["flags"]] + doc_flags
    kinds = {}
    for f in all_flags:
        kinds[f["flag"]] = kinds.get(f["flag"], 0) + 1
    return {"tool": "term_bilingual.py", "mode": "check",
            "inputs": {"source_units": len(src), "target_units": len(tgt),
                       "terms": len(terms)},
            "alignment": {"method": method,
                          "missing_translation": [u["source_id"] for u in units
                                                  if u["source_id"] and not u["target_id"]],
                          "extra_target": [u["target_id"] for u in units
                                           if u["target_id"] and not u["source_id"]]},
            "terms": term_rows, "units": units, "document_flags": doc_flags,
            "summary": {"units_source": len(src), "units_target": len(tgt),
                        "paired": sum(1 for s, t in pairs if s is not None and t is not None),
                        "missing_translation": sum(1 for u in units if u["source_id"]
                                                   and not u["target_id"]),
                        "extra_target": sum(1 for u in units if u["target_id"]
                                            and not u["source_id"]),
                        "critical_count": sum(1 for f in all_flags
                                              if f["severity"] == "critical"),
                        "warning_count": sum(1 for f in all_flags
                                             if f["severity"] != "critical"),
                        "flags_by_kind": dict(sorted(kinds.items()))}}


def render_md(report):
    esc = lambda s: (s or "").replace("|", "\\|")
    if report["mode"] == "align":
        s = report["summary"]
        out = ["# Unit alignment (%s)" % report["method"], "",
               "- source units: %d, target units: %d, paired: %d, missing: %d, extra: %d"
               % (report["source_units"], report["target_units"], s["paired"], s["missing"],
                  s["extra"]), "", "| source | target | source unit |", "|---|---|---|"]
        out += ["| %s | %s | %s |" % (r["source_id"] or "-", r["target_id"] or "-",
                                      esc(r["source"])) for r in report["pairs"]]
        return "\n".join(out) + "\n"
    s = report["summary"]
    out = ["# Bilingual audit (term lock + protected elements)", "",
           "- units: %d source / %d target; paired %d; missing %d; extra %d"
           % (s["units_source"], s["units_target"], s["paired"], s["missing_translation"],
              s["extra_target"]),
           "- critical: %d; warnings: %d" % (s["critical_count"], s["warning_count"]), "",
           "## Term table", "",
           "| source | target | status | occurrences | rendered | renderings seen | flags |",
           "|---|---|---|---|---|---|---|"]
    out += ["| %s | %s | %s | %d | %d | %s | %s |"
            % (esc(r["source"]), esc(r["target"]), r["status"], r["occurrences"], r["rendered"],
               esc(", ".join(r["renderings_seen"])),
               ", ".join(f["flag"] for f in r["flags"]) or "-") for r in report["terms"]]
    out += ["", "## Per-unit flags", "", "| unit | target | flags | source | target |",
            "|---|---|---|---|---|"]
    out += ["| %s | %s | %s | %s | %s |"
            % (u["source_id"] or "-", u["target_id"] or "-",
               ", ".join("%s(%s)" % (f["flag"], f["severity"][0]) for f in u["flags"]) or "ok",
               esc(u["source"]), esc(u["target"])) for u in report["units"]]
    crit = [f for u in report["units"] for f in u["flags"] if f["severity"] == "critical"]
    if crit:
        out += ["", "## Critical hits to repair", ""]
        out += ["- %s **%s** -- %s" % (f["evidence"]["source_unit"], f["flag"],
                                       f["evidence"]["detail"]) for f in crit[:40]]
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ term table
def load_terms(value):
    """Accept a path or inline JSON: [{source,target,...}], {terms|glossary:[...]},
    {source: target} or a single entry. A missing target means unconfirmed."""
    if not value:
        return []
    text = read_text(value) if os.path.exists(value) else value
    try:
        obj = json.loads(text)
    except ValueError:
        sys.stderr.write("term_bilingual: --terms is neither a path nor JSON: %s\n"
                         % value[:60])
        raise SystemExit(2)
    items = obj
    if isinstance(obj, dict):
        if _pick(obj, ("source", "term", "src", "原文")):
            items = [obj]                       # a single entry, not a table
        else:
            for key in ("terms", "glossary", "term_table", "entries", "table", "list"):
                if isinstance(obj.get(key), (list, dict)):
                    items = obj[key]
                    break
    if isinstance(items, dict):
        items = [{"source": k, "target": v} for k, v in items.items()]
    entries = []
    for it in items or []:
        if isinstance(it, str):
            entries.append({"source": it, "target": None,
                            "status": "needs_author_confirmation"})
        elif isinstance(it, dict):
            src, tgt = _pick(it, ("source", "term", "src", "原文", "source_term")), \
                _pick(it, ("target", "translation", "tgt", "译文", "rendering"))
            if not src:
                continue
            entries.append({"source": str(src), "target": str(tgt) if tgt else None,
                            "variants": it.get("variants") or [],
                            "rejected": it.get("rejected") or [],
                            "note": it.get("note") or "",
                            "status": it.get("status") or
                            ("locked" if tgt else "needs_author_confirmation")})
    return entries


def _pick(d, keys):
    for k in keys:
        if d.get(k):
            return d[k]
    return None


def glossary_payload(terms):
    rows = sorted(({"source": e["source"], "target": e.get("target"),
                    "variants": sorted(e.get("variants") or []),
                    "rejected": sorted(e.get("rejected") or []),
                    "status": e.get("status") or ("locked" if e.get("target")
                                                  else "needs_author_confirmation"),
                    "note": e.get("note") or ""} for e in terms),
                  key=lambda r: r["source"])
    return {"tool": "term_bilingual.py", "kind": "glossary", "count": len(rows),
            "terms": rows}


# -------------------------------------------------------------------- self-test
def self_test():
    fails = []

    def check(label, cond):
        sys.stdout.write(("  ok   " if cond else "  FAIL ") + label + "\n")
        if not cond:
            fails.append(label)

    def kinds(rep):
        return rep["summary"]["flags_by_kind"]

    src = "# 结果\n\n细胞凋亡在 12.5 mg/mL 处理组中显著增加[12]。该结果提示凋亡通路被激活。"
    tgt = ("# Results\n\nApoptosis increased significantly in the 12.5 mg/mL group [12]. "
           "This suggests that the apoptosis pathway was activated.")
    rep = check_report(src, tgt, [{"source": "细胞凋亡", "target": "apoptosis"},
                                  {"source": "处理组", "target": "group"}])
    check("P1 consistent zh->en pair: 0 critical", rep["summary"]["critical_count"] == 0)

    rep = check_report("细胞凋亡是程序性死亡。\n\n细胞凋亡可被抑制。",
                       "Apoptosis is programmed cell death.\n\n"
                       "Programmed cell death can be blocked.",
                       [{"source": "细胞凋亡", "target": "apoptosis"}])
    check("N2 one term, two renderings -> term_inconsistent",
          "term_inconsistent" in kinds(rep) and rep["summary"]["critical_count"] >= 1)

    rep = check_report("加入 12.5 mg/mL 的溶液。", "A 12.5 solution was added.", [])
    check("N3 unit dropped (12.5 mg/mL -> 12.5) -> unit_lost critical",
          rep["summary"]["critical_count"] >= 1
          and any(f["flag"] in ("unit_lost", "number_lost")
                  for u in rep["units"] for f in u["flags"]))
    rep = check_report("加入 12.5 mg/mL 的溶液。", "A 12.5 mg/mL solution was added.", [])
    check("P3b 12.5 mg/mL -> 12.5 mg/mL stays clean", rep["summary"]["critical_count"] == 0)

    rep = check_report("The compound does not inhibit COX-2.", "The compound inhibits COX-2.",
                       [])
    check("N4 'does not inhibit' -> 'inhibits' -> negation_lost",
          any(f["flag"] == "negation_lost" for u in rep["units"] for f in u["flags"]))

    rep = check_report("一。\n\n二。\n\n三。\n\n四。\n\n五。", "one.\n\ntwo.\n\nthree.\n\nfour.",
                       [])
    check("N5 5 source units -> 4 target units -> missing_translation",
          rep["summary"]["missing_translation"] == 1
          and any(f["flag"] == "missing_translation" for u in rep["units"] for f in u["flags"]))

    rep = check_report("样品在 37 ℃ 下孵育 3 h，不同处理组间无显著差异（$p<0.05$）。",
                       "Samples were incubated at 37 °C for 3 h, and no significant "
                       "difference was found between the different treatment groups "
                       "($p<0.05$).", [])
    check("P6 legit units / 不同 / inline math are not flagged",
          rep["summary"]["critical_count"] == 0)
    rep = check_report("细胞密度为 5×10^4 cells/mL。", "Cell density was 5×10⁴ cells/mL.", [])
    check("P6b scientific notation is not a lost number",
          rep["summary"]["critical_count"] == 0)
    rep = check_report("The rate $k_{cat}/K_M$ was unchanged. We could not detect any signal.",
                       "速率 $k_{cat}/K_M$ 未发生变化。我们未检测到任何信号。", [])
    check("P6c lexical negation (unchanged) and 任何 are not flagged",
          rep["summary"]["critical_count"] == 0)

    rep = check_report("公式为 $k_{cat}/K_M$ 表示。", "The formula is $k_{cat} / K_M$ 表示。", [])
    check("N7 reformatted inline math -> math_changed",
          any(f["flag"] == "math_changed" for u in rep["units"] for f in u["flags"]))

    ext = extract_terms("We used scanning electron microscopy (SEM). SEM images show grain "
                        "boundaries. 扫描电镜（SEM）显示晶界。")
    names = {c["term"] for c in ext["candidates"]}
    check("P8 extract finds phrase + abbreviation + zh neighbour, invents nothing",
          {"scanning electron microscopy", "SEM", "扫描电镜"} <= names
          and all("target" not in c for c in ext["candidates"]))

    gl = glossary_payload(load_terms(json.dumps(
        {"terms": [{"source": "zeta", "target": "ζ"}, {"source": "alpha"},
                   {"source": "beta", "target": "β", "variants": ["Beta"]}]})))
    check("P9 glossary sorted + unresolved term kept as unconfirmed",
          [r["source"] for r in gl["terms"]] == ["alpha", "beta", "zeta"]
          and gl["terms"][0]["status"] == "needs_author_confirmation"
          and gl["terms"][1]["variants"] == ["Beta"])

    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "gb.txt")
        with open(path, "w", encoding="gb18030") as fh:
            fh.write("细胞凋亡 12.5 mg/mL")
        empty = check_report("", "", [])
        check("P10 GB18030 decode + empty input is safe",
              "细胞凋亡" in read_text(path) and empty["summary"]["units_source"] == 0
              and empty["summary"]["critical_count"] == 0)

    if fails:
        sys.stderr.write("SELF-TEST FAIL: %d fixture(s): %s\n" % (len(fails), "; ".join(fails)))
        return 1
    sys.stdout.write("SELF-TEST PASS: 13 fixtures (8 positive, 5 negative: term drift, unit "
                     "loss, negation flip, dropped paragraph, math drift, extraction, "
                     "glossary, encoding)\n")
    return 0


# -------------------------------------------------------------------------- CLI
def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="term_bilingual.py",
        description="Term-lock, paragraph-coverage and protected-element audit for "
                    "scientific ZH<->EN translation.")
    ap.add_argument("--source", help="source-language text file")
    ap.add_argument("--target", help="target-language text file")
    ap.add_argument("--terms", help="term table: JSON path or inline JSON, a list of "
                                    "{source,target} or {terms:[...]}")
    ap.add_argument("--extract", action="store_true", help="propose candidate terms")
    ap.add_argument("--align", action="store_true",
                    help="unit ids + pairing + missing_translation/extra_target")
    ap.add_argument("--check", action="store_true", help="full bilingual audit")
    ap.add_argument("--glossary-out", help="write the locked term table (sorted) here")
    ap.add_argument("--json-out", help="write the machine-readable report here")
    ap.add_argument("--md-out", help="write a Markdown review sheet here")
    ap.add_argument("--fail-on-critical", action="store_true",
                    help="exit 1 when a critical flag exists")
    ap.add_argument("--self-test", action="store_true", help="run built-in fixtures")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):            # a C-locale console must not crash
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="replace")
            except (ValueError, OSError):
                pass
    if args.self_test:
        return self_test()
    if not (args.extract or args.align or args.check or args.glossary_out):
        ap.error("choose a mode: --extract, --align, --check or --glossary-out")
    terms = load_terms(args.terms)
    if args.glossary_out:
        _write_json(args.glossary_out, glossary_payload(terms))
        sys.stdout.write("GLOSSARY: %d term(s) -> %s\n" % (len(terms), args.glossary_out))
        if not (args.extract or args.align or args.check):
            return 0
    if args.extract:
        if not args.source:
            ap.error("--source is required with --extract")
        report = extract_terms(read_text(args.source))
        human = "EXTRACT: %d candidate terms from %d chars (no translation proposed)\n" % (
            report["count"], report["source_chars"])
    else:
        if not args.source or not args.target:
            ap.error("--source and --target are both required")
        if args.align and not args.check:
            report = align_report(read_text(args.source), read_text(args.target))
            human = "ALIGN: %d/%d units, %d paired, %d missing_translation, %d extra_target\n" % (
                report["source_units"], report["target_units"], report["summary"]["paired"],
                report["summary"]["missing"], report["summary"]["extra"])
        else:
            report = check_report(read_text(args.source), read_text(args.target), terms)
            s = report["summary"]
            human = "CHECK: %d pairs, %d critical, %d warning (%s)\n" % (
                s["paired"], s["critical_count"], s["warning_count"],
                ", ".join(s["flags_by_kind"]) or "none")
            for u in report["units"]:
                for f in u["flags"]:
                    if f["severity"] == "critical":
                        human += "  ! %s %s: %s\n" % (f["evidence"]["source_unit"], f["flag"],
                                                      f["evidence"]["detail"][:110])
    if args.md_out:
        _write(args.md_out, render_md(report))
    if args.json_out:
        _write_json(args.json_out, report)
        sys.stdout.write(human)
    else:
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        sys.stderr.write(human)
    return 1 if args.fail_on_critical and report.get("summary", {}).get(
        "critical_count", 0) else 0


if __name__ == "__main__":
    sys.exit(main())
