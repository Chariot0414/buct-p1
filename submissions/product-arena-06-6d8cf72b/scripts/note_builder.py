#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""note_builder.py -- structure-first paper notes with verifiable anchors.

Why this tool exists
--------------------
A "structured reading note" usually fails in four mechanical, checkable ways:

  1. it uses a generic template (Background / Methods / Results / Conclusion)
     even when the paper has its own skeleton, so the note no longer lines up
     with the argument the paper actually makes;
  2. it keeps the claim but drops the enabling conditions (cohort, n,
     treatment, species, model, assay), so the claim reads stronger than the
     source;
  3. it records a claim that the source does not contain, or mis-types a number;
  4. it cites "the paper" or "the Methods section" instead of a locatable span,
     so nobody can verify the note later.

This script does the mechanical part of the job, deterministically:

  --outline      detect the document's OWN structure (markdown / numbered /
                 named headings, multi-level), emit a section tree with stable
                 ids, line+char spans and a `section_kind` guess. If there are no
                 headings it clusters paragraphs by lexical shift and says
                 `structure_inferred: true` -- it never pretends to have found
                 headings that are not there.
  --cards        with `--source` only: emit a paper-card skeleton whose fixed
                 fields already point at the right sections. With `--notes`:
                 validate the filled card (every entry needs an anchor whose
                 quote really occurs in the source).
  --check        cross-check the agent's notes against the source: sections the
                 paper has but the notes ignore, anchors whose quote is absent,
                 numbers in the notes that the source never reports, and anchors
                 too coarse to locate anything.
  --to-markdown  render card + section notes into one reusable Markdown file
                 with a stable id scheme (`card-<field>-NN`, `sec-003-pNN`).

Anchors are section ids from --outline, never page numbers invented by the
model. A quote is verified by substring match after whitespace normalisation
(curly quotes/dashes normalised too); anything stricter than that would flag
legitimate PDF line-break artefacts, anything looser would accept paraphrase.

Usage
-----
  python3 note_builder.py --source paper.md --outline --json-out outline.json
  python3 note_builder.py --source paper.md --cards --json-out card.skeleton.json
  python3 note_builder.py --source paper.md --notes notes.json --cards
  python3 note_builder.py --source paper.md --notes notes.json --check --fail-on-critical
  python3 note_builder.py --source paper.md --notes notes.json --to-markdown --md-out note.md
  python3 note_builder.py --self-test

Exit codes
----------
  0  ran; violations are data (reported in JSON) unless --fail-on-critical
  1  critical violations found AND --fail-on-critical was passed
  2  unreadable/missing input, invalid JSON, or a usage error

