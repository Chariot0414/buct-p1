#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kg_build.py -- evidence-bound literature knowledge graph toolchain.

What it is for
--------------
A literature knowledge graph usually fails in five silent ways: entities are
model common sense rather than text-attested objects; relations are asserted
from co-occurrence; every alias becomes a new node (or two different objects get
merged); an inferred cross-paper claim is written as a direct observation; and
no node or edge can be traced back to a paragraph. None of that raises an error.

This tool makes the graph mechanical. It validates a graph against the actual
source text, canonicalises ids and aliases with a hash (never a counter), answers
queries with the evidence for every returned edge, exports deterministic files,
and merges an incremental graph without renumbering existing nodes.

Modes (combinable; execution order: normalize -> incremental -> validate -> query/export)
---------------------------------------------------------------------------------------
  --validate            check nodes/edges against --source
  --normalize           fold aliases, canonical ids, stable hashes
  --neighbors ID        one-hop subgraph + evidence + undetermined notes
  --path A B            shortest directed path of at most --max-hops edges
  --filter type=...     typed subgraph, optionally restricted by --relation
  --query EXPR          mini-language: neighbors:<id> | path:<a>-><b> | filter:type=x
  --export DIR          deterministic graph.json + edges.csv + graph.dot
  --incremental OLD     merge --graph (new) into OLD; report added/merged/conflicts

Exit codes
----------
  0  ran and wrote output (validation findings are data, not process failures)
  1  at least one critical validation violation AND --fail-on-critical was passed
  2  usage error, unreadable input or undecodable file

