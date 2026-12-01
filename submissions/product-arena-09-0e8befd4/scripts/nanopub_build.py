#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""nanopub_build.py -- assertion-level nanopublications from a real paper.

Why this tool exists
--------------------
A "nanopublication" deliverable fails in ways that are visible only if you look
at the structure, not the prose:

  1. one field carries a whole paragraph, so nothing in it can be judged true or
     false on its own (`compound_assertion`);
  2. the evidence quote is a page of text, or a paraphrase, so it neither proves
     the claim nor can be located (`evidence_too_long`, `evidence_quote_absent`);
  3. the qualifier that made the claim true ("in vitro", "tended to", "only at
     10 nM") is trimmed away (`missing_condition`);
  4. an interpretation is labelled as a direct finding (`analysis_without_
     inference_flag`);
  5. the provenance chain is a paper title with no authors, year or locator, so
     nobody can get back to the source (`missing_provenance`);
  6. the export is prose in JSON clothing: not machine-parseable as a graph.

This tool does the mechanical part: validate an assertion set against those
rules, emit a deterministic TriG nanopublication skeleton (assertion /
provenance / publication information / head graphs) **plus** a plain JSON export
that any downstream program can parse, deduplicate near-identical assertions,
and report coverage statistics so the model can see what it missed.

It never writes claims for you and never reads the paper for meaning: the model
supplies the assertions, the script decides whether each one is checkable,
located, qualified and machine-readable.

Usage
-----
  python3 nanopub_build.py --input assertions.json --source paper.txt --validate
  python3 nanopub_build.py --input assertions.json --source paper.txt \
          --validate --stats --dedupe --json-out export.json --trig out.trig
  python3 nanopub_build.py --self-test

Exit codes
----------
  0  ran (violations are data, reported in the JSON, unless --fail-on-critical)
  1  critical violations found AND --fail-on-critical was passed
  2  unreadable/missing input, invalid JSON, or a usage error

Standard library only (Python 3.8+): `json` plus hand-written TriG, no rdflib, no
network. Machine-readable output is deterministic (sorted keys, no timestamps,
content-addressed ids), so two runs on the same input are byte-identical.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile

# --------------------------------------------------------------- vocabularies

CONFIDENCE_BANDS = ("high", "medium", "low")
ASSERTION_TYPES = ("direct", "inferred")
POLARITIES = ("positive", "negative", "neutral", "uncertain")

# Controlled relation classes. Only used to detect compound assertions and to
# map a free-text predicate onto a relation IRI when it is unambiguous.
RELATION_GROUPS = {
    "increase": ("increase", "increased", "increases", "rise", "rises", "rose",
                 "risen", "higher", "elevate", "elevated", "raise", "raised",
                 "grow", "grew", "up-regulate", "upregulated", "gain", "gained"),
    "decrease": ("decrease", "decreased", "decreases", "reduce", "reduced",
                 "reduces", "lower", "lowered", "fall", "falls", "fell",
                 "fallen", "decline", "declined", "down-regulate",
                 "downregulated", "attenuate", "attenuated", "loss", "lost"),
    "inhibit": ("inhibit", "inhibited", "inhibits", "suppress", "suppressed",
                "suppresses", "block", "blocked", "blocks", "antagonise",
                "antagonize", "impair", "impaired"),
    "activate": ("activate", "activated", "activates", "induce", "induced",
                 "induces", "stimulate", "stimulated", "promote", "promoted",
                 "enhance", "enhanced"),
    "no_change": ("unchanged", "no change", "did not differ", "did not change",
                  "comparable", "similar", "stable", "remained"),
    "association": ("associated", "association", "correlated", "correlation",
                    "related", "predicts", "predicted", "co-occur"),
    "causation": ("causes", "caused", "leads to", "led to", "results in",
                  "resulted in", "drives", "drove", "due to", "because of"),
}
# Predicate -> relation class, for the RDF export only.
PREDICATE_CLASS = {
    "inhibit": "inhibit", "inhibits": "inhibit", "suppress": "inhibit",
    "activate": "activate", "activates": "activate", "induce": "activate",
    "increase": "increase", "increases": "increase", "raise": "increase",
    "decrease": "decrease", "decreases": "decrease", "reduce": "decrease",
    "lower": "decrease", "associate": "association",
    "associated with": "association", "correlate": "association",
    "cause": "causation", "causes": "causation", "unchanged": "no_change",
}

# Qualifiers that change what a claim means. Dropping one is a truncation.
# Approximations and hedges (belong in the text, checked by the truncation rule):
HEDGE_TERMS = (
    "may", "might", "could", "possibly", "potentially", "tended to", "tend to",
    "appears to", "appear to", "suggests", "suggest", "likely", "probably",
    "approximately", "about", "up to", "at most", "at least",
    "partially", "in part", "not significant", "non-significant",
    "n.s.", "slight", "slightly", "modest", "modestly",
    "可能", "或许", "倾向于", "略有", "约", "未见显著",
)
# Scope qualifiers: they name the condition under which the claim holds, so they
# must be reflected in conditions[] rather than only in the sentence.
SCOPE_TERMS = (
    "in vitro", "in vivo", "ex vivo", "in mice", "in rats", "in humans",
    "in cells", "only", "under", "when", "at 37", "dose-dependent",
    "仅在", "仅", "体外", "体内", "小鼠", "大鼠", "细胞", "部分",
)
# Wording that turns a finding into an interpretation. If the assertion uses it
# but is typed `direct`, the provenance is wrong.
INFERENCE_MARKERS = (
    "therefore", "thus", "hence", "implies", "suggests that", "suggesting",
    "indicates that", "consistent with", "supports the hypothesis",
    "we conclude", "we infer", "demonstrates that", "confirms that",
    "establishes that", "it is likely", "probably", "explained by",
    "表明", "提示", "说明", "因此", "可见", "推测", "据此", "由此可见",
)

# Namespaces (kept identical in TriG and in the JSON export).
NP = "http://www.nanopub.org/nschema#"
PROV = "http://www.w3.org/ns/prov#"
DCTERMS = "http://purl.org/dc/terms/"
XSD = "http://www.w3.org/2001/XMLSchema#"
PREFIXES = (("np", NP), ("prov", PROV), ("dcterms", DCTERMS), ("xsd", XSD))

MAX_QUOTE = 400          # chars; beyond this it is not a minimal evidence span
DEDUPE_THRESHOLD = 0.85  # token Jaccard above which two assertions are near-dupes

_NUM = re.compile(r"(?<![A-Za-z0-9.])\d+(?:[.,]\d+)*(?![A-Za-z0-9])")
_CONJ = re.compile(r";|；|\bwhereas\b|\bwhile\b|\bbut\b|,\s*and\b|\band\b", re.I)
_WS = re.compile(r"\s+")
_QUOTE_MAP = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
    "\u2013": "-", "\u2014": "-", "\u2212": "-", "\u00a0": " ", "\ufeff": "",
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
    sys.stderr.write("nanopub_build: %s\n" % message)
    raise SystemExit(code)


def say(message):
    sys.stdout.write(message.encode("ascii", "backslashreplace").decode("ascii") + "\n")


def read_text(path):
    """Return (text, encoding). UTF-8 / BOM / GB18030, latin-1 as documented last resort."""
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
    sys.stderr.write("nanopub_build: %s is not UTF-8/GB18030; latin-1 fallback\n" % path)
    return raw.decode("latin-1"), "latin-1 (lossy fallback)"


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
    return _WS.sub(" ", str(text).translate(_QUOTE_MAP)).strip().casefold()


def canon_loose(text):
    return re.sub(r"[\W_]+", "", canon(text), flags=re.UNICODE)


def verify_quote(quote, source_text):
    """(found, how): whitespace-normalised substring, then punctuation, then ellipsis parts.

    A minimal span may cut mid-sentence, so a trailing sentence punctuation mark on
    the quote is treated as a boundary artefact ("boundary"), not a paraphrase.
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


def token_set(text):
    low = str(text).casefold()
    words = {w for w in re.findall(r"[a-z][a-z\-]{2,}", low) if w not in _STOP}
    cjk = []
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", low):
        cjk.extend(run[i:i + 2] for i in range(len(run) - 1))
    return words | set(cjk)


def jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / float(len(a | b))


def _group_regex(words):
    parts = sorted({re.escape(w) for w in words}, key=len, reverse=True)
    return re.compile(r"(?<![a-z])(?:%s)(?![a-z])" % "|".join(parts), re.I)


_RELATION_RES = {group: _group_regex(words) for group, words in RELATION_GROUPS.items()}


def relation_groups_in(text):
    """Return {group: [matched words]} for every relation class present."""
    found = {}
    for group, pattern in _RELATION_RES.items():
        hits = sorted({m.group(0).casefold() for m in pattern.finditer(text or "")})
        if hits:
            found[group] = hits
    return found


def hedge_terms_in(text):
    found = set()
    low = text or ""
    for term in HEDGE_TERMS:
        if term.isascii():
            # "May 2020" is a month, not a hedge.
            flags = 0 if term in ("may", "might") else re.I
            if re.search(r"(?<![A-Za-z])%s(?![A-Za-z])" % re.escape(term), low, flags):
                found.add(term)
        elif term in low:
            found.add(term)
    return found


def scope_terms_in(text):
    found = set()
    low = text or ""
    for term in SCOPE_TERMS:
        if term.isascii():
            if re.search(r"(?<![A-Za-z])%s(?![A-Za-z])" % re.escape(term), low, re.I):
                found.add(term)
        elif term in low:
            found.add(term)
    return found


def qualifier_terms_in(text):
    return hedge_terms_in(text) | scope_terms_in(text)


def inference_terms_in(text):
    low = (text or "").casefold()
    return {term for term in INFERENCE_MARKERS if term.casefold() in low}


# --------------------------------------------------------------- input model

_ASSERTION_LIST_KEYS = ("assertions", "assertion_set", "claims", "statements")
_SOURCE_KEYS = ("source", "paper", "metadata", "provenance")
_SKIP_KEYS = {"id", "section", "page_or_line", "page", "line", "locator"}


def normalise_assertion(raw, index):
    """Tolerate field-name variants; return one internal assertion dict."""
    if isinstance(raw, str):
        raw = {"text": raw}
    if not isinstance(raw, dict):
        raw = {}
    get = raw.get
    evidence = get("evidence") or get("support") or get("evidence_span") or {}
    if isinstance(evidence, str):
        evidence = {"quote": evidence}
    if not isinstance(evidence, dict):
        evidence = {}
    conditions = get("conditions") or get("qualifiers") or get("scope") or []
    if isinstance(conditions, str):
        conditions = [conditions]
    elif not isinstance(conditions, list):
        conditions = []
    polarity = str(get("polarity") or get("negated") and "negative" or "positive").strip().lower()
    if polarity in ("pos", "yes", "true"):
        polarity = "positive"
    if polarity in ("neg", "no", "false"):
        polarity = "negative"
    atype = str(get("type") or get("assertion_type") or get("kind") or "direct").strip().lower()
    if atype in ("analysis", "inference", "derived", "interpretation"):
        atype = "inferred"
    return {
        "index": index,
        "id": str(get("id") or get("assertion_id") or "a%d" % (index + 1)).strip(),
        "text": str(get("text") or get("claim") or get("statement") or "").strip(),
        "subject": str(get("subject") or get("s") or get("entity") or "").strip(),
        "predicate": str(get("predicate") or get("p") or get("relation") or "").strip(),
        "object": str(get("object") or get("o") or get("value") or "").strip(),
        "polarity": polarity,
        "conditions": [str(c).strip() for c in conditions if str(c).strip()],
        "confidence": str(get("confidence") or get("certainty") or "").strip().lower(),
        "type": atype,
        "evidence": {
            "quote": str(evidence.get("quote") or evidence.get("text")
                         or evidence.get("span") or "").strip(),
            "section": str(evidence.get("section") or evidence.get("section_id") or "").strip(),
            "page_or_line": str(evidence.get("page_or_line") or evidence.get("page")
                                or evidence.get("line") or evidence.get("locator") or "").strip(),
        },
        "inference_note": str(get("inference_note") or get("rationale") or "").strip(),
    }


def normalise_input(raw):
    """Return (assertions, source_meta). Accepts list, dict, or nested shapes."""
    if isinstance(raw, list):
        return [normalise_assertion(a, i) for i, a in enumerate(raw)], {}
    if not isinstance(raw, dict):
        die("input must be a JSON object or a list of assertions")
    items = None
    for key in _ASSERTION_LIST_KEYS:
        if isinstance(raw.get(key), list):
            items = raw[key]
            break
    if items is None:
        nested = raw.get("nanopub") or raw.get("record") or {}
        if isinstance(nested, dict):
            for key in _ASSERTION_LIST_KEYS:
                if isinstance(nested.get(key), list):
                    items = nested[key]
                    break
    if items is None:
        items = []
    source = {}
    for key in _SOURCE_KEYS:
        if isinstance(raw.get(key), dict):
            source = dict(raw[key])
            break
    source.setdefault("case_id", raw.get("case_id") or raw.get("caseId") or "")
    return [normalise_assertion(a, i) for i, a in enumerate(items)], source


# --------------------------------------------------------------- validation

def _violation(flag, severity, where, detail, value=None):
    item = {"flag": flag, "severity": severity, "where": where, "detail": detail}
    if value is not None:
        item["value"] = value
    return item


def detect_compound(text):
    """Return (groups, reason) when one assertion carries two independent claims."""
    groups = relation_groups_in(text)
    if len(groups) >= 2:
        return sorted(groups), "two relation classes in one assertion: %s" % ", ".join(sorted(groups))
    segments = [s.strip() for s in _CONJ.split(text or "") if s and s.strip()]
    with_relation = [s for s in segments if relation_groups_in(s)]
    with_both = [s for s in with_relation if _NUM.search(s)]
    if len(with_relation) >= 2 and len(with_both) >= 2:
        return sorted(groups), ("two clauses, each with its own relation and number, "
                                "joined by a conjunction")
    return None, None


def check_assertion(a, source_text):
    """All per-assertion violations, in a fixed order."""
    out = []
    where = "assertions[%d]%s" % (a["index"], (" id=%s" % a["id"]) if a["id"] else "")
    if not a["text"]:
        out.append(_violation("missing_text", "critical", where,
                              "assertion has no text field"))
    if not (a["subject"] and a["predicate"] and a["object"]):
        out.append(_violation(
            "missing_spo", "critical", where,
            "subject/predicate/object must all be present (got subject=%r predicate=%r "
            "object=%r); without the triple the claim cannot be mapped or compared"
            % (a["subject"], a["predicate"], a["object"])))
    if a["polarity"] not in POLARITIES:
        out.append(_violation("invalid_polarity", "warning", where,
                              "polarity %r is not one of %s"
                              % (a["polarity"], "/".join(POLARITIES))))
    if a["type"] not in ASSERTION_TYPES:
        out.append(_violation("invalid_type", "warning", where,
                              "type %r is not direct|inferred" % a["type"]))
    if a["confidence"] and a["confidence"] not in CONFIDENCE_BANDS:
        out.append(_violation("invalid_confidence", "warning", where,
                              "confidence %r is not high|medium|low" % a["confidence"]))

    evidence = a["evidence"]
    if not evidence["quote"]:
        out.append(_violation("missing_evidence", "critical", where,
                              "no evidence.quote: an assertion without a supporting span "
                              "is an opinion, not a nanopublication"))
    if not (evidence["section"] or evidence["page_or_line"]):
        out.append(_violation(
            "missing_provenance", "critical", where,
            "evidence has neither section nor page_or_line, so the quote cannot be "
            "located in the source"))

    if evidence["quote"]:
        quote = evidence["quote"]
        if len(quote) > MAX_QUOTE:
            out.append(_violation(
                "evidence_too_long", "critical", where,
                "evidence quote is %d chars (limit %d): it is a passage, not a minimal "
                "supporting span" % (len(quote), MAX_QUOTE)))
        if source_text is not None:
            found, how = verify_quote(quote, source_text)
            if not found:
                out.append(_violation(
                    "evidence_quote_absent", "critical", where,
                    "evidence quote does not occur in --source (whitespace-normalised)"))
            elif how not in ("whitespace", "boundary"):
                out.append(_violation(
                    "evidence_normalised", "warning", where,
                    "quote matched only after %s normalisation; prefer a verbatim span" % how))

    # --- compound ------------------------------------------------------
    groups, reason = detect_compound(a["text"])
    if groups is not None:
        out.append(_violation(
            "compound_assertion", "critical", where,
            "one assertion carries more than one independently checkable claim: %s. "
            "Split it so each assertion can be true or false on its own" % reason,
            value=groups))

    # --- truncated qualification ---------------------------------------
    text_quals = qualifier_terms_in(a["text"] + " " + " ".join(a["conditions"]))
    scopes = scope_terms_in(a["text"])
    if not a["conditions"] and scopes:
        out.append(_violation(
            "missing_condition", "critical", where,
            "assertion text is scoped by %s but conditions[] is empty: record the "
            "scope that makes the claim true" % ", ".join(sorted(scopes))))
    dropped = sorted(qualifier_terms_in(evidence["quote"]) - text_quals)
    if dropped:
        out.append(_violation(
            "missing_condition", "critical", where,
            "the evidence qualifies the claim with %s but the assertion text drops it: "
            "that is a truncation, not a summary" % ", ".join(dropped),
            value=dropped))

    # --- analysis typed as a direct finding ----------------------------
    if a["type"] != "inferred":
        markers = inference_terms_in(a["text"])
        quoted = inference_terms_in(evidence["quote"])
        added = sorted(markers - quoted)
        if added:
            out.append(_violation(
                "analysis_without_inference_flag", "critical", where,
                "text argues %s but type=%r; an interpretation must be typed "
                "'inferred' and say what it was inferred from"
                % (", ".join(added), a["type"])))
    return out


def find_duplicates(assertions, threshold=DEDUPE_THRESHOLD):
    pairs = []
    for i in range(len(assertions)):
        for j in range(i + 1, len(assertions)):
            a, b = assertions[i], assertions[j]
            ta, tb = token_set(a["text"]), token_set(b["text"])
            score = 1.0 if canon(a["text"]) == canon(b["text"]) and a["text"] else jaccard(ta, tb)
            if canon(a["text"]) and canon(a["text"]) == canon(b["text"]):
                kind = "exact"
            elif score >= threshold:
                kind = "near"
            else:
                continue
            pairs.append({"a": a["id"], "b": b["id"], "jaccard": round(score, 3),
                          "kind": kind})
    pairs.sort(key=lambda p: (-p["jaccard"], p["a"], p["b"]))
    return pairs


def validate(assertions, source_meta, source_text):
    violations = []
    seen_ids, seen_text = {}, {}
    for a in assertions:
        violations.extend(check_assertion(a, source_text))
        if a["id"] in seen_ids:
            violations.append(_violation(
                "duplicate_id", "critical", "assertions[%d]" % a["index"],
                "id %r already used by assertions[%d]" % (a["id"], seen_ids[a["id"]])))
        else:
            seen_ids[a["id"]] = a["index"]
        key = canon(a["text"])
        if key and key in seen_text:
            violations.append(_violation(
                "duplicate_assertion", "critical", "assertions[%d]" % a["index"],
                "text is identical to assertions[%d] (%s); merge instead of padding"
                % (seen_text[key], assertions[seen_text[key]]["id"])))
        elif key:
            seen_text[key] = a["index"]
    for pair in find_duplicates(assertions):
        if pair["kind"] == "near":
            violations.append(_violation(
                "near_duplicate_assertion", "warning", "assertions",
                "%s and %s have token Jaccard %.2f: near-duplicates, merge them"
                % (pair["a"], pair["b"], pair["jaccard"]),
                value=[pair["a"], pair["b"]]))

    if not assertions:
        violations.append(_violation("empty_assertion_set", "critical", "assertions",
                                     "no assertions supplied; nothing to publish"))

    missing = [key for key in ("title", "authors", "year")
               if source_meta.get(key) in (None, "", [], {})]
    if missing:
        violations.append(_violation(
            "provenance_incomplete", "critical", "source",
            "source metadata missing %s: the provenance chain cannot be walked back to "
            "the paper" % ", ".join(missing)))

    critical = [v for v in violations if v["severity"] == "critical"]
    warnings = [v for v in violations if v["severity"] != "critical"]
    return {
        "tool": "nanopub_build.py",
        "mode": "validate",
        "quote_check": "against --source" if source_text is not None else "skipped (no --source)",
        "assertions": len(assertions),
        "summary": {
            "critical_count": len(critical),
            "warning_count": len(warnings),
            "critical_flags": sorted({v["flag"] for v in critical}),
            "warning_flags": sorted({v["flag"] for v in warnings}),
        },
        "violations": critical + warnings,
    }


# --------------------------------------------------------------- stats

def compute_stats(assertions):
    by_confidence, by_type, by_polarity, by_section, predicates = {}, {}, {}, {}, {}
    lengths = []
    with_conditions = 0
    for a in assertions:
        band = a["confidence"] or "unset"
        by_confidence[band] = by_confidence.get(band, 0) + 1
        by_type[a["type"] or "unset"] = by_type.get(a["type"] or "unset", 0) + 1
        by_polarity[a["polarity"] or "unset"] = by_polarity.get(a["polarity"] or "unset", 0) + 1
        section = a["evidence"]["section"] or "(no section)"
        by_section[section] = by_section.get(section, 0) + 1
        predicate = a["predicate"] or "(none)"
        predicates[predicate] = predicates.get(predicate, 0) + 1
        if a["conditions"]:
            with_conditions += 1
        lengths.append(len(a["evidence"]["quote"] or ""))
    lengths.sort()

    def pct(n):
        return round(100.0 * n / len(assertions), 1) if assertions else 0.0

    return {
        "total": len(assertions),
        "by_confidence": by_confidence,
        "by_type": by_type,
        "by_polarity": by_polarity,
        "by_section": by_section,
        "top_predicates": dict(sorted(predicates.items(),
                                      key=lambda kv: (-kv[1], kv[0]))[:12]),
        "with_conditions": with_conditions,
        "without_conditions": len(assertions) - with_conditions,
        "condition_coverage_pct": pct(with_conditions),
        "inferred_pct": pct(by_type.get("inferred", 0)),
        "evidence_quote_chars": {
            "min": lengths[0] if lengths else 0,
            "median": lengths[len(lengths) // 2] if lengths else 0,
            "max": lengths[-1] if lengths else 0,
        },
        "sections_covered": sorted(by_section),
    }


# --------------------------------------------------------------- graph export

def _hash16(payload):
    blob = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _source_uri(source):
    doi = str(source.get("doi") or "").strip()
    if doi:
        return "https://doi.org/%s" % re.sub(r"^https?://(dx\.)?doi\.org/", "", doi)
    key = "%s|%s|%s" % (source.get("title") or "", source.get("year") or "",
                        source.get("version") or "")
    return "urn:source:" + _hash16(key)


def _triple(subject, predicate, obj):
    return {"subject": subject, "predicate": predicate, "object": obj}


def _iri(value):
    return {"iri": value}


def _literal(value, datatype=None):
    item = {"literal": str(value)}
    if datatype:
        item["datatype"] = datatype
    return item


def build_nanopub(a, source):
    """One nanopublication per assertion: 4 named graphs, content-addressed ids."""
    source_uri = _source_uri(source)
    seed = {
        "assertion": {k: a[k] for k in ("text", "subject", "predicate", "object",
                                        "polarity", "conditions", "confidence", "type")},
        "evidence": a["evidence"],
        "source": source_uri,
    }
    digest = _hash16(seed)
    np_id = "urn:nanopub:np-%s" % digest
    claim = "%s#claim" % np_id
    graphs = {
        "head": "%s#head" % np_id,
        "assertion": "%s#assertion" % np_id,
        "provenance": "%s#provenance" % np_id,
        "publication_info": "%s#pubinfo" % np_id,
    }
    activity = "%s#activity" % np_id

    head = [
        _triple(np_id, NP + "hasAssertion", _iri(graphs["assertion"])),
        _triple(np_id, NP + "hasProvenance", _iri(graphs["provenance"])),
        _triple(np_id, NP + "hasPublicationInfo", _iri(graphs["publication_info"])),
        _triple(np_id, "http://www.w3.org/1999/02/22-rdf-syntax-ns#type",
                _iri(NP + "Nanopublication")),
    ]
    assertion = [
        _triple(claim, "http://www.w3.org/1999/02/22-rdf-syntax-ns#type",
                _iri(NP + "Assertion")),
        _triple(claim, "urn:nanopub:vocab#subject", _literal(a["subject"])),
        _triple(claim, "urn:nanopub:vocab#predicate", _literal(a["predicate"])),
        _triple(claim, "urn:nanopub:vocab#object", _literal(a["object"])),
        _triple(claim, "urn:nanopub:vocab#polarity", _literal(a["polarity"])),
        _triple(claim, "urn:nanopub:vocab#confidence", _literal(a["confidence"] or "unset")),
        _triple(claim, "urn:nanopub:vocab#assertionType", _literal(a["type"])),
        _triple(claim, "urn:nanopub:vocab#statement", _literal(a["text"])),
        _triple(claim, "urn:nanopub:vocab#evidenceQuote", _literal(a["evidence"]["quote"])),
        _triple(claim, "urn:nanopub:vocab#evidenceSection", _literal(a["evidence"]["section"])),
        _triple(claim, "urn:nanopub:vocab#evidenceLocator",
                _literal(a["evidence"]["page_or_line"])),
    ]
    relation = PREDICATE_CLASS.get(canon(a["predicate"]))
    if relation:
        assertion.append(_triple(claim, "urn:nanopub:vocab#relation", _iri(
            "urn:nanopub:relation:%s" % relation)))
    for condition in a["conditions"]:
        assertion.append(_triple(claim, "urn:nanopub:vocab#condition", _literal(condition)))

    provenance = [
        _triple(claim, PROV + "wasDerivedFrom", _iri(source_uri)),
        _triple(claim, PROV + "wasGeneratedBy", _iri(activity)),
        _triple(activity, "http://www.w3.org/1999/02/22-rdf-syntax-ns#type",
                _iri(PROV + "Activity")),
        _triple(activity, PROV + "used", _iri(source_uri)),
    ]
    authors = source.get("authors") or []
    if isinstance(authors, str):
        authors = [authors]
    for author in authors:
        if str(author).strip():
            provenance.append(_triple(activity, PROV + "wasAssociatedWith",
                                      _literal(str(author).strip())))

    publication_info = [
        _triple(np_id, DCTERMS + "title", _literal(source.get("title") or "")),
        _triple(np_id, NP + "hasAssertion", _iri(graphs["assertion"])),
    ]
    for author in authors:
        if str(author).strip():
            publication_info.append(_triple(np_id, DCTERMS + "creator",
                                            _literal(str(author).strip())))
    if source.get("year") not in (None, ""):
        publication_info.append(_triple(np_id, DCTERMS + "created",
                                        _literal(source["year"], XSD + "gYear")))
    if source.get("doi"):
        publication_info.append(_triple(np_id, DCTERMS + "identifier",
                                        _literal(_source_uri(source))))
    if source.get("version"):
        publication_info.append(_triple(np_id, DCTERMS + "hasVersion",
                                        _literal(source["version"])))

    return {
        "id": np_id,
        "assertion_id": a["id"],
        "graphs": graphs,
        "claim_node": claim,
        "source_uri": source_uri,
        "triples": {
            "head": head,
            "assertion": assertion,
            "provenance": provenance,
            "publication_info": publication_info,
        },
    }


def _trig_iri(iri):
    for prefix, ns in PREFIXES:
        if iri.startswith(ns):
            return "%s:%s" % (prefix, iri[len(ns):])
    return "<%s>" % iri


def _trig_term(obj):
    if "iri" in obj:
        return _trig_iri(obj["iri"])
    value = obj.get("literal", "")
    escaped = (value.replace("\\", "\\\\").replace('"', '\\"')
               .replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t"))
    escaped = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", escaped)
    if obj.get("datatype"):
        return '"%s"^^%s' % (escaped, _trig_iri(obj["datatype"]))
    return '"%s"' % escaped


GRAPH_ORDER = ("head", "assertion", "provenance", "publication_info")


def trig_text(nanopubs):
    lines = ["# TriG nanopublication export -- generated by nanopub_build.py",
             "# No timestamps: ids are content hashes, so re-running is byte-identical.", ""]
    for prefix, ns in PREFIXES:
        lines.append("@prefix %s: <%s> ." % (prefix, ns))
    lines.append("")
    for npb in nanopubs:
        for key in GRAPH_ORDER:
            lines.append("<%s> {" % npb["graphs"][key])
            for triple in npb["triples"][key]:
                lines.append("  %s %s %s ." % (_trig_iri(triple["subject"]),
                                               _trig_iri(triple["predicate"]),
                                               _trig_term(triple["object"])))
            lines.append("}")
            lines.append("")
    return "\n".join(lines)


def trig_balanced(text):
    """Brace balance outside literals, IRIs and comments: structural sanity check."""
    depth, in_string, in_iri, escaped, in_comment, minimum = 0, False, False, False, False, 0
    for ch in text:
        if in_comment:
            if ch == "\n":
                in_comment = False
            continue
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if in_iri:
            if ch == ">":
                in_iri = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "<":
            in_iri = True
        elif ch == "#":
            in_comment = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            minimum = min(minimum, depth)
    return depth == 0 and minimum >= 0 and not in_string and not in_iri


# --------------------------------------------------------------- self-test

def _self_test():
    import shutil
    failures = []
    tmp = tempfile.mkdtemp(prefix="nanopub_selftest_")
    try:
        source_text = (
            "Dapagliflozin lowered fasting glucose in streptozotocin-treated rats.\n"
            "Fasting glucose fell from 14.2 mmol/L to 10.8 mmol/L in the treated group, "
            "while the vehicle group rose from 14.0 mmol/L to 15.1 mmol/L over twelve weeks.\n"
            "Urinary glucose excretion increased four-fold in the treated group.\n"
            "The glucose lowering is consistent with increased urinary glucose excretion, "
            "although transporter abundance was not measured.\n"
            "Body weight did not differ between the two groups at any week of the study.\n"
            "Dapagliflozin may have reduced fasting glucose, but the effect was not significant.\n")
        source_path = os.path.join(tmp, "paper.txt")
        with open(source_path, "w", encoding="utf-8") as fh:
            fh.write(source_text)

        meta = {"title": "Dapagliflozin and renal glucose handling",
                "authors": ["Zhang S", "Doe J"], "year": 2020,
                "doi": "10.1000/example.2020.17", "file": "paper.txt", "version": "1"}

        def assertion(aid, text, subject, predicate, obj, quote, section,
                      locator="p.3 l.14", conditions=None, confidence="high",
                      atype="direct", polarity="positive"):
            return {"id": aid, "text": text, "subject": subject, "predicate": predicate,
                    "object": obj, "polarity": polarity,
                    "conditions": conditions or [], "confidence": confidence,
                    "type": atype,
                    "evidence": {"quote": quote, "section": section,
                                 "page_or_line": locator}}

        clean = [
            assertion(
                "a1", "Dapagliflozin lowered fasting glucose in streptozotocin-treated rats.",
                "dapagliflozin", "decreases", "fasting glucose",
                "Dapagliflozin lowered fasting glucose in streptozotocin-treated rats.",
                "Abstract", conditions=["streptozotocin-treated rats"]),
            assertion(
                "a2", "Fasting glucose fell from 14.2 to 10.8 mmol/L in the treated group.",
                "dapagliflozin", "decreases", "fasting glucose",
                "Fasting glucose fell from 14.2 mmol/L to 10.8 mmol/L in the treated group",
                "3 Results", conditions=["twelve weeks", "vehicle-controlled"]),
            assertion(
                "a3", "Urinary glucose excretion increased four-fold with treatment.",
                "dapagliflozin", "increases", "urinary glucose excretion",
                "Urinary glucose excretion increased four-fold in the treated group.",
                "3 Results", conditions=["treated group"]),
        ]
        clean_set = {"case_id": "fixture-pos", "source": meta, "assertions": clean}
        assertions, source_meta = normalise_input(clean_set)

        # POSITIVE 1: a clean 3-assertion set passes validation
        report = validate(assertions, source_meta, source_text)
        if report["summary"]["critical_count"]:
            failures.append("clean set flagged: %s"
                            % json.dumps([v["flag"] + ":" + v["where"]
                                          for v in report["violations"]
                                          if v["severity"] == "critical"]))

        # POSITIVE 2: TriG has the four graphs, is balanced, and is deterministic
        nanopubs = [build_nanopub(a, source_meta) for a in assertions]
        trig = trig_text(nanopubs)
        for want in ("#head", "#assertion", "#provenance", "#pubinfo"):
            if want not in trig:
                failures.append("TriG missing graph %r" % want)
        if not trig_balanced(trig):
            failures.append("TriG braces are not balanced")
        if trig_text([build_nanopub(a, source_meta) for a in assertions]) != trig:
            failures.append("TriG output is not deterministic")
        if "<urn:nanopub:np-" not in trig:
            failures.append("TriG has no urn:nanopub: ids")
        import json as _json
        try:
            _json.loads(_json.dumps(nanopubs))
        except Exception as exc:                    # noqa: BLE001 - fixture guard
            failures.append("JSON export not serialisable: %s" % exc)
        for npb in nanopubs:
            if set(npb["triples"]) != set(GRAPH_ORDER):
                failures.append("nanopub %s does not carry four graphs" % npb["id"])
            if not trig_balanced("<g> {\n%s\n}" % "\n".join(
                    "%s %s %s ." % (_trig_iri(t["subject"]), _trig_iri(t["predicate"]),
                                    _trig_term(t["object"]))
                    for t in npb["triples"]["assertion"])):
                failures.append("assertion graph of %s is not balanced" % npb["id"])

        # POSITIVE 3: an interpretation typed `inferred` is not flagged
        inferred = [assertion(
            "b1", "The glucose lowering is therefore consistent with increased excretion.",
            "dapagliflozin", "increases", "urinary glucose excretion",
            "The glucose lowering is consistent with increased urinary glucose excretion",
            "4 Discussion", atype="inferred", confidence="medium")]
        rep = validate(*normalise_input({"source": meta, "assertions": inferred}),
                       source_text=source_text)
        if "analysis_without_inference_flag" in rep["summary"]["critical_flags"]:
            failures.append("inferred analysis wrongly flagged as direct")

        # NEGATIVE 1: a compound assertion (two relations, two numbers)
        compound = [assertion(
            "c1", "Fasting glucose fell by 3.4 mmol/L and body weight rose by 12 g.",
            "dapagliflozin", "decreases", "fasting glucose",
            "Fasting glucose fell from 14.2 mmol/L to 10.8 mmol/L in the treated group",
            "3 Results")]
        rep = validate(*normalise_input({"source": meta, "assertions": compound}),
                       source_text=source_text)
        if "compound_assertion" not in rep["summary"]["critical_flags"]:
            failures.append("compound assertion not flagged: %s"
                            % rep["summary"]["critical_flags"])

        # NEGATIVE 2: an evidence quote absent from the source
        absent = [assertion(
            "d1", "Dapagliflozin abolished fasting glucose.",
            "dapagliflozin", "decreases", "fasting glucose",
            "Dapagliflozin abolished fasting glucose in every animal tested.",
            "3 Results")]
        rep = validate(*normalise_input({"source": meta, "assertions": absent}),
                       source_text=source_text)
        if "evidence_quote_absent" not in rep["summary"]["critical_flags"]:
            failures.append("absent evidence quote not flagged: %s"
                            % rep["summary"]["critical_flags"])

        # NEGATIVE 3: a 900-character "evidence" passage is not minimal
        long_quote = (source_text * 20)[:900]
        long_ev = [assertion(
            "e1", "Dapagliflozin lowered fasting glucose.",
            "dapagliflozin", "decreases", "fasting glucose", long_quote, "3 Results")]
        rep = validate(*normalise_input({"source": meta, "assertions": long_ev}),
                       source_text=source_text)
        if "evidence_too_long" not in rep["summary"]["critical_flags"]:
            failures.append("900-char quote not flagged as non-minimal: %s"
                            % rep["summary"]["critical_flags"])

        # NEGATIVE 4: a hedged quote truncated into an unhedged assertion
        trunc = [assertion(
            "f1", "Dapagliflozin reduced fasting glucose.",
            "dapagliflozin", "decreases", "fasting glucose",
            "Dapagliflozin may have reduced fasting glucose, but the effect was not significant",
            "4 Discussion", conditions=[])]
        rep = validate(*normalise_input({"source": meta, "assertions": trunc}),
                       source_text=source_text)
        if "missing_condition" not in rep["summary"]["critical_flags"]:
            failures.append("truncated qualification not flagged: %s"
                            % rep["summary"]["critical_flags"])

        # NEGATIVE 5: an analysis typed `direct` must be flagged
        analysis = [assertion(
            "g1", "The glucose lowering is therefore explained by increased excretion.",
            "dapagliflozin", "increases", "urinary glucose excretion",
            "The glucose lowering is consistent with increased urinary glucose excretion",
            "4 Discussion")]
        rep = validate(*normalise_input({"source": meta, "assertions": analysis}),
                       source_text=source_text)
        if "analysis_without_inference_flag" not in rep["summary"]["critical_flags"]:
            failures.append("analysis typed direct not flagged: %s"
                            % rep["summary"]["critical_flags"])

        # POSITIVE 4: dedupe distinguishes distinct from near-identical
        distinct = find_duplicates(assertions)
        if distinct:
            failures.append("distinct assertions reported as duplicates: %r" % distinct)
        near = [assertion(
            "h1", "Fasting glucose fell from 14.2 to 10.8 mmol/L in the treated group "
                  "after twelve weeks of treatment.",
            "dapagliflozin", "decreases", "fasting glucose",
            "Fasting glucose fell from 14.2 mmol/L to 10.8 mmol/L in the treated group",
            "3 Results", conditions=["twelve weeks"]),
            assertion(
            "h2", "Fasting glucose fell from 14.2 to 10.8 mmol/L in the treated group "
                  "after twelve weeks of daily treatment.",
            "dapagliflozin", "decreases", "fasting glucose",
            "Fasting glucose fell from 14.2 mmol/L to 10.8 mmol/L in the treated group",
            "3 Results", conditions=["twelve weeks"])]
        pairs = find_duplicates(near)
        if not pairs or pairs[0]["jaccard"] < 0.85:
            failures.append("near-duplicate pair not detected: %r" % pairs)

        # POSITIVE 5: stats count per band, type and section
        stats = compute_stats(assertions)
        if stats["by_confidence"].get("high") != 3:
            failures.append("stats confidence bands wrong: %r" % stats["by_confidence"])
        if stats["by_type"].get("direct") != 3:
            failures.append("stats type counts wrong: %r" % stats["by_type"])
        if stats["by_section"].get("3 Results") != 2:
            failures.append("stats section counts wrong: %r" % stats["by_section"])
        if stats["with_conditions"] != 3:
            failures.append("stats condition coverage wrong")

        # NEGATIVE 6: missing provenance (no locator, no source metadata)
        bare = {"case_id": "x", "assertions": [{
            "id": "i1", "text": "Body weight did not differ between groups.",
            "subject": "body weight", "predicate": "unchanged", "object": "treatment",
            "confidence": "high", "type": "direct",
            "evidence": {"quote": "Body weight did not differ between the two groups"}}]}
        rep = validate(*normalise_input(bare), source_text=source_text)
        if "missing_provenance" not in rep["summary"]["critical_flags"]:
            failures.append("missing locator/provenance not flagged: %s"
                            % rep["summary"]["critical_flags"])
        if "provenance_incomplete" not in rep["summary"]["critical_flags"]:
            failures.append("incomplete source metadata not flagged: %s"
                            % rep["summary"]["critical_flags"])

        # NEGATIVE 7: empty assertion set, no crash
        rep = validate([], {}, source_text)
        if "empty_assertion_set" not in rep["summary"]["critical_flags"]:
            failures.append("empty assertion set not flagged")

        # POSITIVE 6: a JSON export round-trips through the real CLI path
        export = {"case_id": "fixture-pos", "source": source_meta,
                  "assertions": assertions,
                  "nanopubs": nanopubs,
                  "trig": {"graphs": list(GRAPH_ORDER), "balanced": trig_balanced(trig),
                           "assertion_count": len(nanopubs)}}
        out_path = os.path.join(tmp, "export.json")
        dump_json(export, out_path)
        with open(out_path, "r", encoding="utf-8") as fh:
            reloaded = json.load(fh)
        if len(reloaded["nanopubs"]) != 3 or not reloaded["trig"]["balanced"]:
            failures.append("JSON export did not round-trip")
        trig_path = os.path.join(tmp, "out.trig")
        with open(trig_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(trig)
        with open(trig_path, "r", encoding="utf-8") as fh:
            if not trig_balanced(fh.read()):
                failures.append("written TriG file is not balanced")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if failures:
        for item in failures:
            sys.stderr.write("SELF-TEST FAIL: %s\n" % item)
        return 1
    sys.stdout.write(
        "SELF-TEST PASS: 12 checks over 11 fixtures (clean 3-assertion set, four-graph "
        "deterministic TriG, inferred analysis accepted, compound assertion, absent "
        "quote, 900-char quote, truncated qualification, analysis typed direct, "
        "near-duplicate merge, stats, missing provenance, empty set)\n")
    return 0


# --------------------------------------------------------------- CLI

def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="nanopub_build.py",
        description="Validate assertions and export deterministic TriG nanopublications.",
        epilog="Exit codes: 0 ok, 1 critical violations with --fail-on-critical, "
               "2 unreadable input/usage.")
    parser.add_argument("--input", help="assertion-set JSON (source metadata + assertions[])")
    parser.add_argument("--source", help="paper text used to verify evidence quotes")
    parser.add_argument("--validate", action="store_true", help="run the assertion checks")
    parser.add_argument("--trig", help="write the TriG nanopublication export here")
    parser.add_argument("--json-out", help="write the JSON-LD-style export here")
    parser.add_argument("--stats", action="store_true",
                        help="coverage counts per confidence, type and section")
    parser.add_argument("--dedupe", action="store_true",
                        help="report near-duplicate assertions (token Jaccard > 0.85)")
    parser.add_argument("--fail-on-critical", action="store_true",
                        help="exit 1 when critical violations exist")
    parser.add_argument("--self-test", action="store_true", help="run built-in fixtures")
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()
    if not args.input:
        parser.error("--input is required (or pass --self-test)")
    if not (args.validate or args.stats or args.dedupe or args.trig or args.json_out):
        parser.error("choose at least one of --validate / --stats / --dedupe / --trig / --json-out")

    raw = load_json(args.input)
    assertions, source_meta = normalise_input(raw)
    source_text, encoding = (None, None)
    if args.source:
        source_text, encoding = read_text(args.source)

    report = {
        "tool": "nanopub_build.py",
        "input": args.input,
        "source": args.source,
        "decode_encoding": encoding,
        "assertion_count": len(assertions),
        "source_metadata": {
            "title": source_meta.get("title") or "",
            "authors": source_meta.get("authors") or [],
            "year": source_meta.get("year") or "",
            "doi": source_meta.get("doi") or "",
            "version": source_meta.get("version") or "",
            "uri": _source_uri(source_meta),
        },
    }

    if args.validate or not (args.stats or args.dedupe or args.trig):
        report.update(validate(assertions, source_meta, source_text))
    if args.stats:
        report["stats"] = compute_stats(assertions)
    if args.dedupe or args.validate:
        report["duplicates"] = find_duplicates(assertions)

    if args.trig or args.json_out:
        nanopubs = [build_nanopub(a, source_meta) for a in assertions]
        trig = trig_text(nanopubs)
        report["nanopubs"] = nanopubs
        report["trig"] = {
            "graphs_per_nanopub": list(GRAPH_ORDER),
            "nanopublication_count": len(nanopubs),
            "balanced": trig_balanced(trig),
            "chars": len(trig),
        }
        if args.trig:
            parent = os.path.dirname(os.path.abspath(args.trig))
            if parent and not os.path.isdir(parent):
                os.makedirs(parent)
            with open(args.trig, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(trig)
            report["trig"]["path"] = args.trig
        if args.json_out:
            export = dict(report)
            export["trig_text"] = trig
            dump_json(export, args.json_out)

    if args.json_out is None:
        sys.stdout.write(json.dumps(report, ensure_ascii=True, indent=2) + "\n")

    if "summary" in report:
        summary = report["summary"]
        say("VALIDATE: %d assertions, %d critical (%s), %d warning(s); quote check %s"
            % (report["assertion_count"], summary["critical_count"],
               ", ".join(summary["critical_flags"]) or "none",
               summary["warning_count"], report["quote_check"]))
        for item in report["violations"][:12]:
            if item["severity"] == "critical":
                say("  ! %s at %s: %s" % (item["flag"], item["where"], item["detail"][:130]))
    if "stats" in report:
        stats = report["stats"]
        say("STATS: confidence=%s type=%s sections=%d conditions=%.1f%%"
            % (json.dumps(stats["by_confidence"], sort_keys=True),
               json.dumps(stats["by_type"], sort_keys=True),
               len(stats["sections_covered"]), stats["condition_coverage_pct"]))
    if args.dedupe:
        pairs = report.get("duplicates") or []
        say("DEDUPE: %d pair(s) at or above Jaccard %.2f" % (len(pairs), DEDUPE_THRESHOLD))
        for pair in pairs[:10]:
            say("  ~ %s / %s  %.2f  (%s)" % (pair["a"], pair["b"], pair["jaccard"],
                                             pair["kind"]))
    if args.trig:
        say("TRIG: %d nanopublication(s), balanced=%s -> %s"
            % (report["trig"]["nanopublication_count"],
               report["trig"]["balanced"], args.trig))

    if args.fail_on_critical and report.get("summary", {}).get("critical_count"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