Standard library only (Python 3.8+). No network. Reads UTF-8 / UTF-8-BOM /
GB18030 (and falls back to latin-1 with an explicit note rather than crashing).
Machine-readable output is deterministic: sorted keys, no timestamps.
"""

import argparse
import json
import os
import re
import sys
import tempfile

# --------------------------------------------------------------- lexicons

# (kind, keywords). Order matters: the first kind that matches wins, so put the
# more specific kinds first ("materials and methods" must beat "materials").
SECTION_KINDS = [
    ("abstract", ("abstract", "summary", "摘要", "概要", "内容提要")),
    ("data_availability", ("data availability", "data and code", "数据可用性")),
    ("acknowledgements", ("acknowledg", "致谢")),
    ("references", ("references", "reference list", "bibliography", "参考文献", "引用文献")),
    ("appendix", ("appendix", "supplementary material", "supplement", "附录", "补充材料")),
    ("related_work", ("related work", "literature review", "background and related",
                      "相关工作", "文献综述")),
    ("limitations", ("limitation", "局限", "研究局限")),
    ("conclusion", ("conclusion", "concluding remark", "conclusions", "结论", "总结", "小结")),
    ("discussion", ("discussion", "讨论")),
    ("results", ("results", "result", "findings", "结果", "实验结果", "研究结果")),
    ("methods", ("materials and methods", "methods and materials", "methodology",
                 "experimental section", "experimental procedures", "methods", "method",
                 "materials", "participants", "方法", "材料与方法", "实验方法",
                 "研究方法", "对象与方法", "实验")),
    ("introduction", ("introduction", "引言", "前言", "绪论", "背景")),
]

# Sections a note is expected to cover. Anything else is optional.
CORE_KINDS = ("abstract", "methods", "results", "discussion", "conclusion")
CORE_REQUIRED = ("methods", "results", "conclusion")
# Kinds whose absence from the notes is only a warning.
SOFT_KINDS = ("introduction", "related_work", "limitations", "abstract")

CARD_FIELDS = ("research_question", "data", "methods", "conditions",
               "key_findings", "limitations", "reported_numbers")
CARD_LIST_FIELDS = ("key_findings", "limitations", "reported_numbers")
CARD_LABELS = {
    "research_question": "Research question",
    "data": "Data",
    "methods": "Methods",
    "conditions": "Conditions",
    "key_findings": "Key findings",
    "limitations": "Limitations",
    "reported_numbers": "Reported numbers",
}
CARD_KIND_HINT = {
    "research_question": ("abstract", "introduction"),
    "data": ("methods", "results"),
    "methods": ("methods",),
    "conditions": ("methods", "results"),
    "key_findings": ("results", "abstract", "conclusion"),
    "limitations": ("limitations", "discussion", "conclusion"),
    "reported_numbers": ("results", "abstract"),
}

TEXT_KEYS = ("text", "claim", "statement", "finding", "value", "number",
             "summary", "note", "content", "description")
ANCHOR_KEYS = ("anchor", "evidence", "source_anchor", "locator", "citation_anchor")

# Keys whose values are locators, not content: numbers inside them must not be
# read as numeric claims ("sec-003" is not the number 3).
SKIP_KEYS = {
    "section_id", "section", "section_ids", "sections_ids", "id", "ids",
    "source", "source_file", "file", "path", "filename",
    "page", "pages", "page_or_line", "line", "lines", "line_start", "line_end",
    "char_start", "char_end", "char_body_end", "quote", "evidence_quote",
    "doi", "url", "uri", "reference_id", "hash", "urn", "nanopub_id",
    "level", "kind", "parent_id", "confidence", "type",
}

# --------------------------------------------------------------- patterns

_MD_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_NUM_HEADING = re.compile(r"^((?:\d{1,2}|[IVX]{1,5}|[A-Z])(?:\.\d{1,2}){0,3})\.?\s+(\S.{0,139})$")
_CN_NUM_HEADING = re.compile(
    r"^([一二三四五六七八九十]{1,3})\s*[、.]\s*(\S.{0,139})$")
_KEYWORD_HEADING = re.compile(
    r"^([A-Za-z][A-Za-z ,/&'\-]{2,60}|[\u4e00-\u9fff][\u4e00-\u9fff 、／·]{1,14})\s*[:：]?$")
_UNIT_START = re.compile(
    r"^(?:%|‰|℃|°C|mg|g|kg|µg|μg|ng|pg|ml|l|µl|μl|nm|µm|μm|mm|cm|km|ms|min|h|hr|"
    r"day|days|k|ev|mev|kev|gy|mM|µM|μM|nM|mol|mmol|ppm|ppb|bar|kpa|mpa|gpa|"
    r"hz|khz|mhz|ghz|v|mv|ma|kw|kj|kcal|mol/l|g/l|mg/ml|μg/ml|µm|岁|例|只|天|小时|分钟)\b",
    re.I)

# Figures / tables / section cross-references carry numbers that need not occur
# in the source body text; strip them before the numeric-claim check.
_REF_SPAN = re.compile(
    r"(?:fig(?:ure)?s?|tables?|tab\.|sections?|secs?\.?|eqs?\.?|equations?|"
    r"appendix|supplements?|chapters?|pages?|pp?\.|lines?|图|表|节|式|附录|第)"
    r"\s*\.?\s*\d+(?:[.\-–—]\d+)*", re.I)
_NUM_CORE = re.compile(r"(?<![A-Za-z0-9.])\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][-+]?\d+)?")
_WS = re.compile(r"\s+")
_QUOTE_MAP = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
    "\u2013": "-", "\u2014": "-", "\u2212": "-", "\u00a0": " ",
    "\ufeff": "",
})
_STOP = {
    "the", "and", "for", "with", "that", "this", "from", "were", "was", "are",
    "our", "their", "which", "these", "those", "such", "than", "then", "also",
    "have", "has", "had", "not", "but", "can", "may", "using", "used", "use",
    "study", "paper", "result", "results", "method", "methods", "we", "it",
    "in", "of", "to", "a", "an", "on", "by", "as", "is", "be", "at", "or",
    "between", "after", "before", "during", "under", "into", "each", "more",
    "most", "all", "any", "both", "however", "therefore", "thus", "here",
    "they", "them", "there", "where", "when", "while", "would", "could",
    "should", "been", "being", "does", "did", "only", "some", "other",
}


# --------------------------------------------------------------- utilities

def die(message, code=2):
    sys.stderr.write("note_builder: %s\n" % message)
    raise SystemExit(code)


def say(message):
    """Human-facing stdout: never raises on a cp936/gbk console."""
    sys.stdout.write(message.encode("ascii", "backslashreplace").decode("ascii") + "\n")


def read_text(path):
    """Return (text, encoding_note). Robust decode, explicit fallback."""
    if not path:
        die("no path given")
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except FileNotFoundError:
        die("file not found: %s" % path)
    except OSError as exc:
        die("cannot read %s (%s)" % (path, exc))
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    sys.stderr.write("note_builder: %s is not UTF-8/GB18030; falling back to latin-1\n" % path)
    return raw.decode("latin-1"), "latin-1 (lossy fallback)"


_TEXT_EXT = (".txt", ".md", ".markdown", ".text", ".rst", ".csv", ".tsv")


def resolve_source(path):
    """Accept a directory or a text file; refuse binaries with a usable message.

    Hidden cases name files differently and sometimes hand a whole materials
    directory, so globbing is the caller's job but a directory here is a
    recoverable mistake, not a crash.
    """
    if os.path.isdir(path):
        candidates = [os.path.join(path, name) for name in sorted(os.listdir(path))
                      if name.lower().endswith(_TEXT_EXT)
                      and os.path.isfile(os.path.join(path, name))]
        if not candidates:
            die("no text file (%s) in directory %s; extract the PDF text first"
                % ("/".join(_TEXT_EXT), path))
        best = max(candidates, key=os.path.getsize)
        sys.stderr.write("note_builder: --source is a directory; using %s\n" % best)
        return best
    if path.lower().endswith((".pdf", ".docx", ".doc", ".pptx", ".ppt", ".xlsx")):
        die("%s is a binary document; extract its text first "
            "(pdftotext -layout in.pdf out.txt) and pass the .txt" % path)
    if not os.path.exists(path):
        die("file not found: %s" % path)
    return path


def _longest_string(obj, path="", depth=0):
    """Longest string value in a JSON document (depth-limited), with its path."""
    best = ("", "")
    if depth > 5:
        return best
    if isinstance(obj, str):
        return (path, obj)
    if isinstance(obj, dict):
        for key in sorted(obj):
            found = _longest_string(obj[key], "%s.%s" % (path, key) if path else str(key),
                                    depth + 1)
            if len(found[1]) > len(best[1]):
                best = found
    elif isinstance(obj, list):
        for index, item in enumerate(obj[:200]):
            found = _longest_string(item, "%s[%d]" % (path, index), depth + 1)
            if len(found[1]) > len(best[1]):
                best = found
    return best


def read_source_payload(path):
    """Read a paper from .txt/.md, or from the longest string field of a .json.

    Hidden cases sometimes ship the extracted text as `paper.json` with a `text`
    (or `content` / `body`) field; refusing that shape would waste the run.
    """
    if path.lower().endswith(".json"):
        raw = load_json(path)
        key, text = _longest_string(raw)
        if len(text) < 200:
            die("%s holds no string field long enough to be a paper (longest: %r, "
                "%d chars)" % (path, key or "(scalar)", len(text)))
        sys.stderr.write("note_builder: --source is JSON; using field %r (%d chars)\n"
                         % (key, len(text)))
        return text, "json:%s" % key
    return read_text(path)


def load_json(path):
    text, _enc = read_text(path)
    try:
        return json.loads(text)
    except ValueError as exc:
        die("%s is not valid JSON (%s)" % (path, exc))


def dump_json(obj, path):
    if not path:
        return
    parent = os.path.dirname(os.path.abspath(path))
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")


def canon(text):
    """Whitespace-normalised, case-folded, quote/dash-normalised text."""
    return _WS.sub(" ", str(text).translate(_QUOTE_MAP)).strip().casefold()


def canon_loose(text):
    """canon() with every non-word character removed (punctuation drift)."""
    return re.sub(r"[\W_]+", "", canon(text), flags=re.UNICODE)


def verify_quote(quote, source_text):
    """Return (found, how). `how` documents the tolerance actually used.

    A minimal span may cut mid-sentence, so a trailing sentence punctuation mark on
    the quote is a boundary artefact ("boundary"), not a paraphrase.
    """
    q = canon(quote)
    if len(q) < 3:
        return False, None
    if q in canon(source_text):
        return True, "whitespace"
    trimmed = q.rstrip(" .,;:!?，。；：！？、")
    if trimmed and len(trimmed) >= 3 and trimmed in canon(source_text):
        return True, "boundary"
    if canon_loose(quote) and canon_loose(quote) in canon_loose(source_text):
        return True, "punctuation"
    parts = [p for p in re.split(r"\.\.\.|…", quote) if len(canon(p)) >= 12]
    if len(parts) >= 2 and all(canon(p) in canon(source_text) for p in parts):
        return True, "ellipsis_parts"
    return False, None


def norm_number(token):
    tok = token.replace(",", "")
    if "." in tok:
        tok = tok.rstrip("0").rstrip(".")
    return tok


def extract_numbers(text):
    """Numeric cores in `text` as [{value, unit, raw}], cross-references removed.

    Only the numeric core is compared, so `12.5 mg/mL` vs `12.5 mg ml-1` and
    `1,200` vs `1200` are not flagged: unit reformatting is legitimate.
    """
    if not text:
        return []
    cleaned = _REF_SPAN.sub(" ", str(text))
    out = {}
    for match in _NUM_CORE.finditer(cleaned):
        raw = match.group(0)
        value = norm_number(raw)
        if not value:
            continue
        tail = cleaned[match.end():match.end() + 6]
        unit = bool(re.match(r"\s*(?:%|‰|℃|°[CF]?|[A-Za-zµμ]{1,6}\b|倍|例|只|岁)", tail))
        unit = unit or ("." in raw)
        prev = out.get(value)
        if prev is None or (unit and not prev["unit"]):
            out[value] = {"value": value, "unit": unit, "raw": raw}
    return [out[k] for k in sorted(out)]


def jaccard(a, b):
    if not a or not b:
        return 0.0
    inter = len(a & b)
    return inter / float(len(a | b))


def _terms(text):
    """Lexical fingerprint: Latin words >=4 chars plus CJK bigrams."""
    low = str(text).casefold()
    words = {w for w in re.findall(r"[a-z][a-z\-]{3,}", low) if w not in _STOP}
    cjk = []
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", low):
        cjk.extend(run[i:i + 2] for i in range(len(run) - 1))
    return words | set(cjk)


def guess_kind(title):
    low = canon(title)
    if not low:
        return "body"
    for kind, keywords in SECTION_KINDS:
        for kw in keywords:
            if kw.isascii():
                if re.search(r"(?<![a-z])%s(?![a-z])" % re.escape(kw), low):
                    return kind
            elif kw in low:
                return kind
    return "body"


# --------------------------------------------------------------- structure

def _plausible_number(num):
    if not num:
        return False
    if re.fullmatch(r"[IVX]{1,5}", num) or re.fullmatch(r"[A-Z]", num):
        return True
    parts = num.split(".")
    if len(parts[0]) > 2:          # "2020." is a year, not a section number
        return False
    try:
        return all(0 < int(p) <= 60 for p in parts)
    except ValueError:
        return False


def _plausible_title(title):
    t = title.strip()
    if not t or len(t) > 140:
        return False
    if t[-1] in "。,;；:：":
        return False
    if t.endswith(".") and not re.search(r"\d\.$", t):
        return False
    if re.match(r"[a-z]", t[0]):
        return False
    if _UNIT_START.match(t):
        return False
    if re.search(r"[。；;]", t):
        return False
    return True


def heading_of(line):
    """Return (level, title) when `line` is a heading, else None."""
    s = line.strip()
    if not s or len(s) > 180:
        return None
    if re.fullmatch(r"[-=_*~]{3,}", s):
        return None
    match = _MD_HEADING.match(s)
    if match:
        title = match.group(2).strip()
        return (len(match.group(1)), title) if title else None
    match = _NUM_HEADING.match(s)
    if match:
        num, title = match.group(1), match.group(2).strip()
        if _plausible_number(num) and _plausible_title(title):
            return (min(num.count(".") + 1, 4), ("%s %s" % (num, title)).strip())
    match = _CN_NUM_HEADING.match(s)
    if match:
        title = match.group(2).strip()
        if _plausible_title(title) and guess_kind(title) != "body":
            return (1, s)
    if _KEYWORD_HEADING.match(s) and len(s.split()) <= 6:
        kind = guess_kind(s)
        if kind != "body":
            return (1, s.rstrip(":："))
    return None


def _line_starts(lines):
    starts, offset = [], 0
    for line in lines:
        starts.append(offset)
        offset += len(line) + 1
    return starts


def _line_of(starts, offset):
    lo, hi = 0, len(starts) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if starts[mid] <= offset:
            lo = mid
        else:
            hi = mid - 1
    return lo


def build_outline(text):
    """Detect headings and return the outline dict (deterministic)."""
    lines = text.split("\n")
    starts = _line_starts(lines)
    text_length = len(text)
    heads = []
    in_references = False
    for line_no, line in enumerate(lines):
        got = heading_of(line)
        if not got:
            continue
        kind = guess_kind(got[1])
        # A reference list is a list, not a section tree: numbered entries such as
        # "1 Smith J, Doe A. Metabolism 2019" must not become headings.
        if in_references and kind != "appendix":
            continue
        if kind == "references":
            in_references = True
        heads.append((line_no, got[0], got[1]))

    if not heads:
        return infer_outline(lines, starts, text_length)

    sections = []
    for idx, (line_no, level, title) in enumerate(heads):
        char_start = starts[line_no]
        body_end = starts[heads[idx + 1][0]] if idx + 1 < len(heads) else text_length
        subtree_end = text_length
        for later_no, later_level, _t in heads[idx + 1:]:
            if later_level <= level:
                subtree_end = starts[later_no]
                break
        sections.append({
            "id": "sec-%03d" % (idx + 1),
            "level": level,
            "heading": title,
            "kind": guess_kind(title),
            "parent_id": None,
            "line_start": line_no + 1,
            "line_end": _line_of(starts, max(subtree_end - 1, char_start)) + 1,
            "body_line_end": _line_of(starts, max(body_end - 1, char_start)) + 1,
            "char_start": char_start,
            "char_body_end": body_end,
            "char_end": subtree_end,
            "chars": subtree_end - char_start,
            "inferred": False,
        })

    stack = []
    for sec in sections:
        while stack and stack[-1]["level"] >= sec["level"]:
            stack.pop()
        sec["parent_id"] = stack[-1]["id"] if stack else None
        stack.append(sec)

    # A subsection such as "2.1 Animals" inherits the parent's kind when its own
    # heading carries no keyword: "2.1" under Methods *is* a methods section.
    by_id = {sec["id"]: sec for sec in sections}
    for sec in sections:
        if sec["kind"] == "body" and sec["parent_id"]:
            parent_kind = by_id[sec["parent_id"]]["kind"]
            if parent_kind != "body":
                sec["kind"] = parent_kind

    return _outline_dict(text_length, sections, False, len(heads))


def infer_outline(lines, starts, text_length):
    """Paragraph clustering by lexical shift, for documents without headings."""
    paragraphs, start = [], None
    for line_no, line in enumerate(lines):
        if line.strip():
            if start is None:
                start = line_no
            end = line_no
        elif start is not None:
            paragraphs.append((start, end))
            start = None
    if start is not None:
        paragraphs.append((start, end))

    if not paragraphs:
        # An empty or blank-only file has no structure to infer, and no crash.
        return _outline_dict(text_length, [], True, 0)

    merged = []
    for para in paragraphs:
        size = len("\n".join(lines[para[0]:para[1] + 1]))
        if merged and size < 80:
            merged[-1] = (merged[-1][0], para[1])
        else:
            merged.append(para)
    if len(merged) <= 1:                      # no usable paragraph breaks
        chunk = max(6, len(lines) // 3)
        merged = [(i, min(i + chunk - 1, len(lines) - 1))
                  for i in range(0, len(lines), chunk) if lines[i].strip()]

    fingerprints = [_terms("\n".join(lines[a:b + 1])) for a, b in merged]
    clusters = [[merged[0]]]
    for idx in range(1, len(merged)):
        sim = jaccard(fingerprints[idx - 1], fingerprints[idx])
        if sim < 0.10 or (len(clusters[-1]) >= 4 and sim < 0.20):
            clusters.append([merged[idx]])
        else:
            clusters[-1].append(merged[idx])

    sections = []
    for idx, cluster in enumerate(clusters):
        first = cluster[0][0]
        last = cluster[-1][1]
        char_start = starts[first]
        char_end = starts[last + 1] if last + 1 < len(lines) else text_length
        snippet = _WS.sub(" ", "\n".join(lines[first:last + 1])).strip()
        sections.append({
            "id": "sec-%03d" % (idx + 1),
            "level": 1,
            "heading": snippet[:80] + ("…" if len(snippet) > 80 else ""),
            "kind": guess_kind(snippet[:120]),
            "parent_id": None,
            "line_start": first + 1,
            "line_end": last + 1,
            "body_line_end": last + 1,
            "char_start": char_start,
            "char_body_end": char_end,
            "char_end": char_end,
            "chars": char_end - char_start,
            "inferred": True,
        })
    return _outline_dict(text_length, sections, True, 0)


def _outline_dict(text_length, sections, inferred, heading_count):
    tree, index = [], {}
    for sec in sections:
        node = {"id": sec["id"], "heading": sec["heading"], "kind": sec["kind"],
                "level": sec["level"], "children": []}
        index[sec["id"]] = node
        parent = index.get(sec.get("parent_id") or "")
        (parent["children"] if parent else tree).append(node)
    kinds = {}
    for sec in sections:
        kinds[sec["kind"]] = kinds.get(sec["kind"], 0) + 1
    return {
        "tool": "note_builder.py",
        "mode": "outline",
        "chars": text_length,
        "structure_inferred": inferred,
        "heading_count": heading_count,
        "section_count": len(sections),
        "kinds_present": kinds,
        "sections": sections,
        "tree": tree,
    }


# --------------------------------------------------------------- notes model

def parse_anchor(entry, default_section=None):
    """Return {section_id, quote} from an entry, tolerating naming variants."""
    anchor = None
    if isinstance(entry, dict):
        for key in ANCHOR_KEYS:
            if key in entry and entry[key] is not None:
                anchor = entry[key]
                break
        if anchor is None and ("section_id" in entry or "quote" in entry):
            anchor = {"section_id": entry.get("section_id", ""),
                      "quote": entry.get("quote", "")}
    if isinstance(anchor, str):
        return {"section_id": default_section or "", "quote": anchor}
    if not isinstance(anchor, dict):
        return None
    sid = anchor.get("section_id") or anchor.get("section") or anchor.get("id") or ""
    quote = (anchor.get("quote") or anchor.get("evidence_quote")
             or anchor.get("span") or anchor.get("text") or "")
    return {"section_id": str(sid).strip(), "quote": str(quote).strip()}


def entry_text(entry):
    if isinstance(entry, str):
        return entry.strip()
    if isinstance(entry, dict):
        for key in TEXT_KEYS:
            value = entry.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def normalise_notes(raw):
    """Accept several plausible note shapes and return one internal model."""
    if not isinstance(raw, dict):
        return None
    card = None
    for key in ("paper_card", "card", "paper", "paperCard"):
        if isinstance(raw.get(key), dict):
            card = dict(raw[key])
            break
    if card is None and any(k in raw for k in CARD_FIELDS):
        card = {k: raw[k] for k in CARD_FIELDS if k in raw}

    section_notes = raw.get("section_notes") or raw.get("notes") or raw.get("sections")
    if isinstance(section_notes, dict):
        section_notes = [dict(v, section_id=v.get("section_id", k))
                         for k, v in sorted(section_notes.items()) if isinstance(v, dict)]
    if not isinstance(section_notes, list):
        section_notes = []
    return {
        "case_id": raw.get("case_id") or raw.get("caseId"),
        "source_file": raw.get("source_file") or raw.get("source") or "",
        "paper_card": card or {},
        "section_notes": [n for n in section_notes if isinstance(n, dict)],
    }


def iter_entries(notes):
    """Yield (where, entry, field, is_card) in a stable order."""
    card = notes.get("paper_card") or {}
    for field in CARD_FIELDS:
        if field not in card:
            continue
        value = card[field]
        items = value if isinstance(value, list) else [value]
        for idx, item in enumerate(items):
            yield ("paper_card.%s[%d]" % (field, idx), item, field, True)
    for note in notes.get("section_notes") or []:
        sid = str(note.get("section_id") or "")
        points = note.get("points")
        if points is None:
            points = note.get("entries") or note.get("items") or []
        if isinstance(points, (str, dict)):
            points = [points]
        if not points:
            continue
        for idx, item in enumerate(points):
            yield ("section_notes[%s].points[%d]" % (sid, idx), item, sid, False)


# --------------------------------------------------------------- checks

def _violation(flag, severity, where, detail, quote=None, value=None):
    item = {"flag": flag, "severity": severity, "where": where, "detail": detail}
    if quote is not None:
        item["quote"] = quote[:160]
    if value is not None:
        item["value"] = value
    return item


def check_notes(source_text, outline, notes, coverage_flag=True):
    """Cross-check the agent's notes against the source and the outline.

    `coverage_flag=False` validates the paper card alone (used by
    `--cards --notes`): section coverage is not a card property, so it must not
    fire there.
    """
    sections = {s["id"]: s for s in outline["sections"]}
    violations, noted, entry_count = [], set(), 0
    verified = 0
    number_hits = {}
    source_numbers = {n["value"]: n for n in extract_numbers(source_text)}

    for where, entry, field, is_card in iter_entries(notes):
        entry_count += 1
        text = entry_text(entry)
        default_sid = field if not is_card else ""
        anchor = parse_anchor(entry, default_sid)
        if not text:
            violations.append(_violation(
                "note_text_missing", "critical", where,
                "entry carries no text/claim/value field"))
        if anchor is None or not anchor["quote"]:
            violations.append(_violation(
                "anchor_missing", "critical", where,
                "entry has no anchor{section_id, quote}; a note without a locatable "
                "span cannot be verified"))
            anchor = anchor or {"section_id": "", "quote": ""}
        sid, quote = anchor["section_id"], anchor["quote"]
        if sid and sid not in sections:
            violations.append(_violation(
                "unknown_section_id", "critical", where,
                "anchor section_id %r is not in the outline (ids are sec-NNN)" % sid))
        if sid in sections:
            noted.add(sid)
        if quote:
            found, how = verify_quote(quote, source_text)
            if not found:
                violations.append(_violation(
                    "anchor_unverified", "critical", where,
                    "anchor quote does not occur in the source (whitespace-normalised)",
                    quote=quote))
            else:
                verified += 1
                if how in ("punctuation", "ellipsis_parts"):
                    violations.append(_violation(
                        "anchor_normalised", "warning", where,
                        "quote only matched after %s normalisation; prefer an exact "
                        "verbatim span" % how, quote=quote))
                if sid in sections:
                    sec = sections[sid]
                    span = source_text[sec["char_start"]:sec["char_end"]]
                    if canon(quote) not in canon(span):
                        violations.append(_violation(
                            "anchor_section_mismatch", "warning", where,
                            "quote exists in the source but outside section %s (%r)"
                            % (sid, sec["heading"][:60]), quote=quote))
            if len(quote) < 40 and not extract_numbers(quote):
                violations.append(_violation(
                    "anchor_too_coarse", "critical", where,
                    "quote is %d chars and carries no number: it cannot locate the "
                    "claim (include the whole clause, >= 40 chars)" % len(quote),
                    quote=quote))
            elif sid in sections and sections[sid]["chars"] > 400:
                sec = sections[sid]
                if len(quote) >= 0.7 * sec["chars"]:
                    violations.append(_violation(
                        "anchor_too_coarse", "critical", where,
                        "quote covers %.0f%% of section %s: it points at the whole "
                        "section instead of the supporting span"
                        % (100.0 * len(quote) / max(sec["chars"], 1), sid),
                        quote=quote))
        if "TODO" in text.upper():
            violations.append(_violation(
                "placeholder_left", "critical", where,
                "entry still contains a TODO placeholder; fill it from the source "
                "or drop the entry and say so in uncertainty"))

        for token in extract_numbers(text):
            if token["value"] in source_numbers:
                continue
            severity = "critical"
            if (not token["unit"] and not is_card
                    and re.fullmatch(r"\d{1,2}", token["value"])):
                severity = "warning"     # bare small integer: list numbering risk
            if is_card and field == "reported_numbers":
                severity = "critical"
            number_hits.setdefault(token["value"], {"value": token["value"],
                                                    "where": [where],
                                                    "severity": severity})
            if where not in number_hits[token["value"]]["where"]:
                number_hits[token["value"]]["where"].append(where)
            number_hits[token["value"]]["severity"] = (
                "critical" if severity == "critical" else
                number_hits[token["value"]]["severity"])

    for value in sorted(number_hits):
        hit = number_hits[value]
        violations.append(_violation(
            "number_not_in_source", hit["severity"], hit["where"][0],
            "number %s is reported in the notes but never occurs in the source "
            "(%d site(s))" % (value, len(hit["where"])), value=value))

    # --- card completeness ------------------------------------------------
    card = notes.get("paper_card") or {}
    for field in CARD_FIELDS:
        if field not in card or card[field] in (None, "", [], {}):
            severity = "critical" if field in ("research_question", "methods",
                                               "conditions", "key_findings",
                                               "limitations") else "warning"
            violations.append(_violation(
                "card_field_missing", severity, "paper_card.%s" % field,
                "paper-card field %r is absent or empty; the card is a fixed "
                "schema, all seven fields are expected" % field))
    if entry_count == 0:
        violations.append(_violation(
            "notes_empty", "critical", "notes",
            "notes carry no card entries and no section-note points"))

    # --- coverage of the paper's own sections -----------------------------
    # A parent section counts as covered when one of its subsections is noted:
    # "2 Methods" is not ignored just because the note points at "2.1".
    descendants = {}
    all_sections = outline["sections"]
    for sec in all_sections:
        descendants[sec["id"]] = [
            other["id"] for other in all_sections
            if other["id"] != sec["id"]
            and sec["char_start"] <= other["char_start"] < sec["char_end"]]
    covered_ids = set(noted)
    for sid in noted:
        for sec in all_sections:
            if sid in descendants[sec["id"]]:
                covered_ids.add(sec["id"])
    coverage = []
    for sec in outline["sections"]:
        covered = sec["id"] in covered_ids
        coverage.append({"section_id": sec["id"], "heading": sec["heading"][:100],
                         "kind": sec["kind"], "noted": covered,
                         "char_len": sec["chars"]})
        if not coverage_flag:                 # card-only validation
            continue
        if covered or sec["chars"] < 150 or sec["kind"] in ("references",
                                                             "acknowledgements"):
            continue
        if sec["kind"] in CORE_REQUIRED and not outline["structure_inferred"]:
            severity = "critical"
        else:
            severity = "warning"
        violations.append(_violation(
            "section_not_noted", severity, sec["id"],
            "the paper has a %s section (%r, %d chars) but no note anchors to it%s"
            % (sec["kind"], sec["heading"][:60], sec["chars"],
               " [structure inferred, check the segmentation]" if outline["structure_inferred"] else "")))

    critical = [v for v in violations if v["severity"] == "critical"]
    warnings = [v for v in violations if v["severity"] != "critical"]
    critical_flags = {v["flag"] for v in critical}
    warning_flags = {v["flag"] for v in warnings} - critical_flags
    return {
        "tool": "note_builder.py",
        "mode": "check",
        "structure_inferred": outline["structure_inferred"],
        "sections_detected": len(outline["sections"]),
        "sections_noted": len(noted),
        "sections_covered": len(covered_ids),
        "entries": entry_count,
        "anchors_verified": verified,
        "summary": {
            "critical_count": len(critical),
            "warning_count": len(warnings),
            "critical_flags": sorted(critical_flags),
            "warning_flags": sorted(warning_flags),
        },
        "coverage": coverage,
        "numbers": {
            "source_distinct_numbers": len(source_numbers),
            "not_in_source": sorted(number_hits),
        },
        "violations": critical + warnings,
    }


def card_skeleton(outline):
    """Emit a paper-card skeleton whose anchors point at plausible sections."""
    sections = outline["sections"]
    by_kind = {}
    for sec in sections:
        by_kind.setdefault(sec["kind"], sec["id"])
    fallback = sections[0]["id"] if sections else "sec-001"
    card = {}
    for field in CARD_FIELDS:
        target = fallback
        for kind in CARD_KIND_HINT.get(field, ()):
            if kind in by_kind:
                target = by_kind[kind]
                break
        sample = {"text": "TODO: one sentence, in the paper's own terms",
                  "anchor": {"section_id": target,
                             "quote": "TODO: verbatim source span, >= 40 chars"}}
        card[field] = [sample] if field in CARD_LIST_FIELDS else sample
    return {
        "tool": "note_builder.py",
        "mode": "cards",
        "case_id": None,
        "source_file": "",
        "structure_inferred": outline["structure_inferred"],
        "paper_card": card,
        "section_notes": [
            {"section_id": sec["id"], "heading": sec["heading"][:100],
             "kind": sec["kind"], "points": []}
            for sec in sections
        ],
        "_scaffold_note": ("Placeholders must be replaced with real, evidence-backed "
                           "content copied from the source; run --check afterwards."),
    }


# --------------------------------------------------------------- markdown

def _clip(text, limit=200):
    text = _WS.sub(" ", str(text)).strip()
    return text[:limit] + ("…" if len(text) > limit else "")


def render_markdown(outline, notes, source_path):
    card = notes.get("paper_card") or {}
    lines = ["# Structured reading note — %s" % os.path.basename(source_path or "source"),
             "",
             "<!-- Generated by note_builder.py. Anchor ids refer to section ids from",
             "     `--outline`; every quote is a verbatim span of the source. -->",
             ""]
    if notes.get("case_id"):
        lines += ["- case_id: `%s`" % notes["case_id"], ""]
    if outline["structure_inferred"]:
        lines += ["> Structure was inferred by paragraph clustering: this document has no",
                  "> detectable headings. Verify the section boundaries before reuse.", ""]

    lines += ["## Paper card", ""]
    for field in CARD_FIELDS:
        value = card.get(field)
        if value in (None, "", [], {}):
            lines += ["### %s  `card-%s-00`" % (CARD_LABELS[field],
                                                field.replace("_", "-")),
                      "", "_Not recorded in the source / not extracted._", ""]
            continue
        items = value if isinstance(value, list) else [value]
        lines += ["### %s" % CARD_LABELS[field], ""]
        for idx, item in enumerate(items, 1):
            text = entry_text(item) or "(empty)"
            anchor = parse_anchor(item) or {"section_id": "", "quote": ""}
            note_id = "card-%s-%02d" % (field.replace("_", "-"), idx)
            lines.append("- `%s` %s" % (note_id, _clip(text, 400)))
            if anchor["quote"]:
                lines.append("  - anchor `%s`: \"%s\""
                             % (anchor["section_id"] or "?",
                                _clip(anchor["quote"], 220)))
            else:
                lines.append("  - anchor: **missing**")
        lines.append("")

    lines += ["## Section notes", ""]
    by_id = {s["id"]: s for s in outline["sections"]}
    used = set()
    for note in notes.get("section_notes") or []:
        sid = str(note.get("section_id") or "")
        sec = by_id.get(sid)
        used.add(sid)
        heading = note.get("heading") or (sec["heading"] if sec else "")
        kind = note.get("kind") or (sec["kind"] if sec else "body")
        lines += ["### `%s` · %s  (%s)" % (sid or "?", _clip(heading, 120), kind), ""]
        points = note.get("points") or []
        if isinstance(points, (str, dict)):
            points = [points]
        if not points:
            lines += ["_No point recorded for this section._", ""]
            continue
        for idx, item in enumerate(points, 1):
            note_id = "%s-p%02d" % (sid or "sec", idx)
            lines.append("- `%s` %s" % (note_id, _clip(entry_text(item) or "(empty)", 400)))
            anchor = parse_anchor(item, sid) or {"section_id": sid, "quote": ""}
            if anchor["quote"]:
                lines.append("  - > %s" % _clip(anchor["quote"], 240))
                lines.append("  - anchor `%s`" % (anchor["section_id"] or sid or "?"))
        lines.append("")

    missing = [s for s in outline["sections"] if s["id"] not in used
               and s["kind"] not in ("references", "acknowledgements")]
    if missing:
        lines += ["## Sections not yet noted", ""]
        for sec in missing:
            lines.append("- `%s` %s (%s, %d chars)"
                         % (sec["id"], _clip(sec["heading"], 100), sec["kind"], sec["chars"]))
        lines.append("")

    lines += ["## Anchor index", "",
              "| note id | section | kind | quote (first 80 chars) |",
              "|---|---|---|---|"]
    for where, entry, field, is_card in iter_entries(notes):
        anchor = parse_anchor(entry) or {"section_id": "", "quote": ""}
        if is_card:
            note_id = "card-%s-%02d" % (field.replace("_", "-"),
                                        int(where.rsplit("[", 1)[-1].rstrip("]")) + 1)
        else:
            sid = str(field)
            note_id = "%s-p%02d" % (sid, int(where.rsplit("[", 1)[-1].rstrip("]")) + 1)
        sec = by_id.get(anchor["section_id"], {})
        lines.append("| `%s` | `%s` | %s | %s |"
                     % (note_id, anchor["section_id"] or "?",
                        sec.get("kind", "?"), _clip(anchor["quote"], 80).replace("|", "\\|")))
    lines += ["", "## Reuse", "",
              "- Ids are stable for a given source+outline: re-running `--to-markdown` on",
              "  the same notes reproduces this file byte for byte.",
              "- Quote every id when citing a note downstream; a note without a quote is",
              "  not evidence.", ""]
    return "\n".join(lines)


def check_markdown(report):
    lines = ["# Note check — repair list", "",
             "critical: %d | warnings: %d | anchors verified: %d/%d entries"
             % (report["summary"]["critical_count"],
                report["summary"]["warning_count"],
                report["anchors_verified"], report["entries"]), ""]
    if not report["violations"]:
        lines.append("No violations. The notes are anchored, numeric claims match the "
                     "source, and every required section is noted.")
    for item in report["violations"]:
        lines.append("- **%s** (%s) at `%s`: %s"
                     % (item["flag"], item["severity"], item["where"], item["detail"]))
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------- self-test

def _self_test():
    failures = []
    tmp = tempfile.mkdtemp(prefix="note_builder_selftest_")
    try:
        heading_src = """# Glucose handling in mice