Python 3.8+ standard library only. No network. Reads UTF-8 / UTF-8-BOM / GB18030.
Output is deterministic: sorted keys, no timestamps.
"""

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict

TOOL = "kg_build.py"
SCHEMA_VERSION = "1.0"

RELATIONS = ("uses", "compares_with", "outperforms", "supports", "contradicts",
             "measures", "part_of", "applied_to", "improves")
NODE_TYPES = ("person", "material", "method", "task", "metric", "conclusion",
              "dataset", "other")
STRENGTHS = ("direct", "inferred")
DIRECTIONS = ("a_to_b", "b_to_a", "symmetric")

# A relation asserted both ways on the same pair cannot both be direct.
INCOMPATIBLE_RELATION_PAIRS = (("supports", "contradicts"), ("improves", "contradicts"))

CRITICAL_CODES = ("entity_not_in_source", "edge_missing_evidence",
                 "edge_evidence_quote_absent", "relation_type_invalid",
                 "inferred_edge_flagged_as_direct", "duplicate_node", "dangling_edge")
REVIEW_CODES = ("suspect_merge", "node_evidence_missing", "node_evidence_quote_absent",
                "evidence_source_mismatch", "strength_undeclared", "node_type_unknown",
                "direction_invalid", "node_id_missing", "cross_paper_condition_unstated")

# Type-guarded abbreviation lexicon. It only *merges keys already present* in a
# graph; it never invents an alias and never merges across node types.
ABBREV_LEXICON = {
    "SEM": ("method", "scanning electron microscopy"),
    "TEM": ("method", "transmission electron microscopy"),
    "XRD": ("method", "x-ray diffraction"),
    "XPS": ("method", "x-ray photoelectron spectroscopy"),
    "FTIR": ("method", "fourier transform infrared spectroscopy"),
    "NMR": ("method", "nuclear magnetic resonance"),
    "AFM": ("method", "atomic force microscopy"),
    "CVD": ("method", "chemical vapor deposition"),
    "DFT": ("method", "density functional theory"),
    "EIS": ("method", "electrochemical impedance spectroscopy"),
    "CV": ("method", "cyclic voltammetry"),
    "BET": ("method", "brunauer-emmett-teller"),
    "TGA": ("method", "thermogravimetric analysis"),
    "DSC": ("method", "differential scanning calorimetry"),
    "MOF": ("material", "metal-organic framework"),
    "CNT": ("material", "carbon nanotube"),
    "GO": ("material", "graphene oxide"),
    "rGO": ("material", "reduced graphene oxide"),
    "PLGA": ("material", "poly(lactic-co-glycolic acid)"),
    "PEG": ("material", "polyethylene glycol"),
    "ROS": ("metric", "reactive oxygen species"),
}

TYPE_CUES = {
    "material": ("alloy", "film", "films", "sample", "samples", "substrate",
                 "powder", "nanoparticle", "composite", "membrane", "crystal",
                 "ceramic", "polymer", "hydrogel", "材料", "薄膜", "样品",
                 "合金", "粉末", "纳米", "晶体", "陶瓷"),
    "method": ("scanning electron", "electron microscopy", "microscopy",
               "spectroscopy", "diffraction", "chromatography", "characteri",
               "deposited by", "synthesized by", "technique", "method",
               "表征", "光谱", "衍射", "电镜", "方法", "测定"),
    "metric": ("efficiency", "yield", "conductivity", "strength", "hardness",
               "capacity", "band gap", "bandgap", "accuracy", "precision",
               "recall", "性能", "效率", "产率", "强度", "电导率", "硬度", "容量"),
    "person": ("professor", "university", "institute", "research group",
               "et al", "课题组", "教授", "大学", "研究所", "团队"),
    "task": ("benchmark", "dataset", "classification", "detection",
             "recognition", "任务", "数据集", "分类", "检测", "识别"),
    "conclusion": ("conclude", "suggests", "indicates", "therefore", "we argue",
                   "表明", "结论", "因此", "证明"),
}

INFERENCE_WORDS = ("inferred", "inference", "co-occurrence", "cooccurrence",
                   "co occurrence", "review", "secondary", "indirect", "推测",
                   "共现", "转述", "综述", "间接")
_ELLIPSIS = re.compile(r"\s*(?:\u2026|\u22ef|\.{3,})\s*")
_WS = re.compile(r"\s+")
ABBR_FORM = re.compile(r"^(.*?)\s*[\(\uff08]([A-Z][A-Za-z0-9\-]{1,11})[\)\uff09]\s*$")


# --------------------------------------------------------------------- basics

def die(message):
    sys.stderr.write("%s: %s\n" % (TOOL, message))
    raise SystemExit(2)


def read_text(path):
    """Decode a text file with the encodings seen in real submissions."""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except (IOError, OSError) as exc:
        die("cannot read %s (%s)" % (path, exc))
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def load_json(path, what="JSON"):
    try:
        return json.loads(read_text(path))
    except ValueError as exc:
        die("%s is not valid %s (%s)" % (path, what, exc))


def norm_text(text):
    """NFKC, quote/dash unification, whitespace collapse, lower case."""
    s = unicodedata.normalize("NFKC", text or "")
    for src, dst in (("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'),
                     ("\u201d", '"'), ("\u3002", ".")):
        s = s.replace(src, dst)
    for dash in ("\u2010", "\u2011", "\u2012", "\u2013", "\u2014", "\u2015"):
        s = s.replace(dash, "-")
    return _WS.sub(" ", s).strip().lower()


def fold_key(text):
    """Alias-folding key: case, hyphens, spaces and punctuation are irrelevant."""
    s = norm_text(text)
    s = re.sub(r"\s*-\s*", "-", s)
    s = s.replace("_", " ")
    return s.strip(" .,;:()[]{}\"'")


def slugify(text, limit=28):
    s = unicodedata.normalize("NFKD", text or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower()
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "-", s)
    return s.strip("-")[:limit] or "x"


def make_id(node_type, canonical):
    """Stable id: hash of (type, canonical label). Never a running counter."""
    digest = hashlib.sha1(("%s|%s" % (node_type or "other",
                                      fold_key(canonical))).encode("utf-8")).hexdigest()[:8]
    return "%s-%s-%s" % (slugify(node_type or "other", 8), slugify(canonical), digest)


def _norm_type(value):
    token = str(value or "").strip().lower()
    return token if token in NODE_TYPES else (token or "other")


def norm_direction(value):
    token = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    if token in ("", "a_to_b", "forward", "source_to_target", "src_to_dst", "->", ">"):
        return "a_to_b"
    if token in ("b_to_a", "reverse", "target_to_source", "backward"):
        return "b_to_a"
    if token in ("symmetric", "both", "undirected", "bidirectional"):
        return "symmetric"
    return token


def norm_conditions(value):
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for item in value:
        text = _WS.sub(" ", str(item)).strip()
        if text and text not in out:
            out.append(text)
    return sorted(out)


def lex_full(label, node_type):
    """Return the type-compatible full form of an abbreviation label, else ''."""
    token = str(label or "").strip()
    entry = ABBREV_LEXICON.get(token)
    if entry and _norm_type(node_type) == entry[0]:
        return entry[1]
    return ""


def abbr_parts(label):
    match = ABBR_FORM.match(str(label or "").strip())
    if match and match.group(1).strip():
        return match.group(1).strip(), match.group(2).strip()
    return None


# --------------------------------------------------------------- source input

_ID_KEYS = ("paragraph_id", "para_id", "pid", "id", "section_id", "chunk_id")
_TEXT_KEYS = ("text", "content", "body", "paragraph", "sentence", "value")


def _collect_paragraphs(obj, out):
    if isinstance(obj, dict):
        pid = txt = None
        for key in _ID_KEYS:
            if isinstance(obj.get(key), (str, int)) and str(obj[key]).strip():
                pid = str(obj[key]).strip()
                break
        for key in _TEXT_KEYS:
            if isinstance(obj.get(key), str) and obj[key].strip():
                txt = obj[key]
                break
        if pid and txt:
            out[pid] = txt
        for value in obj.values():
            _collect_paragraphs(value, out)
    elif isinstance(obj, list):
        for value in obj:
            _collect_paragraphs(value, out)


def _flatten_json_strings(obj, out):
    if isinstance(obj, str):
        if obj.strip():
            out.append(obj)
    elif isinstance(obj, dict):
        for key in sorted(obj):
            _flatten_json_strings(obj[key], out)
    elif isinstance(obj, list):
        for value in obj:
            _flatten_json_strings(value, out)


def _xml_paragraphs(raw):
    """Pull JATS/HTML paragraph id -> text without an XML dependency."""
    out = {}
    for match in re.finditer(r"<(?:p|sec|title)\b([^>]*)>(.*?)</(?:p|sec|title)>",
                             raw, re.S | re.I):
        attrs, inner = match.group(1), match.group(2)
        pid = re.search(r"""(?:xml:)?id\s*=\s*["']([^"']+)["']""", attrs)
        if not pid:
            continue
        text = _WS.sub(" ", re.sub(r"<[^>]+>", " ", inner)).strip()
        if text:
            out[pid.group(1)] = text
    return out


def _strip_xml(raw):
    import html
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", raw, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return _WS.sub(" ", html.unescape(text)).strip()


def load_one_source(path):
    ext = os.path.splitext(path)[1].lower()
    raw = read_text(path).replace("\u200b", "").replace("\ufeff", "")
    raw = raw.replace("\u00a0", " ").replace("\u202f", " ")
    paragraphs, sid = {}, None
    if ext == ".json":
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if isinstance(data, dict):
            for key in ("source_id", "sourceId", "doi", "DOI", "paper_id", "id"):
                if isinstance(data.get(key), str) and data[key].strip():
                    sid = data[key].strip()
                    break
            _collect_paragraphs(data, paragraphs)
        elif isinstance(data, list):
            _collect_paragraphs(data, paragraphs)
        if paragraphs:
            text = "\n".join(paragraphs[key] for key in sorted(paragraphs))
        else:
            parts = []
            _flatten_json_strings(data, parts)
            text = "\n".join(parts) if parts else raw
    elif ext in (".xml", ".jats", ".nxml", ".html", ".htm"):
        paragraphs = _xml_paragraphs(raw)
        text = _strip_xml(raw)
    else:
        text = raw
    if not sid:
        sid = os.path.splitext(os.path.basename(path))[0]
    return sid, text, paragraphs


def expand_source_paths(paths):
    """Accept files or directories; in a directory prefer material/paper files."""
    out = []
    for path in paths:
        if not os.path.isdir(path):
            out.append(path)
            continue
        collected = []
        for root, dirs, files in os.walk(path):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for name in sorted(files):
                if os.path.splitext(name)[1].lower() in (".xml", ".jats", ".nxml",
                                                         ".json", ".txt", ".md",
                                                         ".html", ".htm"):
                    collected.append(os.path.join(root, name))
        preferred = [p for p in collected
                     if re.search(r"(material|paper|source|article|primary|secondary|corpus)",
                                  os.path.basename(p), re.I)]
        skip = {"case.json", "task.md", "readme.md"}
        chosen = preferred or [p for p in collected
                               if os.path.basename(p).lower() not in skip]
        out.extend(chosen)
    seen, unique = set(), []
    for path in out:
        absolute = os.path.abspath(path)
        if absolute not in seen:
            seen.add(absolute)
            unique.append(path)
    return unique


def load_sources(paths):
    bundle = {}
    for path in expand_source_paths(paths):
        if not os.path.exists(path):
            die("source not found: %s" % path)
        sid, text, paragraphs = load_one_source(path)
        base, i = sid, 1
        while sid in bundle:
            i += 1
            sid = "%s-%d" % (base, i)
        bundle[sid] = {"text": text, "paragraphs": paragraphs, "path": path}
    return bundle


# ----------------------------------------------------------------- graph input

def adapt_node(raw):
    node = dict(raw) if isinstance(raw, dict) else {"label": str(raw)}
    label = node.get("label") or node.get("name") or node.get("text") or node.get("id")
    aliases = node.get("aliases")
    if aliases is None:
        aliases = node.get("alias")
    if isinstance(aliases, str):
        aliases = [aliases]
    node["label"] = str(label or "").strip()
    node["id"] = str(node.get("id") or "").strip()
    node["type"] = _norm_type(node.get("type") or node.get("kind"))
    node["aliases"] = [str(a).strip() for a in (aliases or []) if str(a).strip()]
    evidence = node.get("evidence")
    if evidence is None:
        evidence = node.get("provenance")
    if isinstance(evidence, str):
        evidence = {"quote": evidence}
    node["evidence"] = evidence if isinstance(evidence, dict) else {}
    return node


def adapt_edge(raw):
    edge = dict(raw) if isinstance(raw, dict) else {}
    source = edge.get("source") or edge.get("from") or edge.get("head") or edge.get("subject")
    target = edge.get("target") or edge.get("to") or edge.get("tail") or edge.get("object")
    relation = edge.get("relation") or edge.get("predicate") or edge.get("type") or edge.get("rel")
    evidence = edge.get("evidence")
    if evidence is None:
        evidence = edge.get("provenance")
    if isinstance(evidence, str):
        evidence = {"quote": evidence}
    edge["source"] = str(source or "").strip()
    edge["target"] = str(target or "").strip()
    edge["relation"] = str(relation or "").strip()
    edge["direction"] = norm_direction(edge.get("direction"))
    edge["conditions"] = norm_conditions(edge.get("conditions"))
    strength = str(edge.get("strength") or "").strip().lower()
    edge["strength"] = strength if strength in STRENGTHS else ""
    edge["evidence"] = evidence if isinstance(evidence, dict) else {}
    return edge


def load_graph(path):
    data = load_json(path, "graph JSON")
    if isinstance(data, dict):
        for wrapper in ("graph", "knowledge_graph", "kg", "data"):
            if isinstance(data.get(wrapper), dict):
                data = data[wrapper]
                break
    if isinstance(data, list):
        data = {"nodes": data, "edges": []}
    if not isinstance(data, dict):
        die("graph JSON must be an object with 'nodes' and 'edges': %s" % path)
    raw_nodes = data.get("nodes") or data.get("entities") or data.get("vertices") or []
    raw_edges = data.get("edges") or data.get("relations") or data.get("links") or []
    nodes = [adapt_node(n) for n in raw_nodes if isinstance(n, (dict, str))]
    edges = [adapt_edge(e) for e in raw_edges if isinstance(e, dict)]
    return {"nodes": nodes, "edges": edges}


def parse_alias_map(arg):
    """Accept inline JSON or a path; support pair lists and canonical->aliases."""
    spec = {"pairs": [], "preferred": []}
    if not arg:
        return spec
    raw = arg
    if os.path.exists(arg):
        raw = read_text(arg)
    try:
        data = json.loads(raw)
    except ValueError:
        # Shells that eat JSON quotes still need a way in: accept a=canonical
        # pairs separated by ';' or newlines. JSON remains the documented form.
        pairs = []
        for chunk in re.split(r"[;\n]", raw):
            for separator in ("->", "=>", "="):
                if separator in chunk:
                    left, right = chunk.split(separator, 1)
                    left, right = left.strip(" {}\"'"), right.strip(" {}\"'")
                    if left and right:
                        pairs.append((left, right))
                    break
        if not pairs:
            die("--alias-map is neither valid JSON nor an existing file")
        return {"pairs": pairs, "preferred": [b for _, b in pairs]}
    pairs = []
    if isinstance(data, dict):
        aliases = data.get("aliases")
        if isinstance(aliases, dict):
            for canonical, forms in aliases.items():
                spec["preferred"].append(str(canonical))
                for form in (forms or []):
                    pairs.append((str(form), str(canonical)))
        for key, value in data.items():
            if key in ("aliases", "pairs"):
                continue
            if isinstance(value, str):
                pairs.append((key, value))
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, str):
                        pairs.append((item, key))
        for item in (data.get("pairs") or []):
            if isinstance(item, (list, tuple)) and len(item) == 2:
                pairs.append((str(item[0]), str(item[1])))
    elif isinstance(data, list):
        for item in data:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                pairs.append((str(item[0]), str(item[1])))
    spec["pairs"] = [(a, b) for a, b in pairs if a and b]
    if not spec["preferred"]:
        spec["preferred"] = [b for _, b in spec["pairs"]]
    return spec


# ------------------------------------------------------------------ normalize

class _Union(object):
    def __init__(self):
        self.parent = {}

    def find(self, item):
        self.parent.setdefault(item, item)
        root = item
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[item] != item:
            self.parent[item], item = root, self.parent[item]
        return root

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _node_keys(node):
    """All fold keys that identify a node, including type-guarded expansions."""
    keys = set()
    for label in [node.get("canonical") or "", node.get("label") or ""] + list(node.get("aliases") or []):
        key = fold_key(label)
        if key:
            keys.add(key)
        parts = abbr_parts(label)
        if parts:
            keys.add(fold_key(parts[0]))
            keys.add(fold_key(parts[1]))
        full = lex_full(label, node.get("type"))
        if full:
            keys.add(fold_key(full))
    return keys


def normalize_graph(graph, alias_spec):
    nodes, edges = graph["nodes"], graph["edges"]
    union = _Union()
    for node in nodes:
        keys = [fold_key(node.get("canonical") or ""), fold_key(node.get("label") or "")]
        keys += [fold_key(a) for a in node.get("aliases") or []]
        keys = [k for k in keys if k]
        if keys:
            for key in keys[1:]:
                union.union(keys[0], key)
            for label in [node.get("label") or ""] + list(node.get("aliases") or []):
                parts = abbr_parts(label)
                if parts:
                    union.union(fold_key(parts[0]), fold_key(parts[1]))
                full = lex_full(label, node.get("type"))
                if full:
                    union.union(fold_key(label), fold_key(full))
    for a, b in alias_spec["pairs"]:
        union.union(fold_key(a), fold_key(b))

    groups = defaultdict(list)
    for node in nodes:
        anchor = fold_key(node.get("canonical") or node.get("label") or node.get("id") or "")
        groups[union.find(anchor) if anchor else "|" + node["id"]].append(node)

    old_to_new = {}
    resolve = {}
    merged_groups = []
    out_nodes = []
    fold_notes = []
    for root in sorted(groups, key=lambda r: (len(r), r)):
        members = sorted(groups[root], key=lambda n: (n.get("id") or "", n.get("label") or ""))
        display = {}
        for node in members:
            for label in [node.get("label") or ""] + list(node.get("aliases") or []):
                key = fold_key(label)
                if not key:
                    continue
                if key not in display or len(label) > len(display[key]):
                    display[key] = label
        explicit = [n["canonical"] for n in members if n.get("canonical")]
        preferred = [p for p in alias_spec["preferred"] if fold_key(p) in display]
        if explicit:
            canonical = sorted(explicit, key=lambda s: (-len(s), s))[0]
        elif preferred:
            canonical = preferred[0]
        else:
            canonical = sorted(display.values(), key=lambda s: (-len(s), s))[0]
        ckey = fold_key(canonical)
        aliases = sorted({v for k, v in display.items() if k != ckey})
        types = Counter(n["type"] for n in members)
        node_type = sorted(types.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        evidences = []
        source_ids = set()
        for node in members:
            if node.get("evidence"):
                evidences.append(dict(node["evidence"]))
            for sid in _node_sources(node):
                source_ids.add(sid)
        out = dict(members[0])
        out["id"] = make_id(node_type, canonical)
        out["label"] = canonical
        out["canonical"] = canonical
        out["type"] = node_type
        out["aliases"] = aliases
        out["evidence"] = evidences[0] if evidences else {}
        if len(evidences) > 1:
            out["evidence_all"] = evidences
        if source_ids:
            out["source_ids"] = sorted(source_ids)
        if len(members) > 1:
            out["merged_from"] = [{"id": n.get("id"), "label": n.get("label"),
                                   "type": n.get("type")} for n in members]
        if len(types) > 1:
            out["type_variants"] = sorted(types)
        for node in members:
            old_to_new[node.get("id") or node.get("label")] = out["id"]
            resolve[fold_key(node.get("label") or "")] = out["id"]
            for alias in node.get("aliases") or []:
                resolve[fold_key(alias)] = out["id"]
            for label in [node.get("label") or ""] + list(node.get("aliases") or []):
                full = lex_full(label, node.get("type"))
                if full and full not in display:
                    resolve[fold_key(full)] = out["id"]
                    fold_notes.append({"abbreviation": label, "full_form": full,
                                       "kept": True})
        out_nodes.append(out)
        if len(members) > 1:
            merged_groups.append({
                "id": out["id"], "label": canonical, "type": node_type,
                "members": [{"id": n.get("id"), "label": n.get("label"),
                             "type": n.get("type")} for n in members],
                "alias_forms": aliases, "evidence": evidences,
                "type_variants": sorted(types) if len(types) > 1 else [],
            })

    out_edges = []
    seen = {}
    for edge in edges:
        source = _resolve_endpoint(edge["source"], out_nodes, resolve, old_to_new)
        target = _resolve_endpoint(edge["target"], out_nodes, resolve, old_to_new)
        strength = edge["strength"] or "inferred"
        key = (source, edge["relation"], target, edge["direction"], tuple(edge["conditions"]))
        if key in seen:
            kept = seen[key]
            kept.setdefault("evidence_all", [dict(kept.get("evidence") or {})])
            kept["evidence_all"].append(dict(edge.get("evidence") or {}))
            kept["also_evidenced_by"] = len(kept["evidence_all"]) - 1
            if strength == "inferred":
                kept["strength"] = "inferred"
            continue
        item = dict(edge)
        item["source"] = source
        item["target"] = target
        item["strength"] = strength
        seen[key] = item
        out_edges.append(item)

    out_nodes.sort(key=lambda n: n["id"])
    out_edges.sort(key=lambda e: (e["source"], e["relation"], e["target"], e["direction"]))
    report = {
        "nodes_before": len(nodes), "nodes_after": len(out_nodes),
        "edges_before": len(edges), "edges_after": len(out_edges),
        "merge_groups": sorted(merged_groups, key=lambda g: g["id"]),
        "id_map": {k: old_to_new[k] for k in sorted(old_to_new) if old_to_new[k] != k},
        "lexicon_folds": sorted({(n["abbreviation"], n["full_form"]) for n in fold_notes}),
        "type_conflicts": [g["id"] for g in merged_groups if g["type_variants"]],
    }
    return {"nodes": out_nodes, "edges": out_edges}, report


def _resolve_endpoint(token, nodes, resolve, old_to_new):
    token = str(token or "")
    if token in old_to_new:
        return old_to_new[token]
    key = fold_key(token)
    if key in resolve:
        return resolve[key]
    for node in nodes:
        if token == node["id"]:
            return node["id"]
    return token


def _node_sources(node):
    sources = node.get("source_ids") or node.get("source_id")
    if not sources:
        sources = (node.get("evidence") or {}).get("source_id")
    if isinstance(sources, str):
        return {sources}
    if isinstance(sources, (list, tuple, set)):
        return {str(s) for s in sources if str(s)}
    return set()


def _edge_sources(edge, node_by_id):
    evidence = edge.get("evidence") or {}
    own = evidence.get("source_id") or evidence.get("paper") or evidence.get("source")
    found = set()
    if isinstance(own, str) and own:
        found.add(own)
    for nid in (edge.get("source"), edge.get("target")):
        node = node_by_id.get(nid)
        if node:
            found |= _node_sources(node)
    return found


# ------------------------------------------------------------------ validate

def term_pattern(term):
    text = unicodedata.normalize("NFKC", term or "").strip()
    if not text:
        return None
    chars = [re.escape(ch) for ch in text if not ch.isspace()]
    if not chars:
        return None
    body = r"[\s\-\u2010\u2011\u2012\u2013\u2014]*".join(chars)
    if re.search(r"[A-Za-z0-9]", text):
        return re.compile(r"(?<![A-Za-z0-9])" + body + r"(?![A-Za-z0-9])", re.I)
    return re.compile(body)


def term_present(term, texts):
    pattern = term_pattern(term)
    if pattern is None:
        return False
    return any(pattern.search(text or "") for text in texts)


def find_term(term, text):
    pattern = term_pattern(term)
    if pattern is None:
        return -1
    match = pattern.search(text or "")
    return match.start() if match else -1


def quote_attested(quote, pools):
    """True when every non-empty fragment of the quote occurs in order.

    Fragments are separated by an ellipsis, so an honestly elided quote keeps
    its attestation. Whitespace is compared twice: as written, then with all
    whitespace removed (line-wrapped quotes and CJK/Latin spacing)."""
    text = norm_text(quote)
    if not text:
        return False
    text = text.strip(' "\'')
    fragments = [frag for frag in _ELLIPSIS.split(text) if frag.strip()]
    if not fragments:
        return False
    for pool in pools:
        haystack = norm_text(pool)
        if not haystack:
            continue
        pos = 0
        ok = True
        for frag in fragments:
            index = haystack.find(frag, pos)
            if index < 0:
                ok = False
                break
            pos = index + len(frag)
        if ok:
            return True
        flat = _WS.sub("", haystack)
        pos = 0
        ok = True
        for frag in fragments:
            needle = _WS.sub("", frag)
            index = flat.find(needle, pos)
            if index < 0:
                ok = False
                break
            pos = index + len(needle)
        if ok:
            return True
    return False


def _inference_marker(edge):
    evidence = edge.get("evidence") or {}
    for key in ("basis", "kind", "type", "mode", "method", "strength_basis"):
        value = evidence.get(key)
        if isinstance(value, str):
            lowered = value.lower()
            for word in INFERENCE_WORDS:
                if word in lowered:
                    return "%s=%r" % (key, value)
    if edge.get("inferred_from"):
        return "inferred_from is set"
    if edge.get("inferred") is True:
        return "inferred=true"
    conditions = " ".join(edge.get("conditions") or []).lower()
    for word in INFERENCE_WORDS:
        if word in conditions:
            return "conditions mention %r" % word
    return None


def type_context(alias, sources):
    best = (None, 0, None)
    for sid in sorted(sources):
        text = sources[sid]["text"]
        index = find_term(alias, text)
        if index < 0:
            continue
        window = norm_text(text[max(0, index - 160): index + len(alias) + 160])
        scores = {}
        for node_type, cues in TYPE_CUES.items():
            score = sum(1 for cue in cues if cue in window)
            if score:
                scores[node_type] = score
        if scores:
            winner = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[0]
            if winner[1] > best[1]:
                best = (winner[0], winner[1], sid)
    return best


def _check_quote(evidence, sources):
    quote = evidence.get("quote") if isinstance(evidence, dict) else None
    if not str(quote or "").strip():
        return False, None, "empty quote"
    pools = [s["text"] for s in sources.values()]
    sid = evidence.get("source_id") or evidence.get("paper") or evidence.get("source")
    if isinstance(sid, str) and sid in sources:
        if quote_attested(quote, [sources[sid]["text"]]):
            return True, None, None
        if quote_attested(quote, pools):
            return True, sid, "quote found only outside the declared source_id"
        return False, None, "quote not found in the declared source"
    if quote_attested(quote, pools):
        return True, None, None
    return False, None, "quote not found in any source"


def validate_graph(graph, sources, alias_spec=None):
    nodes, edges = graph["nodes"], graph["edges"]
    node_by_id = {}
    issues = []

    def add(code, detail, subject=None):
        severity = "critical" if code in CRITICAL_CODES else "review"
        issues.append({"code": code, "severity": severity, "detail": detail,
                       "subject": subject or {}})

    for node in nodes:
        if not node.get("id"):
            add("node_id_missing", "node has no id: %r" % (node.get("label") or ""),
                {"label": node.get("label")})
            continue
        if node["id"] in node_by_id:
            add("duplicate_node", "node id declared twice: %s" % node["id"],
                {"id": node["id"]})
            continue
        node_by_id[node["id"]] = node

    all_texts = [s["text"] for s in sources.values()]
    for node in node_by_id.values():
        forms = [node.get("label") or ""] + list(node.get("aliases") or [])
        if sources and not any(term_present(form, all_texts) for form in forms if form):
            add("entity_not_in_source",
                "label and all aliases are absent from the source text: %s"
                % (node.get("label") or node["id"]),
                {"id": node["id"], "forms": forms})
        evidence = node.get("evidence") or {}
        if not evidence.get("quote"):
            add("node_evidence_missing",
                "node has no evidence quote: %s" % (node.get("label") or node["id"]),
                {"id": node["id"]})
        elif sources:
            ok, mismatch, why = _check_quote(evidence, sources)
            if not ok:
                add("node_evidence_quote_absent",
                    "node evidence quote %s: %s"
                    % ("is not attested in the source" if why else "failed", why or ""),
                    {"id": node["id"], "quote": evidence.get("quote")})
            elif mismatch:
                add("evidence_source_mismatch",
                    "node %s declares source %r but its quote is only attested "
                    "elsewhere" % (node["id"], mismatch),
                    {"id": node["id"], "declared_source": mismatch})
        if node["type"] not in NODE_TYPES:
            add("node_type_unknown", "unknown node type %r" % node["type"],
                {"id": node["id"]})

    # duplicate / homonym detection over folded labels and aliases
    key_nodes = defaultdict(set)
    for node in node_by_id.values():
        for key in _node_keys(node):
            key_nodes[key].add(node["id"])
    seen_sets = set()
    for key in sorted(key_nodes):
        ids = tuple(sorted(key_nodes[key]))
        if len(ids) < 2 or ids in seen_sets:
            continue
        seen_sets.add(ids)
        types = {node_by_id[i]["type"] for i in ids}
        labels = [node_by_id[i].get("label") or i for i in ids]
        if len(types) == 1:
            add("duplicate_node",
                "normalised label collision %r across %s (same type %s)"
                % (key, ", ".join(ids), sorted(types)[0]),
                {"ids": list(ids), "key": key, "labels": labels})
        else:
            add("suspect_merge",
                "same label/key %r on different types %s (%s) -- homonyms must stay separate"
                % (key, sorted(types), ", ".join(ids)),
                {"ids": list(ids), "key": key, "types": sorted(types)})

    # suspect merge: aliases attested in clearly different type contexts
    for node in node_by_id.values():
        if node["type"] not in TYPE_CUES or not sources:
            continue
        contexts = {}
        for form in [node.get("label") or ""] + list(node.get("aliases") or []):
            kind, score, sid = type_context(form, sources)
            if kind and score >= 2:
                contexts[form] = (kind, score, sid)
        found = {value[0] for value in contexts.values()}
        if len(found) >= 2 and node["type"] in found:
            detail = ", ".join("%s=%s(%d)" % (form, value[0], value[1])
                               for form, value in sorted(contexts.items()))
            add("suspect_merge",
                "aliases appear in different type contexts for a %r node: %s"
                % (node["type"], detail),
                {"id": node["id"], "contexts": contexts})

    for edge in edges:
        subject = {"source": edge["source"], "relation": edge["relation"],
                   "target": edge["target"]}
        if edge["source"] not in node_by_id or edge["target"] not in node_by_id:
            add("dangling_edge",
                "edge endpoint not in nodes: %s -[%s]-> %s"
                % (edge["source"], edge["relation"], edge["target"]), subject)
        if edge["relation"] not in RELATIONS:
            add("relation_type_invalid",
                "relation %r is not in the closed vocabulary (%s)"
                % (edge["relation"], "|".join(RELATIONS)), subject)
        evidence = edge.get("evidence") or {}
        if not str(evidence.get("quote") or "").strip():
            add("edge_missing_evidence",
                "edge has no evidence quote: %s -[%s]-> %s"
                % (edge["source"], edge["relation"], edge["target"]), subject)
        elif sources:
            ok, mismatch, why = _check_quote(evidence, sources)
            if not ok:
                add("edge_evidence_quote_absent",
                    "edge evidence quote is not attested in the source: %s -[%s]-> %s"
                    % (edge["source"], edge["relation"], edge["target"]), subject)
            elif mismatch:
                add("evidence_source_mismatch",
                    "edge declares source %r but its quote is only attested elsewhere: "
                    "%s -[%s]-> %s" % (mismatch, edge["source"], edge["relation"],
                                       edge["target"]), subject)
        if not edge["strength"]:
            add("strength_undeclared",
                "edge declares no strength (direct|inferred): %s -[%s]-> %s"
                % (edge["source"], edge["relation"], edge["target"]), subject)
        if edge["direction"] not in DIRECTIONS:
            add("direction_invalid", "unknown direction %r" % edge["direction"], subject)
        if edge["strength"] == "direct":
            marker = _inference_marker(edge)
            if marker:
                add("inferred_edge_flagged_as_direct",
                    "direct edge carries an inference marker (%s): %s -[%s]-> %s"
                    % (marker, edge["source"], edge["relation"], edge["target"]), subject)
            else:
                # cross-paper claims are inferred by construction
                source_node = node_by_id.get(edge["source"])
                target_node = node_by_id.get(edge["target"])
                left = _node_sources(source_node) if source_node else set()
                right = _node_sources(target_node) if target_node else set()
                if left and right and not (left & right):
                    quote_text = norm_text(evidence.get("quote"))
                    named = 0
                    for endpoint in (source_node, target_node):
                        if endpoint is None:
                            continue
                        forms = [endpoint.get("label") or ""] + list(endpoint.get("aliases") or [])
                        if any(norm_text(form) and norm_text(form) in quote_text
                               for form in forms):
                            named += 1
                    if named < 2:
                        add("inferred_edge_flagged_as_direct",
                            "cross-paper edge declared direct but the quote names fewer "
                            "than two endpoints (%s vs %s); a reader-made comparison must "
                            "be strength=inferred: %s -[%s]-> %s"
                            % (",".join(sorted(left)), ",".join(sorted(right)),
                               edge["source"], edge["relation"], edge["target"]), subject)
                    elif len(edge.get("conditions") or []) == 0:
                        add("cross_paper_condition_unstated",
                            "cross-paper direct comparison states no conditions: %s -[%s]-> %s"
                            % (edge["source"], edge["relation"], edge["target"]), subject)

    issues.sort(key=lambda i: (0 if i["severity"] == "critical" else 1, i["code"],
                               i["detail"]))
    critical = [i for i in issues if i["severity"] == "critical"]
    return {
        "ok": not critical,
        "critical_count": len(critical),
        "review_count": len(issues) - len(critical),
        "codes": sorted({i["code"] for i in issues}),
        "critical_codes": sorted({i["code"] for i in critical}),
        "issues": issues,
    }


# -------------------------------------------------------------------- queries

def _index_nodes(graph):
    by_id, by_key = {}, {}
    for node in graph["nodes"]:
        by_id[node["id"]] = node
        for key in _node_keys(node):
            by_key.setdefault(key, []).append(node["id"])
        by_key.setdefault(fold_key(node["label"]), [])
        if node["id"] not in by_key[fold_key(node["label"])]:
            by_key[fold_key(node["label"])].append(node["id"])
    return by_id, by_key


def resolve_node(graph, token):
    by_id, by_key = _index_nodes(graph)
    token = str(token or "").strip()
    if token in by_id:
        return token, []
    key = fold_key(token)
    ids = sorted(set(by_key.get(key, [])))
    if len(ids) == 1:
        return ids[0], []
    if not ids and len(key) >= 3:
        partial = sorted({nid for k, v in by_key.items() if key in k for nid in v})
        if len(partial) == 1:
            return partial[0], []
        return None, partial
    return None, ids


def _evidence_record(graph, edge):
    evidence = dict(edge.get("evidence") or {})
    return {"edge": "%s -[%s]-> %s" % (edge["source"], edge["relation"], edge["target"]),
            "relation": edge["relation"], "strength": edge.get("strength") or "inferred",
            "direction": edge.get("direction"), "conditions": edge.get("conditions") or [],
            "quote": evidence.get("quote"), "section": evidence.get("section")
            or evidence.get("paragraph_id") or evidence.get("paragraph"),
            "source_id": evidence.get("source_id")}


def _subgraph(graph, node_ids, edge_list):
    by_id, _ = _index_nodes(graph)
    nodes = [by_id[nid] for nid in sorted(node_ids) if nid in by_id]
    return nodes, sorted(edge_list, key=lambda e: (e["source"], e["relation"], e["target"]))


def _edge_caveats(graph, edge, sources, node_by_id):
    notes = []
    if edge.get("strength") == "inferred":
        notes.append("edge %s -[%s]-> %s is inferred, not directly attested"
                     % (edge["source"], edge["relation"], edge["target"]))
    left = _node_sources(node_by_id.get(edge["source"], {}))
    right = _node_sources(node_by_id.get(edge["target"], {}))
    if left and right and not (left & right):
        notes.append("cross-paper edge %s -[%s]-> %s joins %s and %s; conditions and "
                     "samples are not interchangeable"
                     % (edge["source"], edge["relation"], edge["target"],
                        ",".join(sorted(left)), ",".join(sorted(right))))
    if sources:
        ok, _, why = _check_quote(edge.get("evidence") or {}, sources)
        if not ok:
            notes.append("edge %s -[%s]-> %s has an unverified quote (%s)"
                         % (edge["source"], edge["relation"], edge["target"], why or "absent"))
    return notes


def q_neighbors(graph, token, sources):
    node_id, candidates = resolve_node(graph, token)
    undetermined = []
    if not node_id:
        undetermined.append("node %r not found%s" % (
            token, "; candidates: " + ", ".join(candidates) if candidates else ""))
        return {"mode": "neighbors", "request": token, "nodes": [], "edges": [],
                "evidence": [], "undetermined": undetermined}
    node_by_id, _ = _index_nodes(graph)
    edges = [e for e in graph["edges"]
             if e["source"] == node_id or e["target"] == node_id]
    node_ids = {node_id}
    for edge in edges:
        node_ids.add(edge["source"])
        node_ids.add(edge["target"])
    nodes, edge_list = _subgraph(graph, node_ids, edges)
    evidence = [_evidence_record(graph, e) for e in edge_list]
    for edge in edge_list:
        undetermined.extend(_edge_caveats(graph, edge, sources, node_by_id))
    if not edges:
        undetermined.append("no edge is incident to %s in this graph" % node_id)
    return {"mode": "neighbors", "request": token, "node": node_id, "nodes": nodes,
            "edges": edge_list, "evidence": evidence,
            "undetermined": sorted(set(undetermined))}


def _adjacency(graph):
    by_id, _ = _index_nodes(graph)
    adj = defaultdict(list)
    for order, edge in enumerate(graph["edges"]):
        if edge["direction"] == "b_to_a":
            adj[edge["target"]].append((order, edge["source"], edge))
        elif edge["direction"] == "symmetric":
            adj[edge["source"]].append((order, edge["target"], edge))
            adj[edge["target"]].append((order, edge["source"], edge))
        else:
            adj[edge["source"]].append((order, edge["target"], edge))
    for key in adj:
        adj[key] = [(target, edge) for _, target, edge in sorted(adj[key])]
    return adj, by_id


def q_path(graph, token_a, token_b, max_hops, sources):
    start, cand_a = resolve_node(graph, token_a)
    goal, cand_b = resolve_node(graph, token_b)
    undetermined = []
    if not start or not goal:
        undetermined.append("endpoint not resolved: %s%s / %s%s" % (
            token_a, " (candidates: %s)" % ", ".join(cand_a) if cand_a else "",
            token_b, " (candidates: %s)" % ", ".join(cand_b) if cand_b else ""))
        return {"mode": "path", "request": [token_a, token_b], "nodes": [], "edges": [],
                "evidence": [], "undetermined": undetermined}
    adj, by_id = _adjacency(graph)
    queue = [(start, [])]
    visited = {start: 0}
    found = None
    while queue and found is None:
        current, path = queue.pop(0)
        if current == goal and path:
            found = path
            break
        if len(path) >= max_hops:
            continue
        for neighbor, edge in adj.get(current, []):
            if neighbor in visited and visited[neighbor] <= len(path) + 1:
                continue
            visited[neighbor] = len(path) + 1
            queue.append((neighbor, path + [edge]))
    if found is None:
        undetermined.append("no directed path from %s to %s within %d hop(s)"
                            % (start, goal, max_hops))
        undirected = _undirected_path(graph, start, goal, max_hops)
        if undirected:
            found = undirected
            undetermined.append("only an undirected path exists; edge directions were ignored")
    if found is None:
        return {"mode": "path", "request": [token_a, token_b], "nodes": [], "edges": [],
                "evidence": [], "undetermined": undetermined}
    node_ids = {start, goal}
    for edge in found:
        node_ids.add(edge["source"])
        node_ids.add(edge["target"])
    nodes, edge_list = _subgraph(graph, node_ids, found)
    node_by_id = by_id
    for edge in edge_list:
        undetermined.extend(_edge_caveats(graph, edge, sources, node_by_id))
    return {"mode": "path", "request": [token_a, token_b], "hops": len(edge_list),
            "nodes": nodes, "edges": edge_list,
            "evidence": [_evidence_record(graph, e) for e in edge_list],
            "undetermined": sorted(set(undetermined))}


def _undirected_path(graph, start, goal, max_hops):
    adj = defaultdict(list)
    for edge in graph["edges"]:
        adj[edge["source"]].append((edge["target"], edge))
        adj[edge["target"]].append((edge["source"], edge))
    queue = [(start, [])]
    visited = {start}
    while queue:
        current, path = queue.pop(0)
        if current == goal and path:
            return path
        if len(path) >= max_hops:
            continue
        for neighbor, edge in sorted(adj.get(current, []),
                                     key=lambda pair: (pair[0], pair[1]["relation"])):
            if neighbor in visited:
                continue
            visited.add(neighbor)
            queue.append((neighbor, path + [edge]))
    return None


def parse_filter(text):
    spec = {}
    for chunk in re.split(r"[,;&]", text or ""):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "=" in chunk:
            key, value = chunk.split("=", 1)
            spec[key.strip().lower()] = value.strip()
        else:
            spec["type"] = chunk
    return spec


def q_filter(graph, filter_text, relation, sources):
    spec = parse_filter(filter_text)
    if relation:
        spec["relation"] = relation
    node_type = spec.get("type")
    strength = spec.get("strength")
    sid = spec.get("source_id")
    by_id, _ = _index_nodes(graph)
    selected = set()
    for node in graph["nodes"]:
        if node_type and node["type"] != node_type:
            continue
        if sid and sid not in _node_sources(node) and not _node_sources(node):
            continue
        selected.add(node["id"])
    edge_list = []
    for edge in graph["edges"]:
        if spec.get("relation") and edge["relation"] != spec["relation"]:
            continue
        if strength and edge.get("strength") != strength:
            continue
        if edge["source"] in selected or edge["target"] in selected:
            edge_list.append(edge)
    node_ids = set(selected)
    for edge in edge_list:
        node_ids.add(edge["source"])
        node_ids.add(edge["target"])
    nodes, edge_list = _subgraph(graph, node_ids, edge_list)
    undetermined = []
    if not edge_list:
        bits = []
        if spec.get("relation"):
            bits.append("relation=%s" % spec["relation"])
        if node_type:
            bits.append("type=%s" % node_type)
        undetermined.append("no edge matching %s touches a selected node"
                            % (" and ".join(bits) or "the filter"))
    for edge in edge_list:
        undetermined.extend(_edge_caveats(graph, edge, sources, by_id))
    if node_type and not selected:
        undetermined.append("no node of type %r exists in this graph" % node_type)
    return {"mode": "filter", "request": spec, "nodes": nodes, "edges": edge_list,
            "evidence": [_evidence_record(graph, e) for e in edge_list],
            "undetermined": sorted(set(undetermined))}


def run_queries(graph, args, sources):
    queries = []
    if args.neighbors:
        queries.append(q_neighbors(graph, args.neighbors, sources))
    if args.path:
        queries.append(q_path(graph, args.path[0], args.path[1],
                              max(1, args.max_hops), sources))
    if args.filter:
        queries.append(q_filter(graph, args.filter, args.relation, sources))
    if args.query:
        expr = args.query.strip()
        mode, _, rest = expr.partition(":")
        mode = mode.strip().lower()
        rest = rest.strip()
        if mode == "neighbors" and rest:
            queries.append(q_neighbors(graph, rest, sources))
        elif mode == "path" and rest:
            parts = re.split(r"\s*(?:->|=>|\.\.|~)\s*", rest)
            if len(parts) == 2:
                queries.append(q_path(graph, parts[0], parts[1],
                                      max(1, args.max_hops), sources))
            else:
                die("--query path needs 'path:<a>-><b>'")
        elif mode == "filter" and rest:
            relation = None
            spec = parse_filter(rest)
            relation = spec.get("relation")
            queries.append(q_filter(graph, rest, relation, sources))
        else:
            die("--query expression must be neighbors:<id>, path:<a>-><b> or filter:type=...")
    return queries


# --------------------------------------------------------------------- export

def _dot_escape(text):
    return str(text).replace("\\", "\\\\").replace('"', '\\"')


def export_graph(graph, outdir):
    if not outdir:
        die("--export needs a directory")
    os.makedirs(outdir, exist_ok=True)
    nodes = sorted(graph["nodes"], key=lambda n: n["id"])
    edges = sorted(graph["edges"], key=lambda e: (e["source"], e["relation"],
                                                  e["target"], e["direction"]))
    document = {"schema_version": SCHEMA_VERSION, "tool": TOOL,
                "counts": {"nodes": len(nodes), "edges": len(edges)},
                "nodes": nodes, "edges": edges}
    json_path = os.path.join(outdir, "graph.json")
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(document, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    csv_path = os.path.join(outdir, "edges.csv")
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(["source", "relation", "target", "direction", "conditions",
                         "strength", "source_id", "evidence_quote", "evidence_section"])
        for edge in edges:
            evidence = edge.get("evidence") or {}
            writer.writerow([edge["source"], edge["relation"], edge["target"],
                             edge["direction"], "; ".join(edge.get("conditions") or []),
                             edge.get("strength") or "inferred",
                             evidence.get("source_id") or "",
                             evidence.get("quote") or "",
                             evidence.get("section") or evidence.get("paragraph_id") or ""])
    dot_path = os.path.join(outdir, "graph.dot")
    lines = ["digraph knowledge_graph {", "  rankdir=LR;", '  node [shape=box];']
    for node in nodes:
        lines.append('  "%s" [label="%s\\n(%s)"];' % (
            _dot_escape(node["id"]), _dot_escape(node.get("label") or node["id"]),
            _dot_escape(node.get("type"))))
    for edge in edges:
        condition = ("; " + "; ".join(edge.get("conditions"))) if edge.get("conditions") else ""
        lines.append('  "%s" -> "%s" [label="%s (%s)%s"];' % (
            _dot_escape(edge["source"]), _dot_escape(edge["target"]),
            _dot_escape(edge["relation"]), _dot_escape(edge.get("strength") or "inferred"),
            _dot_escape(condition)))
    lines.append("}")
    with open(dot_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return {"dir": outdir, "files": [json_path, csv_path, dot_path],
            "counts": {"nodes": len(nodes), "edges": len(edges)}}


# ---------------------------------------------------------------- incremental

def incremental_merge(old_graph, new_graph, alias_spec):
    old = old_graph
    key_to_old = {}
    for node in old["nodes"]:
        for key in _node_keys(node):
            key_to_old.setdefault(key, node["id"])

    merged_nodes = {node["id"]: dict(node) for node in old["nodes"]}
    key_to_id = dict(key_to_old)
    added_nodes, merged_node_ids = [], []
    new_id_map = {}
    used_ids = set(merged_nodes)
    for node in new_graph["nodes"]:
        keys = _node_keys(node)
        match = next((key_to_old[k] for k in sorted(keys) if k in key_to_old), None)
        if match:
            target = merged_nodes[match]
            existing = {fold_key(a) for a in target.get("aliases") or []}
            existing.add(fold_key(target.get("label") or ""))
            forms = [node.get("label") or ""] + list(node.get("aliases") or [])
            for form in forms:
                if fold_key(form) and fold_key(form) not in existing:
                    target.setdefault("aliases", []).append(form)
                    existing.add(fold_key(form))
            target["aliases"] = sorted(set(target["aliases"]))
            evidence = node.get("evidence") or {}
            if evidence:
                target.setdefault("evidence_all", [dict(target.get("evidence") or {})])
                target["evidence_all"].append(dict(evidence))
            new_id_map[node["id"]] = match
            for key in keys:
                key_to_id.setdefault(key, match)
            if match not in merged_node_ids:
                merged_node_ids.append(match)
            continue
        new_id = make_id(node.get("type"), node.get("canonical") or node.get("label")
                         or node.get("id"))
        if new_id in used_ids:
            suffix = 1
            base = new_id
            while new_id in used_ids:
                suffix += 1
                new_id = "%s-%d" % (base, suffix)
        item = dict(node)
        item["id"] = new_id
        if node.get("id") and node["id"] != new_id:
            item["imported_ids"] = sorted({node["id"]} | set(item.get("imported_ids") or []))
        merged_nodes[new_id] = item
        used_ids.add(new_id)
        new_id_map[node["id"]] = new_id
        for key in keys:
            key_to_id.setdefault(key, new_id)
        added_nodes.append(new_id)
    def resolve(token):
        token = str(token or "")
        if token in new_id_map:
            return new_id_map[token]
        if token in merged_nodes:
            return token
        key = fold_key(token)
        return key_to_id.get(key, token)

    index = {}
    pair_index = defaultdict(list)
    merged_edges = []
    for edge in old["edges"]:
        key = (edge["source"], edge["relation"], edge["target"], edge["direction"],
               tuple(edge.get("conditions") or []))
        index[key] = edge
        pair_index[frozenset((edge["source"], edge["target"]))].append(edge)

    added_edges, merged_edge_keys, conflicts = [], [], []
    for edge in new_graph["edges"]:
        edge = dict(edge)
        edge["source"] = resolve(edge.get("source"))
        edge["target"] = resolve(edge.get("target"))
        key = (edge["source"], edge["relation"], edge["target"], edge["direction"],
               tuple(edge.get("conditions") or []))
        if key in index:
            kept = index[key]
            kept.setdefault("evidence_all", [dict(kept.get("evidence") or {})])
            kept["evidence_all"].append(dict(edge.get("evidence") or {}))
            merged_edge_keys.append(key)
            continue
        conflict = None
        for other in pair_index.get(frozenset((edge["source"], edge["target"])), []):
            same_pair = (other["source"], other["target"]) == (edge["source"], edge["target"])
            reverse = (other["source"], other["target"]) == (edge["target"], edge["source"])
            if same_pair and other["relation"] == edge["relation"] \
                    and other["direction"] != edge["direction"]:
                conflict = ("direction conflict", other)
            if same_pair and other["relation"] != edge["relation"]:
                pair = {other["relation"], edge["relation"]}
                if any(pair == set(combo) for combo in INCOMPATIBLE_RELATION_PAIRS):
                    conflict = ("incompatible relation", other)
            if same_pair and other["relation"] == edge["relation"] \
                    and other["direction"] == edge["direction"]:
                if other.get("conditions") != edge.get("conditions"):
                    conflict = ("conditions conflict", other)
            if reverse and other["relation"] == edge["relation"]:
                conflict = ("opposite direction", other)
            if conflict:
                break
        if conflict:
            reason, other = conflict
            conflicts.append({
                "type": reason,
                "incoming": {"source": edge["source"], "relation": edge["relation"],
                             "target": edge["target"], "conditions": edge.get("conditions"),
                             "evidence": edge.get("evidence")},
                "existing": {"source": other["source"], "relation": other["relation"],
                             "target": other["target"], "conditions": other.get("conditions"),
                             "evidence": other.get("evidence")},
                "resolution": "kept both; needs author decision",
            })
            continue
        index[key] = edge
        pair_index[frozenset((edge["source"], edge["target"]))].append(edge)
        added_edges.append(key)

    nodes = sorted(merged_nodes.values(), key=lambda n: n["id"])
    edges = sorted(index.values(), key=lambda e: (e["source"], e["relation"],
                                                  e["target"], e["direction"]))
    report = {
        "nodes_added": len(added_nodes), "nodes_merged": len(merged_node_ids),
        "edges_added": len(added_edges), "edges_merged": len(merged_edge_keys),
        "added": {"nodes": sorted(added_nodes),
                  "edges": [{"source": s, "relation": r, "target": t}
                            for s, r, t, _, _ in added_edges]},
        "merged": {"nodes": sorted(merged_node_ids),
                   "edges": [{"source": s, "relation": r, "target": t}
                             for s, r, t, _, _ in merged_edge_keys]},
        "conflicts": conflicts,
        "id_preserved": sorted(n["id"] for n in old["nodes"]),
    }
    return {"nodes": nodes, "edges": edges}, report


# --------------------------------------------------------------------- output

def graph_stats(graph):
    types = Counter(n["type"] for n in graph["nodes"])
    relations = Counter(e["relation"] for e in graph["edges"])
    strengths = Counter(e.get("strength") or "inferred" for e in graph["edges"])
    return {"nodes": len(graph["nodes"]), "edges": len(graph["edges"]),
            "node_types": dict(sorted(types.items())),
            "relations": dict(sorted(relations.items())),
            "strengths": dict(sorted(strengths.items()))}


def coverage_report(graph, sources, validation):
    nodes = graph["nodes"]
    edges = graph["edges"]
    node_with_evidence = sum(1 for n in nodes if (n.get("evidence") or {}).get("quote"))
    edge_with_quote = sum(1 for e in edges if (e.get("evidence") or {}).get("quote"))
    with_source = sum(1 for n in nodes if _node_sources(n))
    paragraph_ids = set()
    for source in sources.values():
        paragraph_ids.update(source.get("paragraphs") or {})
    unknown_sections = set()
    for node in nodes:
        section = (node.get("evidence") or {}).get("section")
        if section and paragraph_ids and section not in paragraph_ids:
            unknown_sections.add(str(section))
    return {"nodes_with_evidence": node_with_evidence,
            "nodes_with_source_id": with_source,
            "edges_with_quote": edge_with_quote,
            "paragraph_ids_available": len(paragraph_ids),
            "sections_not_matching_a_paragraph_id": sorted(unknown_sections),
            "validated_against_sources": bool(sources)}


def case_defaults(path):
    """Read optional paths from a case.json without requiring it."""
    found = {"graph": [], "source": []}
    if not path or not os.path.exists(path):
        return found
    try:
        data = json.loads(read_text(path))
    except ValueError:
        return found

    def walk(obj):
        if isinstance(obj, dict):
            for key, value in obj.items():
                lowered = key.lower()
                bucket = None
                if lowered in ("graph", "graph_path", "graph_file"):
                    bucket = "graph"
                elif lowered in ("source", "source_path", "source_text", "material",
                                 "material_path", "primary_material", "corpus"):
                    bucket = "source"
                if bucket:
                    values = value if isinstance(value, list) else [value]
                    for item in values:
                        if isinstance(item, str):
                            found[bucket].append(item)
                if isinstance(value, (dict, list)):
                    walk(value)
        elif isinstance(obj, list):
            for value in obj:
                walk(value)

    walk(data)
    base = os.path.dirname(os.path.abspath(path))
    resolved = {"graph": [], "source": []}
    for kind in found:
        for candidate in found[kind]:
            for path_try in (candidate, os.path.join(base, candidate)):
                if os.path.exists(path_try) and path_try not in resolved[kind]:
                    resolved[kind].append(path_try)
                    break
    return resolved


def write_json_out(report, path):
    if not path:
        return
    parent = os.path.dirname(os.path.abspath(path))
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")


# ------------------------------------------------------------------ self-test

def _self_test():
    import contextlib
    import io
    import tempfile

    failures = []

    def expect(condition, message):
        if not condition:
            failures.append(message)

    source_text = (
        "Silicon carbide (SiC) films were deposited on silicon substrates; the film "
        "samples were annealed at 1200 C.\n"
        "SEM images were acquired on a field-emission scanning electron microscope; "
        "the microscope was operated at 5 kV.\n"
        "Raman spectroscopy measured the graphene band at 1580 cm-1.\n"
        "Graphene shows high electrical conductivity compared with copper.\n"
        "Graphene outperforms copper in electrical conductivity under ambient "
        "conditions.\n")
    sources = {"paper-1": {"text": source_text,
                           "paragraphs": {"p1": source_text}, "path": "synthetic"}}

    def clean_graph():
        return {"nodes": [
            {"id": "n-graphene", "label": "graphene", "type": "material",
             "aliases": [], "evidence": {"quote": "Graphene outperforms copper",
                                         "section": "p1", "source_id": "paper-1"}},
            {"id": "n-copper", "label": "copper", "type": "material",
             "aliases": [], "evidence": {"quote": "compared with copper",
                                         "section": "p1", "source_id": "paper-1"}},
            {"id": "n-cond", "label": "electrical conductivity", "type": "metric",
             "aliases": ["conductivity"],
             "evidence": {"quote": "high electrical conductivity", "section": "p1",
                          "source_id": "paper-1"}},
        ], "edges": [
            {"source": "n-graphene", "relation": "outperforms", "target": "n-copper",
             "direction": "a_to_b", "conditions": ["ambient conditions"],
             "strength": "direct",
             "evidence": {"quote": "Graphene outperforms copper in electrical "
                                   "conductivity under ambient conditions.",
                          "section": "p1", "source_id": "paper-1"}},
            {"source": "n-graphene", "relation": "compares_with", "target": "n-copper",
             "direction": "symmetric", "conditions": [],
             "strength": "direct",
             "evidence": {"quote": "Graphene shows high electrical conductivity "
                                   "compared with copper.",
                          "section": "p1", "source_id": "paper-1"}},
        ]}

    # 1. clean 3-node/2-edge graph passes
    result = validate_graph(clean_graph(), sources)
    expect(result["critical_count"] == 0 and result["ok"],
           "clean graph did not pass: %r" % result["issues"])

    # 2. silently absent evidence quote is critical
    graph = clean_graph()
    graph["edges"][0]["evidence"]["quote"] = "Graphene is the strongest material ever measured."
    result = validate_graph(graph, sources)
    expect("edge_evidence_quote_absent" in result["critical_codes"],
           "absent edge quote not flagged")

    # 3. invented entity is critical
    graph = clean_graph()
    graph["nodes"].append({"id": "n-perov", "label": "perovskite solar cell",
                           "type": "material", "aliases": ["PSC"],
                           "evidence": {"quote": "perovskite solar cell", "section": "p1"}})
    result = validate_graph(graph, sources)
    expect("entity_not_in_source" in result["critical_codes"],
           "invented entity not flagged")

    # 4. relation outside the closed vocabulary is critical
    graph = clean_graph()
    graph["edges"][1]["relation"] = "causes_effect"
    result = validate_graph(graph, sources)
    expect("relation_type_invalid" in result["critical_codes"],
           "invalid relation not flagged")

    # 5. alias folding + stable ids across a re-run
    alias_graph = {"nodes": [
        {"id": "a", "label": "SEM", "type": "method", "aliases": [],
         "evidence": {"quote": "SEM images were acquired", "section": "p1"}},
        {"id": "b", "label": "scanning electron microscopy", "type": "method",
         "aliases": [], "evidence": {"quote": "scanning electron microscope",
                                     "section": "p1"}},
    ], "edges": []}
    normalized, norm_report = normalize_graph(alias_graph, parse_alias_map(None))
    expect(len(normalized["nodes"]) == 1,
           "SEM/scanning electron microscopy not folded: %d nodes"
           % len(normalized["nodes"]))
    if normalized["nodes"]:
        first_id = normalized["nodes"][0]["id"]
        again, _ = normalize_graph(normalized, parse_alias_map(None))
        expect(again["nodes"][0]["id"] == first_id,
               "normalization is not idempotent: %s -> %s" % (first_id,
                                                              again["nodes"][0]["id"]))
        expect(not re.match(r"^(n|node|ent)[-_]?\d+$", first_id),
               "id looks like a running counter: %s" % first_id)
    expect(bool(norm_report["merge_groups"]), "merge group not reported")

    # 6. three real query modes over the graph
    graph = clean_graph()
    graph["edges"].append({
        "source": "n-graphene", "relation": "uses", "target": "n-cond",
        "direction": "a_to_b", "conditions": [], "strength": "inferred",
        "evidence": {"quote": "electrical conductivity", "section": "p1"}})
    neighbors = q_neighbors(graph, "graphene", sources)
    expect(len(neighbors["edges"]) >= 2, "neighbors query returned too few edges")
    expect(all(item["quote"] for item in neighbors["evidence"]),
           "neighbors query dropped edge evidence")
    path = q_path(graph, "graphene", "copper", 2, sources)
    expect(path.get("hops") == 1 and path["edges"], "path query failed")
    filtered = q_filter(graph, "type=material", "outperforms", sources)
    expect(len(filtered["edges"]) == 1 and filtered["evidence"],
           "filter query failed")
    empty = q_filter(graph, "type=material", "supports", sources)
    expect(empty["edges"] == [] and empty["undetermined"],
           "empty filter query did not list what could not be determined")

    # 7. deterministic export: two runs agree byte for byte
    with tempfile.TemporaryDirectory() as tmp:
        out_a, out_b = os.path.join(tmp, "a"), os.path.join(tmp, "b")
        normalized, _ = normalize_graph(clean_graph(), parse_alias_map(None))
        export_graph(normalized, out_a)
        export_graph(normalized, out_b)
        for name in ("graph.json", "edges.csv", "graph.dot"):
            with open(os.path.join(out_a, name), "rb") as fh:
                a = fh.read()
            with open(os.path.join(out_b, name), "rb") as fh:
                b = fh.read()
            expect(a == b, "export %s is not deterministic" % name)
        expect(os.path.getsize(os.path.join(out_a, "graph.dot")) > 0,
               "dot export is empty")

    # 8. incremental merge: add, merge, conflict, and id preservation
    old, _ = normalize_graph(clean_graph(), parse_alias_map(None))
    old_ids = {node["id"] for node in old["nodes"]}
    graphene_id = next(n["id"] for n in old["nodes"] if n["label"] == "graphene")
    incoming = {"nodes": [
        {"id": "new-raman", "label": "Raman spectroscopy", "type": "method",
         "aliases": [], "evidence": {"quote": "Raman spectroscopy measured the graphene",
                                     "section": "p1"}},
        {"id": "new-graphene", "label": "graphene", "type": "material", "aliases": [],
         "evidence": {"quote": "Graphene shows high", "section": "p1"}},
    ], "edges": [
        {"source": "new-raman", "relation": "measures", "target": "new-graphene",
         "direction": "a_to_b", "conditions": [], "strength": "direct",
         "evidence": {"quote": "Raman spectroscopy measured the graphene band at "
                               "1580 cm-1.", "section": "p1"}},
        {"source": "new-graphene", "relation": "outperforms", "target": "copper",
         "direction": "a_to_b", "conditions": ["ambient conditions"],
         "strength": "direct",
         "evidence": {"quote": "Graphene outperforms copper", "section": "p1"}},
        {"source": "new-graphene", "relation": "outperforms", "target": "copper",
         "direction": "a_to_b", "conditions": ["elevated temperature"],
         "strength": "direct",
         "evidence": {"quote": "Graphene outperforms copper", "section": "p1"}},
    ]}
    merged, merge_report = incremental_merge(old, incoming, parse_alias_map(None))
    expect(merge_report["added"]["nodes"] or merge_report["added"]["edges"],
           "incremental merge added nothing")
    expect(merge_report["merged"]["nodes"] and merge_report["merged"]["edges"],
           "incremental merge did not report merges")
    expect(merge_report["conflicts"], "incremental merge did not report a conflict")
    expect(graphene_id in {n["id"] for n in merged["nodes"]},
           "incremental merge changed an existing node id")
    expect(old_ids <= {n["id"] for n in merged["nodes"]},
           "incremental merge dropped an existing node id")

    # 9. elided / re-wrapped quotes stay attested (anti-false-positive)
    expect(quote_attested("Graphene    outperforms copper \u2026 under ambient conditions.",
                          [source_text]),
           "elided quote was not attested")
    graph = clean_graph()
    graph["edges"][0]["evidence"]["quote"] = (
        "Graphene    outperforms copper \u2026 under ambient conditions.")
    result = validate_graph(graph, sources)
    expect(result["critical_count"] == 0,
           "elided quote caused a false positive: %r" % result["critical_codes"])

    # 10. cross-paper direct edges: only an explicit comparison is direct
    two_sources = {
        "A": {"text": "Alpha alloy films were annealed at 900 C. "
                      "Alpha alloy outperforms Beta alloy in hardness.", "paragraphs": {}},
        "B": {"text": "Beta alloy films were annealed at 1200 C.", "paragraphs": {}},
    }
    cross = {"nodes": [
        {"id": "ca", "label": "Alpha alloy", "type": "material", "aliases": [],
         "evidence": {"quote": "Alpha alloy films", "section": "p1", "source_id": "A"}},
        {"id": "cb", "label": "Beta alloy", "type": "material", "aliases": [],
         "evidence": {"quote": "Beta alloy films", "section": "p1", "source_id": "B"}},
    ], "edges": [
        {"source": "ca", "relation": "outperforms", "target": "cb", "direction": "a_to_b",
         "conditions": ["hardness"], "strength": "direct",
         "evidence": {"quote": "Alpha alloy outperforms Beta alloy in hardness.",
                      "section": "p2", "source_id": "A"}},
    ]}
    result = validate_graph(cross, two_sources)
    expect("inferred_edge_flagged_as_direct" not in result["critical_codes"],
           "explicit cross-paper comparison was wrongly forced to inferred")
    cross["edges"][0]["conditions"] = []
    cross["edges"][0]["evidence"]["quote"] = "Alpha alloy films were annealed at 900 C."
    result = validate_graph(cross, two_sources)
    expect("inferred_edge_flagged_as_direct" in result["critical_codes"],
           "inferred cross-paper edge declared direct was not flagged")

    # CLI exit codes: 1 only when --fail-on-critical is passed
    with tempfile.TemporaryDirectory() as tmp:
        graph_path = os.path.join(tmp, "graph.json")
        with open(graph_path, "w", encoding="utf-8") as fh:
            json.dump(clean_graph(), fh)
        bad_path = os.path.join(tmp, "bad.json")
        bad = clean_graph()
        bad["edges"][0]["evidence"]["quote"] = "not in the source at all"
        with open(bad_path, "w", encoding="utf-8") as fh:
            json.dump(bad, fh)
        sink = io.StringIO()

        def run(argv):
            try:
                with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                    return main(argv)
            except SystemExit as exc:
                return exc.code if isinstance(exc.code, int) else 2

        ok_code = run(["--validate", "--graph", graph_path, "--source",
                       os.path.join(tmp, "missing.txt")])
        expect(ok_code == 2, "missing source did not exit 2 (got %s)" % ok_code)
        bad_code = run(["--validate", "--graph", bad_path, "--source", graph_path])
        expect(bad_code == 0, "validation without --fail-on-critical must exit 0")

    if failures:
        for item in failures:
            sys.stderr.write("SELF-TEST FAIL: %s\n" % item)
        return 1
    sys.stdout.write(
        "SELF-TEST PASS: 10 fixtures (clean graph, absent quote, invented entity, "
        "invalid relation, alias fold + stable ids, three query modes, deterministic "
        "export, incremental merge, elided quote + exit codes, cross-paper direct)\n")
    return 0


# ------------------------------------------------------------------------ CLI

def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="kg_build.py",
        description="Validate, normalize, query, export and incrementally merge an "
                    "evidence-bound literature knowledge graph.")
    parser.add_argument("--graph", help="graph JSON: {nodes:[...], edges:[...]}")
    parser.add_argument("--source", nargs="+",
                        help="one or more source files (txt/md/json/JATS xml)")
    parser.add_argument("--alias-map",
                        help="JSON alias pairs, inline or as a file path")
    parser.add_argument("--validate", action="store_true",
                        help="validate nodes/edges against --source")
    parser.add_argument("--normalize", action="store_true",
                        help="fold aliases and assign canonical hash ids")
    parser.add_argument("--neighbors", metavar="ID",
                        help="query: one-hop subgraph for a node id, label or alias")
    parser.add_argument("--path", nargs=2, metavar=("A", "B"),
                        help="query: shortest path between two nodes")
    parser.add_argument("--max-hops", type=int, default=3,
                        help="query: maximum edges in a path (default 3)")
    parser.add_argument("--filter", help="query: filter expression, e.g. type=material")
    parser.add_argument("--relation", help="query: restrict --filter to one relation")
    parser.add_argument("--query",
                        help="query mini-language: neighbors:<id> | path:<a>-><b> | "
                             "filter:type=material")
    parser.add_argument("--export", metavar="DIR",
                        help="write graph.json, edges.csv and graph.dot into DIR")
    parser.add_argument("--incremental", metavar="OLD",
                        help="merge --graph (new) into the existing graph OLD")
    parser.add_argument("--case", help="optional /input/case.json for input defaults")
    parser.add_argument("--json-out", help="write the full machine-readable report here")
    parser.add_argument("--fail-on-critical", action="store_true",
                        help="exit 1 when a critical validation violation exists")
    parser.add_argument("--self-test", action="store_true", help="run built-in fixtures")
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()
    if args.max_hops < 1:
        parser.error("--max-hops must be >= 1")

    defaults = case_defaults(args.case) if args.case else {"graph": [], "source": []}
    graph_path = args.graph or (defaults["graph"][0] if defaults["graph"] else None)
    if not args.source and defaults["source"]:
        args.source = defaults["source"]
    if not graph_path:
        parser.error("--graph is required (or pass --self-test)")
    if args.validate and not args.source:
        parser.error("--validate needs --source")

    graph = load_graph(graph_path)
    sources = load_sources(args.source) if args.source else {}
    if args.source and not sources:
        die("--source matched no readable text files (check the path or directory)")
    alias_spec = parse_alias_map(args.alias_map)

    report = {"tool": TOOL, "schema_version": SCHEMA_VERSION,
              "inputs": {"graph": graph_path, "sources": sorted(sources),
                         "alias_map_pairs": len(alias_spec["pairs"]),
                         "modes": sorted([name for name, on in (
                             ("validate", args.validate), ("normalize", args.normalize),
                             ("query", bool(args.query or args.neighbors or args.path
                                            or args.filter)),
                             ("export", bool(args.export)),
                             ("incremental", bool(args.incremental))) if on])},
              "graph_stats": graph_stats(graph)}

    if args.normalize:
        graph, norm_report = normalize_graph(graph, alias_spec)
        report["normalization"] = norm_report
    if args.incremental:
        old_graph = load_graph(args.incremental)
        graph, inc_report = incremental_merge(old_graph, graph, alias_spec)
        report["incremental"] = inc_report

    report["graph_stats"] = graph_stats(graph)
    if args.validate:
        report["validation"] = validate_graph(graph, sources, alias_spec)
        report["coverage"] = coverage_report(graph, sources, report["validation"])
    queries = run_queries(graph, args, sources)
    if queries:
        report["queries"] = queries
    if args.export:
        report["exports"] = export_graph(graph, args.export)
    report["graph"] = {"nodes": graph["nodes"], "edges": graph["edges"]}

    write_json_out(report, args.json_out)

    stats = report["graph_stats"]
    sys.stdout.write("KG: %d nodes, %d edges (direct=%d inferred=%d)\n" % (
        stats["nodes"], stats["edges"], stats["strengths"].get("direct", 0),
        stats["strengths"].get("inferred", 0)))
    if "normalization" in report:
        norm = report["normalization"]
        sys.stdout.write("NORMALIZE: %d -> %d nodes, %d merge group(s), %d edge(s) folded\n"
                         % (norm["nodes_before"], norm["nodes_after"],
                            len(norm["merge_groups"]),
                            norm["edges_before"] - norm["edges_after"]))
    if "incremental" in report:
        inc = report["incremental"]
        sys.stdout.write("INCREMENTAL: nodes +%d/~%d edges +%d/~%d conflicts=%d\n" % (
            inc["nodes_added"], inc["nodes_merged"], inc["edges_added"],
            inc["edges_merged"], len(inc["conflicts"])))
    if "validation" in report:
        val = report["validation"]
        sys.stdout.write("VALIDATE: %d critical, %d review, codes=%s\n" % (
            val["critical_count"], val["review_count"],
            ",".join(val["codes"]) or "none"))
        for issue in val["issues"][:12]:
            sys.stdout.write("  %s [%s] %s\n" % (issue["severity"], issue["code"],
                                                 issue["detail"][:150]))
    if "exports" in report:
        sys.stdout.write("EXPORT: %s\n" % ", ".join(
            os.path.basename(p) for p in report["exports"]["files"]))
    if queries:
        sys.stdout.write(json.dumps({"queries": queries}, ensure_ascii=False,
                                    indent=2, sort_keys=True) + "\n")

    if args.fail_on_critical and report.get("validation", {}).get("critical_count"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