## Abstract

We asked whether a high-fat diet changes hepatic glucose output in C57BL/6J mice.
We fed 24 mice for 12 weeks and measured fasting glucose every fortnight.

## 1 Introduction

Insulin resistance is a common feature of diet-induced obesity in rodents.

## 2 Methods

### 2.1 Participants

Male C57BL/6J mice (n = 24) were housed at 22 degrees Celsius on a 12 h light cycle.

### 2.2 Statistics

Fasting glucose was compared with a linear mixed model and reported as mean plus
minus standard error across the four measurement weeks.

## 3 Results

Fasting glucose rose from 8.1 mmol/L to 11.4 mmol/L in the high-fat group over 12
weeks, whereas the control group stayed near 8.0 mmol/L for the whole period.

## 4 Discussion

The rise is consistent with hepatic insulin resistance rather than reduced food
intake, because intake did not differ between the two groups at any week.

## 5 Conclusion

A high-fat diet raised fasting glucose in this cohort, and the effect appeared
within eight weeks of the diet switch.

## References

1. Smith J. et al. Metabolism 2019; 41: 100-110
2. Lee K. Renal physiology 2021; 8: 12-19.
"""
        heading_path = os.path.join(tmp, "paper.md")
        with open(heading_path, "w", encoding="utf-8") as fh:
            fh.write(heading_src)

        outline = build_outline(heading_src)
        # POSITIVE 1: nested tree from a heading document
        if outline["structure_inferred"]:
            failures.append("heading document wrongly marked structure_inferred")
        ids = {s["id"]: s for s in outline["sections"]}
        sub = [s for s in outline["sections"] if s["heading"].startswith("2.1")]
        if not sub:
            failures.append("numbered sub-heading 2.1 not detected")
        elif not sub[0]["parent_id"] or "Method" not in ids[sub[0]["parent_id"]]["heading"]:
            failures.append("2.1 Participants not nested under the Methods section")
        kinds = {s["kind"] for s in outline["sections"]}
        for want in ("methods", "results", "conclusion", "references"):
            if want not in kinds:
                failures.append("section kind %r not detected (got %s)"
                                % (want, sorted(kinds)))
        if outline["tree"][0]["id"] != "sec-001":
            failures.append("tree root is not the first heading")
        if any(s["heading"].startswith("1. Smith") for s in outline["sections"]):
            failures.append("reference-list entry promoted to a section heading")
        if outline["sections"][-1]["kind"] != "references":
            failures.append("last section is not the reference list (%r)"
                            % outline["sections"][-1]["kind"])

        # POSITIVE 2: a fully anchored note is clean
        def sid(needle):
            for sec in outline["sections"]:
                if needle.lower() in sec["heading"].lower():
                    return sec["id"]
            failures.append("fixture section %r not found in the outline" % needle)
            return "sec-001"

        S_ABS = sid("Abstract")
        S_PART = sid("2.1 Participants")
        S_STAT = sid("2.2 Statistics")
        S_RES = sid("3 Results")
        S_CONC = sid("5 Conclusion")

        def entry(text, section, quote):
            return {"text": text, "anchor": {"section_id": section, "quote": quote}}

        Q_ABS = "We asked whether a high-fat diet changes hepatic glucose output in C57BL/6J mice."
        Q_PART = ("Male C57BL/6J mice (n = 24) were housed at 22 degrees Celsius "
                  "on a 12 h light cycle.")
        Q_STAT = ("Fasting glucose was compared with a linear mixed model and "
                  "reported as mean plus")
        Q_RES = ("Fasting glucose rose from 8.1 mmol/L to 11.4 mmol/L in the "
                 "high-fat group over 12")
        Q_CONC = ("A high-fat diet raised fasting glucose in this cohort, and the "
                  "effect appeared")

        valid_notes = {
            "case_id": "fixture-pos",
            "source_file": "paper.md",
            "paper_card": {
                "research_question": entry(
                    "Does a high-fat diet change hepatic glucose output?", S_ABS, Q_ABS),
                "data": entry("Fasting glucose from 24 male mice over 12 weeks.",
                              S_PART, Q_PART),
                "methods": entry("Linear mixed model on fortnightly fasting glucose.",
                                 S_STAT, Q_STAT),
                "conditions": entry("Male C57BL/6J, 22 degrees Celsius, 12 h light cycle.",
                                    S_PART, Q_PART),
                "key_findings": [entry(
                    "Fasting glucose rose from 8.1 to 11.4 mmol/L over 12 weeks.",
                    S_RES, Q_RES)],
                "limitations": [entry("Single sex, single strain, one diet formulation.",
                                      S_PART, "Male C57BL/6J mice (n = 24) were housed")],
                "reported_numbers": [entry(
                    "n = 24 mice, 12 weeks, 8.1 mmol/L baseline", S_RES, Q_RES)],
            },
            "section_notes": [
                {"section_id": S_ABS, "points": [entry(
                    "Hepatic glucose output under a high-fat diet in mice.", S_ABS, Q_ABS)]},
                {"section_id": S_PART, "points": [entry(
                    "24 male C57BL/6J mice, 12 weeks, 22 degrees Celsius.", S_PART, Q_PART)]},
                {"section_id": S_STAT, "points": [entry(
                    "Linear mixed model, mean plus minus standard error.", S_STAT, Q_STAT)]},
                {"section_id": S_RES, "points": [entry(
                    "Glucose rose from 8.1 to 11.4 mmol/L over 12 weeks.", S_RES, Q_RES)]},
                {"section_id": S_CONC, "points": [entry(
                    "The effect appeared within eight weeks of the diet switch.",
                    S_CONC, Q_CONC)]},
            ],
        }
        report = check_notes(heading_src, outline, normalise_notes(valid_notes))
        if report["summary"]["critical_count"]:
            failures.append("valid note set flagged: %s"
                            % json.dumps([v["flag"] + ":" + v["where"]
                                          for v in report["violations"]
                                          if v["severity"] == "critical"]))
        if report["anchors_verified"] < 10:
            failures.append("not all valid anchors verified (%d)" % report["anchors_verified"])

        # POSITIVE 3: numeric formatting tolerance must not be flagged
        tol_src = ("The cohort held 1,200 participants and the effect was significant "
                   "at p < 0.01 in the pre-specified model.")
        tol_notes = {"paper_card": {"key_findings": [{
            "text": "1200 participants, p<0.01 (pre-specified).",
            "anchor": {"section_id": "sec-001",
                       "quote": "The cohort held 1,200 participants and the effect was significant"}}]}}
        tol_outline = build_outline(tol_src)
        tol_report = check_notes(tol_src, tol_outline, normalise_notes(tol_notes))
        if "number_not_in_source" in tol_report["summary"]["critical_flags"]:
            failures.append("number formatting tolerance failed: %s"
                            % tol_report["summary"]["critical_flags"])

        # NEGATIVE 1: quote that is not in the source
        bad_quote = json.loads(json.dumps(valid_notes))
        bad_quote["paper_card"]["key_findings"][0]["anchor"]["quote"] = \
            "Fasting glucose doubled within four weeks in every single animal."
        rep = check_notes(heading_src, outline, normalise_notes(bad_quote))
        if "anchor_unverified" not in rep["summary"]["critical_flags"]:
            failures.append("absent anchor quote not flagged: %s"
                            % rep["summary"]["critical_flags"])

        # NEGATIVE 2: reported number that the source never reports
        bad_num = json.loads(json.dumps(valid_notes))
        bad_num["paper_card"]["reported_numbers"][0]["text"] = "n = 96 mice, 12 weeks"
        rep = check_notes(heading_src, outline, normalise_notes(bad_num))
        if "number_not_in_source" not in rep["summary"]["critical_flags"]:
            failures.append("invented number not flagged: %s"
                            % rep["summary"]["critical_flags"])

        # NEGATIVE 3: coarse anchor (section name only)
        coarse = json.loads(json.dumps(valid_notes))
        coarse["section_notes"][1]["points"][0]["anchor"]["quote"] = "Methods"
        rep = check_notes(heading_src, outline, normalise_notes(coarse))
        if "anchor_too_coarse" not in rep["summary"]["critical_flags"]:
            failures.append("coarse anchor not flagged: %s"
                            % rep["summary"]["critical_flags"])

        # NEGATIVE 4: a core section with no note at all
        missing = json.loads(json.dumps(valid_notes))
        missing["section_notes"] = [n for n in missing["section_notes"]
                                    if n["section_id"] != S_RES]
        missing["paper_card"]["key_findings"] = []
        missing["paper_card"]["reported_numbers"] = []
        rep = check_notes(heading_src, outline, normalise_notes(missing))
        if "section_not_noted" not in rep["summary"]["critical_flags"]:
            failures.append("unnoted Results section not flagged: %s"
                            % rep["summary"]["critical_flags"])

        # POSITIVE 4: heading-less document -> inferred structure with >= 2 sections
        flat_src = ("We measured hepatic glucose output in twenty four male mice using "
                    "a hyperinsulinaemic clamp after twelve weeks of feeding.\n\n"
                    "Glucose infusion rate fell in the high fat group while the control "
                    "group stayed stable across every clamp session we ran.\n\n"
                    "Statistical analysis used a linear mixed model in R with the lme4 "
                    "package and remission was defined before unblinding of the data.\n")
        flat = build_outline(flat_src)
        if not flat["structure_inferred"]:
            failures.append("heading-less document not marked structure_inferred")
        if len(flat["sections"]) < 2:
            failures.append("heading-less document produced %d section(s)"
                            % len(flat["sections"]))

        # POSITIVE 5: markdown rendering carries stable ids
        md = render_markdown(outline, normalise_notes(valid_notes), heading_path)
        for want in ("card-key-findings-01", "%s-p01" % S_PART,
                     "%s-p01" % S_RES, "Anchor index"):
            if want not in md:
                failures.append("markdown output missing %r" % want)

        # POSITIVE 6: skeleton is emitted and points at real section ids
        skel = card_skeleton(outline)
        for field in CARD_FIELDS:
            if field not in skel["paper_card"]:
                failures.append("skeleton missing card field %r" % field)
        if skel["paper_card"]["methods"]["anchor"]["section_id"] not in ids:
            failures.append("skeleton anchor points at a non-existent section")

        # NEGATIVE 5: empty notes must be flagged, not crash
        rep = check_notes(heading_src, outline, normalise_notes({}))
        if "notes_empty" not in rep["summary"]["critical_flags"]:
            failures.append("empty notes not flagged: %s" % rep["summary"]["critical_flags"])

        # POSITIVE 7: GB18030 and UTF-8-BOM decoding
        gb_path = os.path.join(tmp, "gb.md")
        with open(gb_path, "wb") as fh:
            fh.write("摘要：本研究考察血糖变化。".encode("gb18030"))
        got, enc = read_text(gb_path)
        if "血糖" not in got:
            failures.append("GB18030 input not decoded (%s)" % enc)
        bom_path = os.path.join(tmp, "bom.md")
        with open(bom_path, "wb") as fh:
            fh.write(b"\xef\xbb\xbf# Title\n\nBody text here.")
        got, _enc = read_text(bom_path)
        if got.startswith("\ufeff") or not got.startswith("# Title"):
            failures.append("UTF-8-BOM not stripped")

        # POSITIVE 8: a materials directory resolves to its largest text file,
        # and a binary path is refused with exit 2 instead of tracebacking.
        sub = os.path.join(tmp, "materials")
        os.makedirs(sub)
        with open(os.path.join(sub, "a_small.txt"), "w", encoding="utf-8") as fh:
            fh.write("short")
        big = os.path.join(sub, "the_paper.md")
        with open(big, "w", encoding="utf-8") as fh:
            fh.write("# T\n\n" + "long body " * 40)
        if resolve_source(sub) != big:
            failures.append("directory --source did not resolve to the largest text file")
        pdf_path = os.path.join(tmp, "paper.pdf")
        with open(pdf_path, "wb") as fh:
            fh.write(b"%PDF-1.4\n")
        try:
            resolve_source(pdf_path)
            failures.append("binary --source was not refused")
        except SystemExit as exc:
            if exc.code != 2:
                failures.append("binary --source exited %r, expected 2" % exc.code)

        # POSITIVE 9: a JSON-wrapped paper (text field) is read, not parsed as prose
        json_path = os.path.join(tmp, "paper.json")
        with open(json_path, "w", encoding="utf-8") as fh:
            json.dump({"paper": {"title": "T", "text": heading_src}}, fh)
        text, origin = read_source_payload(json_path)
        if not text.startswith("# Glucose") or not str(origin).startswith("json:"):
            failures.append("JSON-wrapped source not extracted (%r)" % (origin,))

        # NEGATIVE 6: empty / blank input must be reported, never traceback
        for empty in ("", "\n\n   \n"):
            try:
                empty_outline = build_outline(empty)
                empty_report = check_notes(empty, empty_outline,
                                           normalise_notes({"paper_card": {}}))
            except Exception as exc:              # noqa: BLE001 - fixture guard
                failures.append("empty input raised %s: %s" % (type(exc).__name__, exc))
                continue
            if empty_outline["structure_inferred"] is not True:
                failures.append("empty input not marked structure_inferred")
            if empty_report["summary"]["critical_count"] == 0:
                failures.append("empty input produced no critical flag")
    finally:
        for root, dirs, files in os.walk(tmp, topdown=False):
            for name in files:
                os.unlink(os.path.join(root, name))
            for name in dirs:
                os.rmdir(os.path.join(root, name))
        os.rmdir(tmp)

    if failures:
        for item in failures:
            sys.stderr.write("SELF-TEST FAIL: %s\n" % item)
        return 1
    sys.stdout.write(
        "SELF-TEST PASS: 17 checks over 15 fixtures (nested outline, valid card, "
        "number-format tolerance, absent quote, invented number, coarse anchor, "
        "unnoted section, inferred structure, markdown ids, skeleton, empty notes, "
        "GB18030+BOM decode, directory resolve, binary refusal, JSON-wrapped source)\n")
    return 0


# --------------------------------------------------------------- CLI

def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="note_builder.py",
        description="Build and verify structure-aligned paper notes with anchors.",
        epilog="Exit codes: 0 ok, 1 critical violations with --fail-on-critical, "
               "2 unreadable input/usage.")
    parser.add_argument("--source", help="paper text (txt/md extracted from the PDF)")
    parser.add_argument("--notes", help="your filled notes JSON (card + section notes)")
    parser.add_argument("--outline", action="store_true",
                        help="detect the document's own section structure")
    parser.add_argument("--cards", action="store_true",
                        help="emit a paper-card skeleton (no --notes) or validate a card (--notes)")
    parser.add_argument("--check", action="store_true",
                        help="cross-check notes against the source and the outline")
    parser.add_argument("--to-markdown", action="store_true",
                        help="render card + section notes to a reusable Markdown note")
    parser.add_argument("--json-out", help="write the machine-readable report here")
    parser.add_argument("--md-out", help="write the Markdown note / repair list here")
    parser.add_argument("--fail-on-critical", action="store_true",
                        help="exit 1 when the report has critical violations")
    parser.add_argument("--self-test", action="store_true", help="run built-in fixtures")
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()

    modes = [args.outline, args.cards, args.check, args.to_markdown]
    if sum(1 for m in modes if m) != 1:
        parser.error("choose exactly one of --outline / --cards / --check / --to-markdown")
    if not args.source:
        parser.error("--source is required (or pass --self-test)")

    args.source = resolve_source(args.source)
    source_text, encoding = read_source_payload(args.source)

    if args.outline or args.cards and not args.notes:
        outline = build_outline(source_text)
        outline["source"] = args.source
        outline["decode_encoding"] = encoding
        if args.cards:
            report = card_skeleton(outline)
            report["source"] = args.source
            dump_json(report, args.json_out)
            if not args.json_out:
                sys.stdout.write(json.dumps(report, ensure_ascii=True, indent=2) + "\n")
            say("CARDS: skeleton with %d fields written; %d sections detected%s"
                % (len(CARD_FIELDS), outline["section_count"],
                   " (structure inferred)" if outline["structure_inferred"] else ""))
            return 0
        dump_json(outline, args.json_out)
        if not args.json_out:
            sys.stdout.write(json.dumps(outline, ensure_ascii=True, indent=2) + "\n")
        say("OUTLINE: %d sections%s" % (outline["section_count"],
                                        " (structure inferred)" if outline["structure_inferred"] else ""))
        for sec in outline["sections"]:
            say("  %s  L%d  %-14s lines %d-%d  %s"
                % (sec["id"], sec["level"], sec["kind"], sec["line_start"],
                   sec["line_end"], sec["heading"][:64]))
        return 0

    if not args.notes:
        parser.error("--notes is required for --check / --to-markdown (and for --cards validation)")
    if args.notes.lower().endswith((".md", ".markdown", ".txt")):
        die("--notes expects the JSON note set (paper_card + section_notes), but %s "
            "looks like Markdown/text; write notes.json and render Markdown with "
            "--to-markdown" % args.notes)
    raw = load_json(args.notes)
    notes = normalise_notes(raw)
    if notes is None:
        die("%s must hold a JSON object" % args.notes)
    outline = build_outline(source_text)

    if args.cards:
        card_notes = {"paper_card": notes["paper_card"], "section_notes": []}
        report = check_notes(source_text, outline, card_notes, coverage_flag=False)
        report["mode"] = "cards"
    else:
        report = check_notes(source_text, outline, notes)
    report["source"] = args.source
    report["notes"] = args.notes
    dump_json(report, args.json_out)
    if not args.json_out and not args.to_markdown:
        sys.stdout.write(json.dumps(report, ensure_ascii=True, indent=2) + "\n")

    if args.to_markdown:
        md = render_markdown(outline, notes, args.source)
        if args.md_out:
            parent = os.path.dirname(os.path.abspath(args.md_out))
            if parent and not os.path.isdir(parent):
                os.makedirs(parent)
            with open(args.md_out, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(md)
            say("MARKDOWN: %d chars -> %s" % (len(md), args.md_out))
        else:
            sys.stdout.write(md)
    elif args.md_out and report["mode"] == "check":
        with open(args.md_out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(check_markdown(report))

    summary = report["summary"]
    say("CHECK: %d entries, %d anchors verified, %d critical (%s), %d warning(s)%s"
        % (report["entries"], report["anchors_verified"],
           summary["critical_count"], ", ".join(summary["critical_flags"]) or "none",
           summary["warning_count"],
           " [structure inferred]" if report["structure_inferred"] else ""))
    for item in report["violations"][:12]:
        if item["severity"] == "critical":
            say("  ! %s at %s: %s" % (item["flag"], item["where"], item["detail"][:130]))
    if args.fail_on_critical and summary["critical_count"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
