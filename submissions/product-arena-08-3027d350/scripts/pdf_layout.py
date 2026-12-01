#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pdf_layout.py -- layout-aware PDF reading for scientific papers (stdlib only).

Why it exists
-------------
A goal-driven agent handed a research PDF usually runs one text-dump and then
answers. A dump loses the two things the reader needs: reading order (a
two-column page arrives interleaved row by row, so sentences from the left and
right columns get glued together) and provenance (nothing says which page and
which block a sentence came from, and a scanned page silently returns an empty
string). This tool parses the PDF container itself and returns, per page, an
ordered list of lines with an anchor: page, block index, bounding box and a
source marker. Nothing is invented: a page without a text layer is reported as
`text_layer_absent: true`, not as empty text.

What it parses (built-in engine, Python standard library only)
-------------------------------------------------------------
* objects scanned by `N M obj` (no xref needed, so a damaged xref still works),
  plus FlateDecode object streams (`/Type /ObjStm`) for modern PDFs;
* the page tree (`/Type /Pages` -> `/Kids`) so page numbers are the document's
  own order, not the printed folio;
* `/Contents` streams, decoded with `zlib.decompress` for FlateDecode (also
  ASCIIHex / ASCII85); `Tj`, `TJ`, `'`, `"` text operators; `/Fm` form
  XObjects with their own `/Resources` and `/Matrix`;
* `/ToUnicode` CMaps (`beginbfchar` / `beginbfrange`, 1- and 2-byte codes) for
  glyph -> unicode; unmapped glyphs become U+FFFD and are counted, never guessed;
* lines coalesced by `Td`/`TD`/`Tm`/`T*` y-position, then 1- vs 2-column layout
  from the x-histogram of line left edges, with left-column-then-right-column
  reading order and cross-column / cross-page continuation candidates;
* running headers/footers by repeated-text detection across pages (and bare
  page numbers), dropped and listed with their bbox;
* crude tables: a run of 2+ lines with 3+ x-separated cells, emitted as row
  arrays with page anchors, `confidence` and `table_candidate` when weak.

Optional accelerators are probed, never required: pdftotext, pdftoppm, mutool,
tesseract (binaries) and pypdf, pdfminer, fitz (imports). When one is present
its text is used as a fidelity cross-check and to fill a page the built-in
engine could read as no-text; the built-in engine still supplies coordinates,
column order and anchors. Nothing present is fine: the built-in parser runs.

Usage
-----
  python3 pdf_layout.py --pdf /input/paper.pdf --json-out /app/work/layout.json
  python3 pdf_layout.py --pdf /input/paper.pdf --text-out /app/work/paper.txt
  python3 pdf_layout.py --input-dir /input --pages 1-8 --reading-order auto
  python3 pdf_layout.py --case /input/case.json --input-dir /input --json-out out.json
  python3 pdf_layout.py --pdf paper.pdf --reading-order two-column --engine builtin
  python3 pdf_layout.py --check-evidence /app/output/result.json --layout /app/work/layout.json
  python3 pdf_layout.py --self-test

Exit codes
----------
  0  extraction produced (flags are data, not failures)
  1  --fail-on-unreadable and a page had no text layer, or --check-evidence found a
     quote that is not in the layout
  2  unreadable input (not a PDF, unknown file) or usage error

Degradation path
----------------
  built-in parser  -> always available, coordinates + reading order + anchors
  + pdftotext      -> text cross-check, per-page character agreement report
  + fitz/pypdf/pdfminer -> same cross-check when no poppler binary exists
  + tesseract      -> only announced in `ocr_hint`; this tool never OCRs, so a
                      scanned page stays honestly unreadable instead of being
                      filled with guessed characters.
"""

import argparse
import base64
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zlib

VERSION = "1.0"
_WSB = b"\x00\t\n\x0c\r "
_DELIM = b"()<>[]{}/%"
_NUM_RE = re.compile(rb"[+-]?(?:\d+\.?\d*|\.\d+)")
_REF_RE = re.compile(rb"\s+(\d+)\s+R(?![A-Za-z0-9])")
_OBJ_RE = re.compile(rb"(?<![0-9])(\d+)\s+(\d+)\s+obj\b")
_TERMINAL = ".!?。！？：:；;…"
_NUM_CELL = re.compile(r"^[-+±]?[\d.,]+(?:\s*[%‰]|\s*[A-Za-zµμ/][A-Za-z0-9/^\-]{0,6})?$")
_HEAD_NUM = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){0,3})[\.、)]?\s+\S")
_HEAD_WORD = ("abstract", "摘要", "introduction", "引言", "keywords", "关键词",
              "references", "参考文献", "conclusion", "结论", "methods",
              "方法", "results", "结果", "discussion", "讨论", "acknowledg",
              "致谢", "appendix", "附录", "绪论", "材料与方法")
_PAGE_NO = re.compile(r"^\s*[-–—]?\s*(?:page|p\.)?\s*(?:\d{1,4}|[ivxlcdm]{1,7})\s*[-–—]?\s*$", re.I)


class Name(bytes):
    """A PDF name object (kept as bytes so comparisons stay cheap)."""


class Ref(object):
    __slots__ = ("num",)

    def __init__(self, num):
        self.num = num

    def __repr__(self):
        return "%d 0 R" % self.num


# ------------------------------------------------------------------ tokenizer

def _lit_string(buf, i):
    depth, out = 1, bytearray()
    i += 1
    n = len(buf)
    esc = {0x6e: 10, 0x72: 13, 0x74: 9, 0x62: 8, 0x66: 12}
    while i < n:
        c = buf[i]
        if c == 0x5C:                       # backslash
            i += 1
            if i >= n:
                break
            e = buf[i]
            if e in esc:
                out.append(esc[e]); i += 1
            elif e in (10, 13):
                i += 2 if (e == 13 and i + 1 < n and buf[i + 1] == 10) else 1
            elif 0x30 <= e <= 0x37:
                oct_d = b""
                for _ in range(3):
                    if i < n and 0x30 <= buf[i] <= 0x37:
                        oct_d += buf[i:i + 1]; i += 1
                    else:
                        break
                out.append(int(oct_d, 8) & 0xFF)
            else:
                out.append(e); i += 1
        elif c == 0x28:
            depth += 1; out.append(c); i += 1
        elif c == 0x29:
            depth -= 1
            if depth == 0:
                i += 1
                break
            out.append(c); i += 1
        else:
            out.append(c); i += 1
    return bytes(out), i


def _hex_string(buf, i):
    j = buf.find(b">", i + 1)
    if j < 0:
        j = len(buf)
    raw = re.sub(rb"[^0-9A-Fa-f]", b"", buf[i + 1:j])
    if len(raw) % 2:
        raw += b"0"
    try:
        return bytes.fromhex(raw.decode("ascii")), j + 1
    except ValueError:
        return b"", j + 1


def _next_token(buf, i):
    """Return ((kind, value), next_index). kind in num/str/name/arr/dict/ref/op."""
    n = len(buf)
    while i < n:
        c = buf[i]
        if c in _WSB:
            i += 1
        elif c == 0x25:                      # % comment
            while i < n and buf[i] not in (10, 13):
                i += 1
        else:
            break
    if i >= n:
        return None, i
    c = buf[i]
    if c == 0x28:
        s, i = _lit_string(buf, i)
        return ("str", s), i
    if c == 0x3C:
        if buf[i:i + 2] == b"<<":
            i += 2
            out = {}
            while True:
                tok, i = _next_token(buf, i)
                if tok is None:
                    return ("dict", out), i
                if tok[0] == "op" and tok[1] in (b">>", b">"):
                    return ("dict", out), i
                key = tok[1] if tok[0] == "name" else b""
                val, i = _next_token(buf, i)
                if val is not None and key:
                    out[key] = val
        s, i = _hex_string(buf, i)
        return ("str", s), i
    if c == 0x5B:
        i += 1
        out = []
        while True:
            tok, i = _next_token(buf, i)
            if tok is None:
                return ("arr", out), i
            if tok[0] == "op" and tok[1] == b"]":
                return ("arr", out), i
            out.append(tok)
    if c == 0x2F:
        j = i + 1
        while j < n and buf[j] not in _DELIM and buf[j] not in _WSB:
            j += 1
        return ("name", buf[i + 1:j]), j
    if c in b"0123456789+-.":
        m = _NUM_RE.match(buf, i)
        if m:
            raw = m.group(0)
            val = float(raw) if (b"." in raw or b"e" in raw.lower()) else float(int(raw))
            j = m.end()
            r = _REF_RE.match(buf, j)
            if r:
                return ("ref", int(m.group(0))), r.end()
            return ("num", val), j
    if c == 0x5D or c == 0x3E:
        return ("op", buf[i:i + 1]), i + 1
    j = i
    while j < n and buf[j] not in _DELIM and buf[j] not in _WSB:
        j += 1
    if j == i:
        j = i + 1
    word = buf[i:j]
    if word == b"true":
        return ("bool", True), j
    if word == b"false":
        return ("bool", False), j
    return ("op", word), j


def _value(tok):
    k = tok[0]
    if k == "num" or k == "bool" or k == "str":
        return tok[1]
    if k == "name":
        return Name(tok[1])
    if k == "ref":
        return Ref(tok[1])
    if k == "arr":
        return [_value(t) for t in tok[1]]
    if k == "dict":
        return dict((kk, _value(vv)) for kk, vv in tok[1].items())
    return tok[1]


def _first_value(raw):
    tok, _ = _next_token(raw or b"", 0)
    return _value(tok) if tok else None


# ------------------------------------------------------------------ streams

def _inflate(data):
    for wbits in (15, -15, 47):
        try:
            return zlib.decompress(data, wbits)
        except zlib.error:
            continue
    try:                                    # trailing junk after the deflate block
        d = zlib.decompressobj(15)
        out = d.decompress(data) + d.flush()
        return out
    except zlib.error:
        return b""


def _unhex(data):
    j = data.find(b">")
    raw = re.sub(rb"[^0-9A-Fa-f]", b"", data[:j if j >= 0 else len(data)])
    if len(raw) % 2:
        raw += b"0"
    try:
        return bytes.fromhex(raw.decode("ascii"))
    except ValueError:
        return b""


def _un85(data):
    try:
        return base64.a85decode(data, adobe=True)
    except Exception:
        return b""


class Doc(object):
    """A scanned PDF: object number -> (dictionary bytes, raw stream bytes)."""

    def __init__(self, data):
        self.data = data
        self.objs = {}
        self.decode_failures = []
        self._fonts = {}
        self.encrypted = bool(re.search(rb"/Encrypt[\s/<\d]", data))
        self._scan()
        self._expand_objstm()

    def _scan(self):
        skip = 0
        for m in _OBJ_RE.finditer(self.data):
            num = int(m.group(1))
            if m.start() < skip or num in self.objs:
                continue
            start = m.end()
            s_at = self.data.find(b"stream", start)
            e_at = self.data.find(b"endobj", start)
            if e_at < 0:
                e_at = len(self.data)
            if s_at >= 0 and s_at < e_at:
                head = self.data[start:s_at]
                ds = s_at + 6
                if self.data[ds:ds + 2] == b"\r\n":
                    ds += 2
                elif self.data[ds:ds + 1] in (b"\n", b"\r"):
                    ds += 1
                ln = _first_value(head)
                ln = None
                lm = re.search(rb"/Length\s+(\d+)", head)
                if lm:
                    ln = int(lm.group(1))
                de = self.data.find(b"endstream", ds)
                if de < 0:
                    de = len(self.data)
                end = ds + ln if (ln is not None and ds + ln <= max(de, ds + ln)) else de
                raw = self.data[ds:end]
                self.objs[num] = (head, raw)
                skip = max(de + 9, self.data.find(b"endobj", de) + 6)
            else:
                self.objs[num] = (self.data[start:e_at], None)

    def _expand_objstm(self):
        for num in sorted(self.objs):
            body, raw = self.objs[num]
            if raw is None:
                continue
            d = _first_value(body)
            if not isinstance(d, dict) or d.get(b"Type") != b"ObjStm":
                continue
            data = self.decode(num)
            try:
                n = int(d.get(b"N", 0))
                first = int(d.get(b"First", 0))
            except (TypeError, ValueError):
                continue
            try:
                head = data[:first].split()
                pairs = [(int(head[2 * k]), int(head[2 * k + 1])) for k in range(n)
                         if 2 * k + 1 < len(head)]
            except (IndexError, ValueError):
                continue
            for k, (onum, off) in enumerate(pairs):
                if onum in self.objs:
                    continue
                stop = first + (pairs[k + 1][1] if k + 1 < len(pairs) else len(data) - first)
                self.objs[onum] = (data[first + off:stop], None)

    def dict_of(self, ref):
        num = ref.num if isinstance(ref, Ref) else ref
        body = self.objs.get(num, (None, None))[0]
        d = _first_value(body) if body else None
        return d if isinstance(d, dict) else {}

    def decode(self, num):
        body, raw = self.objs.get(num, (None, None))
        if raw is None:
            return b""
        d = _first_value(body) if body else {}
        d = d if isinstance(d, dict) else {}
        filt = d.get(b"Filter")
        names = [filt] if isinstance(filt, Name) else (filt if isinstance(filt, list) else [])
        data = raw
        for f in names:
            f = bytes(f) if isinstance(f, (Name, bytes)) else b""
            if f in (b"FlateDecode", b"Fl"):
                data = _inflate(data)
            elif f in (b"ASCIIHexDecode", b"AHx"):
                data = _unhex(data)
            elif f in (b"ASCII85Decode", b"A85"):
                data = _un85(data)
            else:
                self.decode_failures.append(num)
                return b""
            if not data:
                self.decode_failures.append(num)
                return b""
        return data

    def stream_of(self, ref):
        return self.decode(ref.num if isinstance(ref, Ref) else ref)

    def font_decoder(self, ref):
        num = ref.num if isinstance(ref, Ref) else None
        if num is not None and num in self._fonts:
            return self._fonts[num]
        d = self.dict_of(ref)
        cmap, two = {}, False
        tu = d.get(b"ToUnicode")
        if isinstance(tu, Ref):
            raw = self.stream_of(tu)
            if raw:
                cmap, two = _parse_cmap(raw)
        enc = d.get(b"Encoding")
        if isinstance(enc, Name) and b"Identity" in bytes(enc):
            two = True
        if cmap and max(cmap) > 255:
            two = True
        dec = (cmap, two) if (cmap or two) else None
        if num is not None:
            self._fonts[num] = dec
        return dec


def _parse_cmap(raw):
    cmap, two = {}, False
    cs = re.search(rb"begincodespacerange\s*<([0-9A-Fa-f]+)>", raw)
    if cs and len(cs.group(1)) >= 4:
        two = True
    for block in re.finditer(rb"beginbfchar(.*?)endbfchar", raw, re.S):
        for src, dst in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block.group(1)):
            cmap[int(src, 16)] = _uni(dst)
    for block in re.finditer(rb"beginbfrange(.*?)endbfrange", raw, re.S):
        pat = rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(?:<([0-9A-Fa-f]+)>|\[(.*?)\])"
        for m in re.finditer(pat, block.group(1), re.S):
            lo, hi = int(m.group(1), 16), min(int(m.group(2), 16), int(m.group(1), 16) + 4000)
            if m.group(3):
                base = _uni(m.group(3))
                for k in range(lo, hi + 1):
                    cmap[k] = base[:-1] + chr(ord(base[-1]) + (k - lo)) if base else base
            else:
                for k, h in zip(range(lo, hi + 1), re.findall(rb"<([0-9A-Fa-f]+)>", m.group(4) or b"")):
                    cmap[k] = _uni(h)
    return cmap, two


def _uni(hexbytes):
    try:
        b = bytes.fromhex(hexbytes.decode("ascii"))
        return b.decode("utf-16-be", "replace")
    except (ValueError, UnicodeDecodeError):
        return ""


def _decode_text(dec, bs):
    """Return (text, unmapped_count). Never invents a glyph."""
    if dec is None:
        return bs.decode("cp1252", "replace"), 0
    cmap, two = dec
    out, missing = [], 0
    if two:
        for k in range(0, len(bs) - 1, 2):
            code = (bs[k] << 8) | bs[k + 1]
            ch = cmap.get(code)
            if ch is None:
                ch = "\ufffd"; missing += 1
            out.append(ch)
        return "".join(out), missing
    for byte in bs:
        ch = cmap.get(byte)
        if ch is None:
            ch = bytes([byte]).decode("cp1252", "replace")
            if byte >= 0x20:
                missing += 1
        out.append(ch)
    return "".join(out), missing


# ------------------------------------------------------------------ content

def _mm(m, n):
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return [a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D,
            e * A + f * C + E, e * B + f * D + F]


def _dev(tm, ctm):
    a, b, c, d, e, f = tm
    A, B, C, D, E, F = ctm
    return e * A + f * C + E, e * B + f * D + F, abs(A * D - B * C) ** 0.5


def _adv(text, size):
    units = 0.0
    for ch in text:
        units += 1.0 if ord(ch) >= 0x2E80 else (0.5 if ch != " " else 0.28)
    return units * size


def _run_content(doc, data, res, spans, depth=0, ctm=(1.0, 0.0, 0.0, 1.0, 0.0, 0.0)):
    if depth > 3 or not data:
        return
    fonts = _as_map(doc, (res or {}).get(b"Font"))
    xobjs = _as_map(doc, (res or {}).get(b"XObject"))
    ctm = list(ctm)
    stack, ops = [], []
    tm, tlm = [1, 0, 0, 1, 0, 0], [1, 0, 0, 1, 0, 0]
    font, size, lead, tz, tc, tw = None, 10.0, 0.0, 100.0, 0.0, 0.0
    i = 0

    def show(bs):
        text, missing = _decode_text(font, bs)
        if text:
            x, y, sc = _dev(tm, ctm)
            sz = max(size * sc, 0.5)
            spans.append({"text": text, "x": x, "y": y, "size": sz,
                          "w": _adv(text, sz), "seq": len(spans),
                          "unmapped": missing, "op": b"Tj"})
        tm[4] += (_adv(text, size) + tc * len(text) + tw * text.count(" ")) * tz / 100.0

    while i < len(data):
        tok, i = _next_token(data, i)
        if tok is None:
            break
        if tok[0] != "op":
            ops.append(tok)
            continue
        op, args = tok[1], ops
        ops = []
        if op == b"q":
            stack.append(list(ctm))
        elif op == b"Q":
            if stack:
                ctm = stack.pop()
        elif op == b"cm" and len(args) >= 6:
            ctm = _mm([float(_value(a)) if isinstance(_value(a), float) else 0.0
                       for a in args[-6:]], ctm)
        elif op == b"BT":
            tm, tlm = [1, 0, 0, 1, 0, 0], [1, 0, 0, 1, 0, 0]
        elif op == b"Tf" and len(args) >= 2:
            name = _value(args[-2])
            size = _value(args[-1]) if isinstance(_value(args[-1]), float) else 10.0
            ref = fonts.get(bytes(name)) if isinstance(name, (Name, bytes)) else None
            font = doc.font_decoder(ref) if ref is not None else None
        elif op == b"TL" and args:
            lead = _value(args[-1]) if isinstance(_value(args[-1]), float) else 0.0
        elif op in (b"Td", b"TD") and len(args) >= 2:
            tx = _value(args[-2]) if isinstance(_value(args[-2]), float) else 0.0
            ty = _value(args[-1]) if isinstance(_value(args[-1]), float) else 0.0
            if op == b"TD":
                lead = -ty
            tlm = _mm([1, 0, 0, 1, tx, ty], tlm)
            tm = list(tlm)
        elif op == b"Tm" and len(args) >= 6:
            nums = [_value(a) if isinstance(_value(a), float) else 0.0 for a in args[-6:]]
            tm, tlm = list(nums), list(nums)
        elif op == b"T*":
            tlm = _mm([1, 0, 0, 1, 0, -lead], tlm)
            tm = list(tlm)
        elif op == b"Tj" and args and args[-1][0] == "str":
            show(_value(args[-1]))
        elif op == b"TJ" and args and args[-1][0] == "arr":
            for item in args[-1][1]:
                v = _value(item)
                if isinstance(v, bytes):
                    show(v)
                elif isinstance(v, float):
                    tm[4] -= v / 1000.0 * size * tz / 100.0
        elif op == b"'" and args and args[-1][0] == "str":
            tlm = _mm([1, 0, 0, 1, 0, -lead], tlm)
            tm = list(tlm)
            show(_value(args[-1]))
        elif op == b'"' and len(args) >= 3 and args[-1][0] == "str":
            tw = _value(args[-3]) if isinstance(_value(args[-3]), float) else tw
            tc = _value(args[-2]) if isinstance(_value(args[-2]), float) else tc
            tlm = _mm([1, 0, 0, 1, 0, -lead], tlm)
            tm = list(tlm)
            show(_value(args[-1]))
        elif op == b"Tc" and args:
            tc = _value(args[-1]) if isinstance(_value(args[-1]), float) else 0.0
        elif op == b"Tw" and args:
            tw = _value(args[-1]) if isinstance(_value(args[-1]), float) else 0.0
        elif op == b"Tz" and args:
            tz = _value(args[-1]) if isinstance(_value(args[-1]), float) else 100.0
        elif op == b"Do" and args:
            name = _value(args[-1])
            ref = xobjs.get(bytes(name)) if isinstance(name, (Name, bytes)) else None
            if isinstance(ref, Ref):
                xd = doc.dict_of(ref)
                if xd.get(b"Subtype") == b"Form":
                    m = xd.get(b"Matrix")
                    mat = [float(v) for v in m if isinstance(v, float)] if isinstance(m, list) else []
                    sub = _mm(mat[:6], ctm) if len(mat) >= 6 else ctm
                    inner = doc.stream_of(ref)
                    _run_content(doc, inner, _as_dict(doc, xd.get(b"Resources")) or res,
                                 spans, depth + 1, tuple(sub))
        elif op == b"BI":
            j = data.find(b"EI", i)
            i = (j + 2) if j >= 0 else len(data)


def _as_dict(doc, value):
    if isinstance(value, Ref):
        return doc.dict_of(value)
    if isinstance(value, dict):
        return value
    return {}


def _as_map(doc, value):
    d = _as_dict(doc, value)
    return dict((bytes(k), v) for k, v in d.items())


# ------------------------------------------------------------------ lines

def _needs_space(left, right):
    if not left or not right:
        return False
    a, b = left[-1], right[0]
    if ord(a) >= 0x2E80 or ord(b) >= 0x2E80:
        return False
    return (a.isalnum() or a in ".,;:%)]}") and (b.isalnum() or b in "([{")


def _line_from_group(group, page):
    sp = sorted(group["spans"], key=lambda s: (s["x"], s["seq"]))
    size = max(s["size"] for s in sp) or 10.0
    space_gap = max(1.6, 0.18 * size)
    text = ""
    x0 = sp[0]["x"]
    x1 = sp[0]["x"] + sp[0]["w"]
    prev, unmapped, ops = None, 0, set()
    for s in sp:
        if prev is not None:
            gap = s["x"] - (prev["x"] + prev["w"])
            if gap > space_gap and _needs_space(text, s["text"]):
                text += " "
        text += s["text"]
        x1 = max(x1, s["x"] + s["w"])
        unmapped += s.get("unmapped", 0)
        ops.add(s.get("op", b"Tj").decode("latin-1"))
        prev = s
    return {"page": page, "text": text.strip(), "cells": [text.strip()],
            "bbox": [round(x0, 1), round(group["y"] - size, 1),
                     round(x1, 1), round(group["y"] + 0.3 * size, 1)],
            "x0": x0, "x1": x1, "y": group["y"], "size": round(size, 1),
            "unmapped": unmapped, "source": "pdf:" + "+".join(sorted(ops))}


def _split_group(group):
    """Split one y-row into segments at wide x gaps: a column gutter or a table cell."""
    sp = sorted(group["spans"], key=lambda s: (s["x"], s["seq"]))
    limit = max(12.0, 2.4 * max(s["size"] for s in sp))
    parts, cur, prev = [], [sp[0]], sp[0]
    for s in sp[1:]:
        if s["x"] - (prev["x"] + prev["w"]) > limit:
            parts.append(cur)
            cur = [s]
        else:
            cur.append(s)
        prev = s
    parts.append(cur)
    return [{"y": group["y"], "spans": p} for p in parts]


def _cluster_lines(spans, page):
    """Spans -> y rows -> x segments -> lines, with table rows marked."""
    if not spans:
        return []
    spans = sorted(spans, key=lambda s: (-s["y"], s["x"], s["seq"]))
    groups = []
    for s in spans:
        if groups:
            g = groups[-1]
            if abs(g["y"] - s["y"]) <= max(2.5, 0.4 * max(s["size"], g["size"])):
                g["spans"].append(s)
                g["size"] = max(g["size"], s["size"])
                g["y"] = (g["y"] * (len(g["spans"]) - 1) + s["y"]) / len(g["spans"])
                continue
        groups.append({"y": s["y"], "size": s["size"], "spans": [s]})
    rows = [[_line_from_group(sub, page) for sub in _split_group(g)] for g in groups]
    wide = []
    for row in rows:
        lens = sorted(len(x["text"].strip()) for x in row)
        median = lens[len(lens) // 2] if lens else 0
        # 3+ segments are table cells only when they are short; long prose
        # segments are columns (a 3-column page must not become a table).
        wide.append(len(row) >= 3 and median <= 18)
    for k, row in enumerate(rows):
        if wide[k] and ((k > 0 and wide[k - 1]) or (k + 1 < len(rows) and wide[k + 1])):
            for line in row:
                line["_table"] = True
    return [line for row in rows for line in row]


# ------------------------------------------------------------------ layout

def _find_gutter(lines, page_w):
    """Find the x position of the widest vertical whitespace band inside the text block.

    The band must be crossed by at most ~20% of the lines, so a full-width
    title or abstract is tolerated while a justified single column is not: every
    x position inside a single column is covered by its own line.
    """
    n = len(lines)
    if n < 6:
        return None
    edges = sorted(set([round(l["x0"], 1) for l in lines] +
                       [round(l["x1"], 1) for l in lines]))
    best = None
    for k in range(len(edges) - 1):
        a, b = edges[k], edges[k + 1]
        if b - a < max(6.0, 0.01 * page_w):
            continue
        mid = (a + b) / 2.0
        if not (0.25 * page_w <= mid <= 0.80 * page_w):
            continue
        cover = sum(1 for l in lines if l["x0"] < mid < l["x1"])
        if cover > max(1, int(0.20 * n)):
            continue
        left = [l for l in lines if l["x0"] < mid - 2 and l["x1"] <= mid + 2]
        right = [l for l in lines if l["x0"] >= mid - 2]
        crossing = [l for l in lines if l["x0"] < mid - 2 and l["x1"] > mid + 2]
        if len(left) >= 3 and len(right) >= 3 and len(crossing) <= max(2, int(0.25 * n)):
            score = (min(len(left), len(right)) - 2 * len(crossing)) - 10 * cover
            if best is None or score > best[0]:
                best = (score, mid)
    return best[1] if best else None


def _columns(lines, page_w, depth=0):
    """Split body lines into columns, left to right. Returns (columns, splits, crossers)."""
    if len(lines) < 6 or depth >= 2:
        return [lines], [], []
    split = _find_gutter(lines, page_w)
    if split is None:
        return [lines], [], []
    left = [l for l in lines if l["x0"] < split - 2 and l["x1"] <= split + 2]
    right = [l for l in lines if l["x0"] >= split - 2]
    cross = [l for l in lines if l["x0"] < split - 2 and l["x1"] > split + 2]
    if len(left) < 3 or len(right) < 3:
        return [lines], [], []
    sub_cols, sub_splits, sub_cross = _columns(right, page_w, depth + 1)
    return [left] + sub_cols, [split] + sub_splits, cross + sub_cross


def _order_lines(lines, mode, page_w):
    """Return (ordered lines, layout, notes). Table rows keep row-major order."""
    if not lines:
        return [], "single-column", {}
    notes = {}
    tables = [l for l in lines if l.get("_table")]
    body = [l for l in lines if not l.get("_table")]
    for l in tables:
        l["column"] = "table"
    cols, splits, cross = _columns(body, page_w) if mode != "single" else ([body], [], [])
    if mode == "two-column" and len(cols) == 1:
        notes["note"] = ("reading-order forced two-column but no gutter was found on this "
                         "page; fell back to single-column")
    if len(cols) == 1:
        return sorted(lines, key=lambda l: (-l["y"], l["x0"])), "single-column", notes
    layout = "two-column" if len(cols) == 2 else "multi-column"
    col_top = max([l["y"] for c in cols for l in c]) if any(cols) else 0
    head = [l for l in cross if l["y"] >= col_top - 1]
    tail = [l for l in cross if l["y"] < col_top - 1]
    ordered = sorted(head, key=lambda l: (-l["y"], l["x0"]))
    for l in head:
        l["column"] = "full"
    for nl, col in enumerate(cols, 1):
        ordered += sorted(col, key=lambda l: (-l["y"], l["x0"]))
        label = ("left" if nl == 1 else "right") if len(cols) == 2 else "col%d" % nl
        for l in col:
            l["column"] = label
    for l in tail:
        l["column"] = "full"
        l["order_uncertain"] = True
    ordered += sorted(tail, key=lambda l: (-l["y"], l["x0"]))
    for l in tables:
        l["order_uncertain"] = True
    ordered += sorted(tables, key=lambda l: (-l["y"], l["x0"]))
    if tail:
        notes["note"] = ("%d full-width line(s) below the column top are appended in y order "
                         "and marked order_uncertain" % len(tail))
    if tables:
        notes["table_note"] = ("%d table cell line(s) appended in row-major order after the "
                               "columns; use pages[].tables for the row arrays" % len(tables))
    if len(cols) > 2:
        notes["column_note"] = ("%d columns detected; reading order is column by column, "
                                "left to right" % len(cols))
    return ordered, layout, notes


def _norm_line(text):
    t = re.sub(r"\d+", "#", text.strip().lower())
    t = re.sub(r"[^0-9a-z\u4e00-\u9fff#]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _strip_running(pages):
    """Drop repeated top/bottom-band text and lone page numbers, page by page."""
    if not pages:
        return
    counts = {}
    for p in pages:
        top, bottom = 0.88 * p["height"], 0.12 * p["height"]
        seen = set()
        for l in p["lines"]:
            if l["y"] >= top or l["y"] <= bottom:
                key = _norm_line(l["text"])
                if key and key not in seen:
                    seen.add(key)
                    counts[key] = counts.get(key, 0) + 1
    need = max(2, int(0.5 * len(pages) + 0.999))
    for p in pages:
        top, bottom = 0.88 * p["height"], 0.12 * p["height"]
        keep = []
        for l in p["lines"]:
            band = l["y"] >= top or l["y"] <= bottom
            key = _norm_line(l["text"])
            alone = sum(1 for o in p["lines"] if abs(o["y"] - l["y"]) <= 3.0) == 1
            count = counts.get(key, 0)
            # A sentence-like line (>40 chars ending in terminal punctuation) is
            # body text even by position; only a 3rd repetition makes it a
            # running head, so a two-page excerpt does not lose a real sentence.
            sentence_like = (len(l["text"]) > 40 and
                             l["text"].rstrip().endswith(tuple(_TERMINAL)))
            reason = None
            if (band and key and count >= need and len(l["text"]) <= 160
                    and (count >= 3 or not sentence_like)):
                reason = "repeated_running_text:%s" % key[:60]
            elif (band and alone and not l.get("_table") and len(l["text"]) <= 6
                  and _PAGE_NO.match(l["text"])):
                reason = "page_number"
            if reason:
                p["dropped"].append({"page": p["page"], "text": l["text"],
                                     "bbox": l["bbox"], "y": round(l["y"], 1),
                                     "reason": reason})
            else:
                keep.append(l)
        p["lines"] = keep


def _role(line, median_size):
    t = line["text"].strip()
    low = t.lower()
    if len(t) <= 120:
        m = _HEAD_NUM.match(t)
        if (m and len(t) <= 90 and not t.endswith((".", "。", ",", "，"))
                and (line["size"] >= median_size * 0.98 or len(m.group(1).split(".")) >= 2)):
            line["role"] = "heading_candidate"
            line["heading_level"] = 1 + m.group(1).count(".")
            return
        for word in _HEAD_WORD:
            if low.startswith(word) and len(t) <= 40:
                line["role"] = "heading_candidate"
                line["heading_level"] = 1
                return
    if re.search(r"[=≈≤≥∑∫√±×÷]", t) and re.search(r"[\(（]\s*\d{1,3}\s*[\)）]\s*$", t):
        line["role"] = "equation_candidate"
        line["equation_number"] = re.search(r"[\(（]\s*(\d{1,3})\s*[\)）]\s*$", t).group(1)


def _tables(pages, max_cells=12):
    """Crude tables: consecutive same-y rows of 3+ x-separated cell lines."""
    for p in pages:
        lines = p["lines"]
        tables, i = [], 0

        def row_at(k):
            row = [lines[k]]
            j = k + 1
            while j < len(lines) and abs(lines[j]["y"] - lines[k]["y"]) <= 3.0:
                row.append(lines[j])
                j += 1
            return row, j

        while i < len(lines):
            row, j = row_at(i)
            ok = 3 <= len(row) <= max_cells and all(x["text"].strip() for x in row)
            if not ok:
                i = j
                continue
            run, k = [row], j
            while k < len(lines):
                nxt, m = row_at(k)
                if 3 <= len(nxt) <= max_cells and all(x["text"].strip() for x in nxt):
                    run.append(nxt)
                    k = m
                else:
                    break
            if len(run) >= 2:
                counts = [len(r) for r in run]
                cells = [[x["text"].strip() for x in r] for r in run]
                numeric = sum(1 for r in cells for c in r if _NUM_CELL.match(c))
                total = sum(counts) or 1
                consistent = len(set(counts)) == 1
                confidence = ("high" if (len(run) >= 3 and consistent and numeric / total >= 0.3)
                              else ("medium" if consistent else "low"))
                bbox = [min(x["bbox"][0] for r in run for x in r),
                        min(x["bbox"][1] for r in run for x in r),
                        max(x["bbox"][2] for r in run for x in r),
                        max(x["bbox"][3] for r in run for x in r)]
                tables.append({
                    "page": p["page"], "table_index": len(tables) + 1,
                    "rows": cells, "row_count": len(run),
                    "col_count": max(counts), "cell_counts": counts,
                    "confidence": confidence, "verified": False,
                    "table_candidate": confidence == "low",
                    "anchor_blocks": [run[0][0].get("block_index"),
                                      run[-1][-1].get("block_index")],
                    "bbox": bbox})
                for r in run:
                    for x in r:
                        x["role"] = "table_cell"
                        x["table_index"] = len(tables)
                i = k
            else:
                i = j
        p["tables"] = tables


# ------------------------------------------------------------------ accelerators

def probe_accelerators():
    out = {}
    for name in ("pdftotext", "pdftoppm", "mutool", "tesseract"):
        out[name] = shutil.which(name) or None
    for mod in ("pypdf", "pdfminer", "fitz"):
        try:
            __import__(mod)
            out[mod] = "importable"
        except Exception:
            out[mod] = None
    return out


def _acc_pdftotext(path):
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    try:
        proc = subprocess.run([exe, "-layout", "-enc", "UTF-8", path, "-"],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0 or not proc.stdout:
        return None
    return _split_pages(proc.stdout.decode("utf-8", "replace"))


def _split_pages(text):
    return dict((k + 1, t) for k, t in enumerate(text.split("\f")))


def _acc_python(path):
    try:
        import fitz
        doc = fitz.open(path)
        return dict((i + 1, page.get_text("text") or "") for i, page in enumerate(doc))
    except Exception:
        pass
    try:
        from pypdf import PdfReader
        reader = PdfReader(path)
        return dict((i + 1, (p.extract_text() or "")) for i, p in enumerate(reader.pages))
    except Exception:
        pass
    try:
        from pdfminer.high_level import extract_text
        return {1: extract_text(path) or ""}
    except Exception:
        return None


def accelerator_text(path):
    """Return (tool_name, {page: text}) from the first working accelerator."""
    for name, fn in (("pdftotext", _acc_pdftotext), ("python_pdf", _acc_python)):
        try:
            got = fn(path)
        except Exception:
            continue
        if got and any(v.strip() for v in got.values()):
            return name, got
    return None, {}


def _text_lines(text, page, source):
    out = []
    for k, raw in enumerate(text.splitlines(), 1):
        t = raw.strip()
        if t:
            out.append({"page": page, "block_index": k, "text": t, "cells": [t],
                        "bbox": None, "x0": None, "x1": None, "y": None,
                        "size": None, "unmapped": 0, "source": source})
    return out


# ------------------------------------------------------------------ input

def _pdf_candidates(dirs):
    found = []
    for d in dirs:
        if not d or not os.path.isdir(d):
            continue
        for pat in ("*.pdf", "*.PDF", "*.Pdf"):
            found.extend(glob.glob(os.path.join(d, "**", pat), recursive=True))
    uniq = sorted(set(os.path.abspath(p) for p in found))
    return sorted(uniq, key=lambda p: (-(os.path.getsize(p) if os.path.exists(p) else 0), p))


def resolve_input(pdf, input_dir, case_path):
    notes = []
    chosen = None
    if pdf:
        if os.path.isfile(pdf):
            chosen = os.path.abspath(pdf)
        elif os.path.isdir(pdf):
            got = _pdf_candidates([pdf])
            chosen = got[0] if got else None
        elif glob.has_magic(pdf):
            got = sorted(glob.glob(pdf))
            chosen = os.path.abspath(got[0]) if got else None
        else:
            # An explicit file name that does not exist must not silently become
            # a different PDF: say what is there and let the agent decide.
            near = _pdf_candidates([os.path.dirname(os.path.abspath(pdf)) or "."])
            return None, ["--pdf %r does not exist and is not a directory or glob%s"
                          % (pdf, "; candidate PDFs nearby: " +
                             ", ".join(os.path.basename(p) for p in near[:6]) if near else "")]
    dirs = [input_dir] if input_dir else []
    if chosen is None or input_dir:
        dirs += [d for d in ("/input", "/app/input", "/app/work", ".") if os.path.isdir(d)]
        got = _pdf_candidates(dirs)
        if chosen is None and got:
            chosen = got[0]
    if chosen is None and case_path and os.path.isfile(case_path):
        try:
            with open(case_path, "r", encoding="utf-8-sig") as fh:
                blob = fh.read()
        except (OSError, UnicodeDecodeError):
            blob = ""
        for name in sorted(set(re.findall(r"[^\s\"'<>|]+\.pdf", blob))):
            base = os.path.basename(name)
            got = _pdf_candidates(["/input", "/app/input", "."])
            hit = [p for p in got if os.path.basename(p) == base]
            if hit:
                chosen = hit[0]
                notes.append("PDF located through case.json reference %r" % base)
                break
    if chosen:
        others = [p for p in _pdf_candidates([os.path.dirname(chosen)]) if p != chosen]
        if others:
            notes.append("other PDFs in the same directory (not processed): %s"
                         % ", ".join(os.path.basename(p) for p in others[:6]))
    return chosen, notes


def parse_pages(spec, total):
    if not spec:
        return list(range(1, total + 1))
    sel = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part[1:]:
            a, b = part.split("-", 1)
            lo = int(a) if a.strip() else 1
            hi = int(b) if b.strip() else total
            sel.update(range(lo, hi + 1))
        else:
            sel.add(int(part))
    return sorted(p for p in sel if 1 <= p <= total)


# ------------------------------------------------------------------ main work

def _page_nodes(doc):
    nodes, seen = [], set()

    def walk(ref, inherited, depth):
        if depth > 40:
            return
        num = ref.num if isinstance(ref, Ref) else ref
        if num in seen:
            return
        seen.add(num)
        d = doc.dict_of(num)
        if not d:
            return
        inh = dict(inherited)
        for key in (b"Resources", b"MediaBox", b"CropBox"):
            if key in d:
                inh[key] = d[key]
        kids = d.get(b"Kids")
        if isinstance(kids, list):
            for kid in kids:
                walk(kid, inh, depth + 1)
        elif d.get(b"Type") == b"Page" or b"Contents" in d:
            nodes.append((num, d, inh))

    root = None
    for num in sorted(doc.objs):
        d = doc.dict_of(num)
        if d.get(b"Type") == b"Catalog":
            root = d.get(b"Pages")
            break
    if root is not None:
        walk(root, {}, 0)
    if not nodes:
        for num in sorted(doc.objs):
            d = doc.dict_of(num)
            if d.get(b"Type") == b"Page":
                nodes.append((num, d, {}))
    return nodes


def _box(value, default=(612.0, 792.0)):
    if isinstance(value, list) and len(value) >= 4:
        nums = [v for v in value if isinstance(v, float)]
        if len(nums) >= 4:
            return abs(nums[2] - nums[0]) or default[0], abs(nums[3] - nums[1]) or default[1]
    return default


def _refs(value):
    if isinstance(value, Ref):
        return [value.num]
    if isinstance(value, list):
        return [v.num for v in value if isinstance(v, Ref)]
    return []


def process(path, page_spec="", order_mode="auto", engine="auto", use_accel=True):
    result = {"tool": "pdf_layout.py", "version": VERSION, "status": "unable",
              "input": {"path": path}, "engine": {}, "document": {}, "summary": {},
              "pages": [], "tables": [], "continuations": [], "warnings": [],
              "uncertainty": []}
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        result["error"] = "cannot read %s: %s" % (path, exc)
        result["warnings"].append(result["error"])
        return result
    result["input"].update({"bytes": len(data),
                            "sha256": hashlib.sha256(data).hexdigest()[:32]})
    if not data.startswith(b"%PDF-"):
        result["error"] = "not a PDF (missing %PDF- header)"
        result["warnings"].append(result["error"])
        return result
    ver = re.match(rb"%PDF-(\d+\.\d+)", data)
    result["input"]["pdf_version"] = ver.group(1).decode("ascii") if ver else "unknown"

    accel = probe_accelerators() if use_accel else {}
    result["engine"] = {"builtin": "pdf_layout-%s" % VERSION,
                        "accelerators": accel, "text_source": "builtin"}
    doc = Doc(data)
    result["input"]["encrypted"] = doc.encrypted
    nodes = _page_nodes(doc)
    total = len(nodes)
    result["document"] = {"pages_in_tree": total, "reading_order_mode": order_mode,
                          "engine_used": engine}
    if total == 0:
        result["warnings"].append("no page objects found; the PDF may be damaged")
        return result
    try:
        selected = parse_pages(page_spec, total)
    except ValueError:
        result["warnings"].append("unparsable --pages %r; using all pages" % page_spec)
        selected = list(range(1, total + 1))
    if not selected:
        result["warnings"].append("--pages selected no page; using all pages")
        selected = list(range(1, total + 1))

    accel_name, accel_pages = (None, {})
    if use_accel and engine in ("auto", "accelerator"):
        try:
            accel_name, accel_pages = accelerator_text(path)
        except Exception:
            accel_name, accel_pages = None, {}
    if accel_name:
        result["engine"]["text_source"] = "builtin+%s" % accel_name

    pages = []
    for idx, (num, d, inh) in enumerate(nodes, 1):
        if idx not in selected:
            continue
        pw, ph = _box(inh.get(b"MediaBox") or d.get(b"MediaBox"))
        res = _as_dict(doc, inh.get(b"Resources") or d.get(b"Resources"))
        spans = []
        contents = d.get(b"Contents")
        cnums = _refs(contents)
        raw_len = 0
        for cnum in cnums:
            blob = doc.decode(cnum)
            raw_len += len(blob)
            _run_content(doc, blob, res, spans)
        images = 0
        xobjs = _as_dict(doc, res.get(b"XObject"))
        for v in xobjs.values():
            xd = _as_dict(doc, v)
            if xd.get(b"Subtype") == b"Image":
                images += 1
        lines = _cluster_lines(spans, idx)
        rec = {"page": idx, "width": round(pw, 1), "height": round(ph, 1),
               "obj": num, "content_bytes": raw_len, "image_xobjects": images,
               "lines": lines, "dropped": [], "tables": [], "notes": [],
               "text_layer_present": bool(lines), "text_layer_absent": False,
               "blank_page": False, "likely_scanned": False,
               "char_count": sum(len(l["text"]) for l in lines),
               "unmapped_glyphs": sum(l["unmapped"] for l in lines),
               "source": "pdf:content"}
        if not lines and images:
            rec["likely_scanned"] = True
        pages.append(rec)

    _strip_running(pages)

    all_cont = []
    for p in pages:
        ordered, layout, notes = _order_lines(p["lines"], order_mode, p["width"])
        for k, line in enumerate(ordered, 1):
            line["block_index"] = k
            if "_table" in line:
                line["table_row"] = line.pop("_table")
            line.setdefault("column", "full")
        sizes = sorted(l["size"] for l in ordered if l["size"]) or [10.0]
        median = sizes[len(sizes) // 2]
        for line in ordered:
            _role(line, median)
        p["lines"] = ordered
        p["layout"] = layout
        p["reading_order_note"] = "; ".join(v for v in (notes.get("note"),
                                                        notes.get("table_note")) if v) or None
        p["block_count"] = len(ordered)

    # accelerator cross-check / gap fill
    for p in pages:
        accel_text = (accel_pages.get(p["page"]) or "").strip()
        p["accelerator_chars"] = len(accel_text)
        if p["text_layer_present"]:
            continue
        p["lines"] = _text_lines(accel_text, p["page"], "accelerator:%s" % accel_name) if accel_text else []
        if p["lines"]:
            for k, line in enumerate(p["lines"], 1):
                line["block_index"] = k
            p.update({"text_layer_present": True, "source": "accelerator:%s" % accel_name,
                      "char_count": len(accel_text),
                      "notes": ["built-in parser found no text operators; text came from %s "
                                "without coordinates (bbox null, column unknown)" % accel_name]})
            p["layout"] = "unknown"
            p["block_count"] = len(p["lines"])
        elif p["image_xobjects"]:
            p.update({"text_layer_absent": True,
                      "notes": ["no text layer and no accelerator produced text; "
                                "page is likely a scan, not an empty page"]})
        elif p["content_bytes"] == 0:
            p["blank_page"] = True
            p["notes"].append("page has no content stream")
        else:
            p["text_layer_absent"] = True
            p["notes"].append("content stream has no text operators")

    for p in pages:
        if p.get("text_layer_absent"):
            p["ocr_hint"] = ("tesseract present; run OCR outside this skill before quoting this page"
                             if result["engine"].get("accelerators", {}).get("tesseract")
                             else "no OCR binary probed; report this page as unreadable")

    _tables(pages)

    # continuations
    for k, p in enumerate(pages):
        ordered = p["lines"]
        if not ordered:
            continue
        if p.get("layout") == "two-column":
            boundary = None
            for j in range(1, len(ordered)):
                if ordered[j - 1].get("column") == "left" and ordered[j].get("column") == "right":
                    boundary = j
                    break
            if boundary:
                prev = ordered[boundary - 1]
                nxt = ordered[boundary]
                if len(prev["text"]) > 25 and not prev["text"].rstrip().endswith(tuple(_TERMINAL)):
                    all_cont.append({"kind": "cross_column", "page": p["page"],
                                     "from_block": prev.get("block_index"),
                                     "to_block": nxt.get("block_index"),
                                     "last_line": prev["text"][-90:],
                                     "next_line": nxt["text"][:90],
                                     "reason": "left column ends mid-sentence; the sentence "
                                               "probably continues at the top of the right column"})
        last = ([l for l in ordered if l.get("column") != "table"] or ordered)[-1]
        if k + 1 < len(pages):
            nxt_page = pages[k + 1]
            following = [l for l in nxt_page["lines"] if l.get("column") != "table"]
            if following:
                first = following[0]
                tail = last["text"].rstrip()
                if tail.endswith("-") or tail.endswith("\u2010"):
                    all_cont.append({"kind": "hyphenation_split", "page": p["page"],
                                     "from_block": last.get("block_index"),
                                     "to_page": nxt_page["page"],
                                     "to_block": first.get("block_index"),
                                     "last_line": tail[-90:], "next_line": first["text"][:90],
                                     "reason": "line ends with a hyphen; join the fragments "
                                               "before quoting"})
                elif (len(tail) > 25 and not tail.endswith(tuple(_TERMINAL)) and
                      first["text"][:1].islower()):
                    all_cont.append({"kind": "cross_page", "page": p["page"],
                                     "from_block": last.get("block_index"),
                                     "to_page": nxt_page["page"],
                                     "to_block": first.get("block_index"),
                                     "last_line": tail[-90:], "next_line": first["text"][:90],
                                     "reason": "paragraph runs past the page break; check "
                                               "before treating the next page top as new text"})

    tables = []
    for p in pages:
        for t in p["tables"]:
            tables.append(t)

    result["pages"] = pages
    result["tables"] = tables
    result["continuations"] = all_cont
    result["document"]["pages_selected"] = [p["page"] for p in pages]
    result["summary"] = {
        "pages_processed": len(pages),
        "pages_with_text": sum(1 for p in pages if p["text_layer_present"]),
        "pages_without_text_layer": [p["page"] for p in pages if p.get("text_layer_absent")],
        "lines": sum(len(p["lines"]) for p in pages),
        "chars": sum(len(l["text"]) for p in pages for l in p["lines"]),
        "dropped_running_lines": sum(len(p["dropped"]) for p in pages),
        "tables": len(tables),
        "table_candidates": sum(1 for t in tables if t.get("table_candidate")),
        "heading_candidates": sum(1 for p in pages for l in p["lines"]
                                  if l.get("role") == "heading_candidate"),
        "equation_candidates": sum(1 for p in pages for l in p["lines"]
                                   if l.get("role") == "equation_candidate"),
        "continuations": len(all_cont),
        "unmapped_glyphs": sum(p.get("unmapped_glyphs", 0) for p in pages),
    }

    unc, blocking = [], []
    if result["summary"]["pages_without_text_layer"]:
        msg = ("pages with no text layer: %s — do not quote them and do not invent text"
               % ", ".join(str(x) for x in result["summary"]["pages_without_text_layer"]))
        unc.append(msg)
        blocking.append(msg)
    if doc.decode_failures:
        msg = ("streams whose filter is unsupported by the built-in decoder: %s"
               % ", ".join(str(x) for x in sorted(set(doc.decode_failures))[:8]))
        unc.append(msg)
        blocking.append(msg)
    if doc.encrypted:
        msg = "PDF declares /Encrypt; extracted text may be garbled or absent"
        unc.append(msg)
        blocking.append(msg)
    if result["summary"]["unmapped_glyphs"]:
        msg = ("%d glyphs had no /ToUnicode entry and are reported as U+FFFD"
               % result["summary"]["unmapped_glyphs"])
        unc.append(msg)
        if result["summary"]["unmapped_glyphs"] > 0.02 * max(result["summary"]["chars"], 1):
            blocking.append(msg)
    if accel_name:
        low = [p["page"] for p in pages if p["text_layer_present"] and
               p.get("accelerator_chars") and len(p["lines"]) and
               p["accelerator_chars"] < 0.6 * max(p["char_count"], 1)]
        if low:
            msg = ("built-in text is much shorter than %s on pages %s; check for lost "
                   "text before quoting" % (accel_name, ", ".join(str(x) for x in low[:8])))
            unc.append(msg)
            blocking.append(msg)
    if tables:
        unc.append("%d machine-detected table region(s); rows are unverified, confirm cells "
                   "against the page image or the caption" % len(tables))
    if any(l.get("order_uncertain") for p in pages for l in p["lines"]):
        unc.append("some lines (full-width or table cells) sit inside the column region; their "
                   "position in the reading order is marked order_uncertain")
    result["uncertainty"] = unc

    if not result["summary"]["lines"]:
        result["status"] = "unable"
        result["warnings"].append("no text extracted from any selected page")
    elif blocking:
        result["status"] = "partial"
    else:
        result["status"] = "success"
    return result


EVIDENCE_KEYS = ("evidence", "citations", "sources", "quotes", "references")


def _norm_ws(text):
    return re.sub(r"\s+", " ", text or "").strip()


def check_evidence(result_obj, layout):
    """Verify every evidence quote exists verbatim in the extracted lines.

    This is the mechanical form of "核得回": a quote that cannot be found on the
    page it cites is a fabrication, and it is reported as such.
    """
    pages = {}
    for p in layout.get("pages", []):
        for line in p.get("lines", []):
            pages.setdefault(p.get("page"), []).append((line.get("block_index"),
                                                        _norm_ws(line.get("text"))))
    items, key = None, None
    if isinstance(result_obj, dict):
        for name in EVIDENCE_KEYS:
            if isinstance(result_obj.get(name), list):
                items, key = result_obj[name], name
                break
        if items is None:
            for name, value in sorted(result_obj.items()):
                if isinstance(value, list) and value and all(
                        isinstance(v, dict) and ("quote" in v or "text" in v) for v in value):
                    items, key = value, name
                    break
    if items is None:
        return None, ["no evidence list found in the result (looked for %s)"
                      % ", ".join(EVIDENCE_KEYS)], None
    ok, fails = 0, []
    for i, item in enumerate(items, 1):
        if not isinstance(item, dict):
            fails.append("evidence[%d] is not an object" % i)
            continue
        quote = _norm_ws(item.get("quote") or item.get("text") or "")
        if not quote:
            fails.append("evidence[%d] carries no quote" % i)
            continue
        page = item.get("page")
        if isinstance(page, str) and page.strip().isdigit():
            page = int(page.strip())
        bucket = pages.get(page)
        if bucket is None:
            fails.append("evidence[%d] page %r is not in the layout" % (i, page))
            continue
        if not any(quote in text for _, text in bucket if text):
            fails.append("evidence[%d] quote not found verbatim on page %r: %r"
                         % (i, page, quote[:70]))
            continue
        block = item.get("block")
        if block is not None and all(str(b) != str(block) for b, _ in bucket):
            fails.append("evidence[%d] block %r does not exist on page %r" % (i, block, page))
            continue
        ok += 1
    return ok, fails, key


def as_text(result):
    out = ["# pdf_layout.py text extraction", "# input: %s" % result["input"].get("path"),
           "# status: %s" % result["status"], ""]
    for p in result["pages"]:
        out.append("--- page %d (%s, %d block(s)) ---"
                   % (p["page"], p.get("layout", "?"), len(p["lines"])))
        for line in p["lines"]:
            out.append(line["text"])
        if p.get("text_layer_absent"):
            out.append("[no text layer on this page: %s]" % (p.get("ocr_hint") or "unreadable"))
    if result["continuations"]:
        out += ["", "# continuation candidates"]
        for c in result["continuations"]:
            out.append("# p%d %s: %s" % (c["page"], c["kind"], c["reason"]))
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ self-test

def _pdf(objects):
    out, offs = [b"%PDF-1.4\n"], []
    for i, body in enumerate(objects, 1):
        offs.append(sum(len(x) for x in out))
        out.append(b"%d 0 obj\n" % i + body + b"\nendobj\n")
    xref = sum(len(x) for x in out)
    out.append(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    out += [b"%010d 00000 n \n" % o for o in offs]
    out.append(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
               % (len(objects) + 1, xref))
    return b"".join(out)


def _stream_pdf(pages, compress=False, media=b"[0 0 612 792]"):
    kids = b" ".join(b"%d 0 R" % (4 + 2 * i) for i in range(len(pages)))
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Count %d /Kids [%s] /MediaBox %s "
            b"/Resources << /Font << /F1 3 0 R >> >> >>" % (len(pages), kids, media),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
            b"/Encoding /WinAnsiEncoding >>"]
    for i, content in enumerate(pages):
        objs.append(b"<< /Type /Page /Parent 2 0 R /Contents %d 0 R >>" % (5 + 2 * i))
        if compress:
            blob = zlib.compress(content)
            objs.append(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(blob)
                        + blob + b"\nendstream")
        else:
            objs.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
    return _pdf(objs)


def _txt(x, y, s, text):
    raw = text.encode("utf-8") if isinstance(text, str) else text
    return b"BT /F1 %g Tf 1 0 0 1 %g %g Tm (%s) Tj ET\n" % (s, x, y, raw)


def _two_col_page(top=650, header=None):
    body = b""
    if header:
        body += _txt(72, 760, 9, header)
    body += b"".join(_txt(320, top - 14 * i, 10, "RIGHT %d alpha beta" % i) for i in range(4))
    body += b"".join(_txt(72, top - 14 * i, 10, "LEFT %d gamma delta" % i) for i in range(4))
    return body


def _self_test():
    checks = []

    def check(name, ok, detail=""):
        checks.append((name, bool(ok), detail))

    with tempfile.TemporaryDirectory() as tmp:
        two = _two_col_page()
        p1 = os.path.join(tmp, "two.pdf")
        with open(p1, "wb") as fh:
            fh.write(_stream_pdf([two]))
        r = process(p1, use_accel=False)
        texts = [l["text"] for p in r["pages"] for l in p["lines"]]
        left = [i for i, t in enumerate(texts) if t.startswith("LEFT")]
        right = [i for i, t in enumerate(texts) if t.startswith("RIGHT")]
        check("two-column order", r["pages"][0]["layout"] == "two-column" and left and right
              and max(left) < min(right), "layout=%s texts=%r"
              % (r["pages"][0].get("layout"), texts[:3]))
        check("order differs from stream order", texts and texts[0].startswith("LEFT"),
              "first=%r" % (texts[0] if texts else None))
        check("line anchors", all(l.get("page") == 1 and l.get("block_index")
                                  and isinstance(l.get("bbox"), list) and len(l["bbox"]) == 4
                                  and l.get("source") for l in r["pages"][0]["lines"]),
              "fields=%r" % sorted(r["pages"][0]["lines"][0]) if r["pages"][0]["lines"] else "no lines")

        pages = [_two_col_page(header="JOURNAL OF TESTING VOL 1") for _ in range(3)]
        pages = [p + _txt(72, 30, 9, "%d" % (11 + i)) for i, p in enumerate(pages)]
        pages[1] += _txt(72, 60, 8, "a Supported by grant 12; not a running footer.")
        p2 = os.path.join(tmp, "running.pdf")
        with open(p2, "wb") as fh:
            fh.write(_stream_pdf(pages))
        r2 = process(p2, use_accel=False)
        all_text = [l["text"] for p in r2["pages"] for l in p["lines"]]
        check("running header dropped", not any("JOURNAL OF TESTING" in t for t in all_text),
              "kept=%r" % [t for t in all_text if "JOURNAL" in t][:2])
        check("page numbers dropped", not any(_PAGE_NO.match(t) for t in all_text),
              "kept=%r" % [t for t in all_text if _PAGE_NO.match(t)][:3])
        check("single-page footnote kept", any("Supported by grant" in t for t in all_text),
              "count=%d" % len(all_text))
        check("dropped list is populated", sum(len(p["dropped"]) for p in r2["pages"]) >= 6,
              "dropped=%d" % sum(len(p["dropped"]) for p in r2["pages"]))

        flat = b"".join(_txt(72, 700 - 16 * i, 10, "SINGLE COLUMN LINE %d with several words" % i)
                        for i in range(8))
        flat += b"".join(_txt(90, 560 - 16 * i, 10, "indented continuation line %d text" % i)
                         for i in range(3))
        p3 = os.path.join(tmp, "single.pdf")
        with open(p3, "wb") as fh:
            fh.write(_stream_pdf([flat]))
        r3 = process(p3, use_accel=False)
        check("single-column not misread as two", r3["pages"][0]["layout"] == "single-column",
              "layout=%s" % r3["pages"][0].get("layout"))
        check("no lines lost in single-column", len(r3["pages"][0]["lines"]) == 11,
              "lines=%d" % len(r3["pages"][0]["lines"]))

        rows = b""
        for i, (a, b_, c) in enumerate([("0.12", "34", "alpha"), ("0.38", "56", "beta"),
                                        ("0.90", "78", "gamma")]):
            rows += (_txt(72, 700 - 20 * i, 10, a) + _txt(200, 700 - 20 * i, 10, b_)
                     + _txt(330, 700 - 20 * i, 10, c))
        p4 = os.path.join(tmp, "table.pdf")
        with open(p4, "wb") as fh:
            fh.write(_stream_pdf([rows]))
        r4 = process(p4, use_accel=False)
        t0 = r4["tables"][0] if r4["tables"] else {}
        check("table rows detected", t0.get("row_count") == 3 and t0.get("col_count") == 3
              and t0.get("page") == 1, "table=%r" % t0)

        p5 = os.path.join(tmp, "flate.pdf")
        with open(p5, "wb") as fh:
            fh.write(_stream_pdf([two], compress=True))
        r5 = process(p5, use_accel=False)
        check("FlateDecode stream decoded",
              [l["text"] for p in r5["pages"] for l in p["lines"]]
              == [l["text"] for p in r["pages"] for l in p["lines"]],
              "chars=%d" % r5["summary"]["chars"])

        p6 = os.path.join(tmp, "scan.pdf")
        with open(p6, "wb") as fh:
            fh.write(_stream_pdf([b"q 100 0 0 100 50 50 cm /Im1 Do Q\n"]))
        r6 = process(p6, use_accel=False)
        pg = r6["pages"][0] if r6["pages"] else {}
        check("scanned page flagged", pg.get("text_layer_absent") is True and not pg.get("lines"),
              "page=%r" % {k: pg.get(k) for k in ("text_layer_absent", "likely_scanned")})
        check("scanned page not reported as success", r6["status"] in ("unable", "partial"),
              "status=%s" % r6["status"])

        cmap = (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n"
                b"1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
                b"2 beginbfchar <0001> <4E2D> <0002> <6587> endbfchar\n"
                b"endcmap end end\n")
        cjk_content = (b"BT /F1 12 Tf 1 0 0 1 72 700 Tm <0001> Tj <0002> Tj ET\n"
                       b"BT /F1 12 Tf 1 0 0 1 72 686 Tm <00020001> Tj ET\n")
        objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
                b"<< /Type /Pages /Count 1 /Kids [4 0 R] /MediaBox [0 0 612 792] "
                b"/Resources << /Font << /F1 3 0 R >> >> >>",
                b"<< /Type /Font /Subtype /Type0 /BaseFont /Fake /Encoding /Identity-H "
                b"/ToUnicode 6 0 R >>",
                b"<< /Type /Page /Parent 2 0 R /Contents 5 0 R >>",
                b"<< /Length %d >>\nstream\n" % len(cjk_content) + cjk_content + b"\nendstream",
                b"<< /Length %d >>\nstream\n" % len(cmap) + cmap + b"\nendstream"]
        p7 = os.path.join(tmp, "cmap.pdf")
        with open(p7, "wb") as fh:
            fh.write(_pdf(objs))
        r7 = process(p7, use_accel=False)
        got = [l["text"] for p in r7["pages"] for l in p["lines"]]
        check("ToUnicode CMap maps 2-byte codes", got[:1] == ["\u4e2d\u6587"] and
              got[:2] == ["\u4e2d\u6587", "\u6587\u4e2d"], "got=%r" % got)

        p8 = os.path.join(tmp, "junk.pdf")
        with open(p8, "wb") as fh:
            fh.write(b"this is not a pdf\n")
        r8 = process(p8, use_accel=False)
        check("non-PDF handled without traceback", r8["status"] == "unable" and r8.get("error"),
              "status=%s error=%r" % (r8["status"], r8.get("error")))

        p9 = os.path.join(tmp, "noheader.pdf")
        with open(p9, "wb") as fh:
            fh.write(_stream_pdf([_two_col_page() + _txt(72, 760, 9, "ONE PAGE ONLY HEADER")]))
        r9 = process(p9, use_accel=False)
        check("one-off top line kept (anti-false-positive)",
              any("ONE PAGE ONLY HEADER" in l["text"] for p in r9["pages"] for l in p["lines"]),
              "kept=%d" % len(r9["pages"][0]["lines"]))

        # broken xref must not defeat the scan-based object reader
        broken = _stream_pdf([two]).replace(b"xref\n0 6", b"xrfe\n0 6")
        p10 = os.path.join(tmp, "brokexref.pdf")
        with open(p10, "wb") as fh:
            fh.write(broken)
        r10 = process(p10, use_accel=False)
        check("damaged xref still parsed",
              [l["text"] for p in r10["pages"] for l in p["lines"]]
              == [l["text"] for p in r["pages"] for l in p["lines"]],
              "lines=%d" % r10["summary"]["lines"])

        three = b"".join(_txt(x, 700 - 14 * i, 9, "COL%d body sentence %d with words" % (col, i))
                         for col, x in enumerate((60, 240, 420), 1) for i in range(5))
        p11 = os.path.join(tmp, "three.pdf")
        with open(p11, "wb") as fh:
            fh.write(_stream_pdf([three]))
        r11 = process(p11, use_accel=False)
        cols = [l["column"] for l in r11["pages"][0]["lines"]]
        check("three columns ordered, not read as a table",
              r11["pages"][0]["layout"] == "multi-column"
              and cols == sorted(cols) and not r11["tables"],
              "layout=%s cols=%r" % (r11["pages"][0]["layout"], cols[:4]))

        p12 = os.path.join(tmp, "continuation.pdf")
        with open(p12, "wb") as fh:
            fh.write(_stream_pdf([
                _txt(72, 700, 10, "This paragraph continues across the page break and does not"),
                _txt(72, 700, 10, "end until the next page where the sentence finally stops.")]))
        r12 = process(p12, use_accel=False)
        check("cross-page continuation flagged",
              [(c["kind"], c["page"], c["to_page"]) for c in r12["continuations"]]
              == [("cross_page", 1, 2)], "cont=%r" % r12["continuations"])

        prose = b"".join(_txt(72, 700 - 16 * i, 10, s) for i, s in enumerate([
            "1 Introduction", "12 subjects were enrolled in the trial and followed for six months.",
            "2.1 Sample preparation", "2020 was the first year of the extended measurement campaign."]))
        p13 = os.path.join(tmp, "roles.pdf")
        with open(p13, "wb") as fh:
            fh.write(_stream_pdf([prose]))
        r13 = process(p13, use_accel=False)
        heads = [(l["text"], l.get("heading_level")) for l in r13["pages"][0]["lines"]
                 if l.get("role") == "heading_candidate"]
        check("numbered prose is not a heading (anti-false-positive)",
              heads == [("1 Introduction", 1), ("2.1 Sample preparation", 2)],
              "heads=%r" % heads)

        same = b"".join(_txt(72, 700 - 14 * i, 9,
                             "Common sentence repeated in the body of the paper.")
                        for i in range(6))
        p15 = os.path.join(tmp, "repeated_body.pdf")
        with open(p15, "wb") as fh:
            fh.write(_stream_pdf([same, same]))
        r15 = process(p15, use_accel=False)
        check("repeated body sentence kept on a 2-page excerpt",
              sum(len(p["lines"]) for p in r15["pages"]) == 12,
              "lines=%d" % sum(len(p["lines"]) for p in r15["pages"]))

        r14 = process(p1, use_accel=False)
        good = {"case_id": "x", "evidence": [
            {"page": 1, "block": 1, "quote": "LEFT 0 gamma delta"},
            {"page": "1", "quote": r14["pages"][0]["lines"][0]["text"]}]}
        total, fails, _ = check_evidence(good, r14)
        check("evidence gate accepts real quotes", total == 2 and not fails,
              "total=%r fails=%r" % (total, fails))
        bad = {"case_id": "x", "evidence": [
            {"page": 1, "quote": "LEFT 0 gamma delta"},
            {"page": 1, "block": 2, "quote": "a sentence that is nowhere in the PDF"},
            {"page": 99, "quote": "LEFT 1 gamma delta"}]}
        total2, fails2, _ = check_evidence(bad, r14)
        check("evidence gate rejects fabricated quotes",
              total2 == 1 and len(fails2) == 2, "total=%r fails=%r" % (total2, fails2))

    failed = [c for c in checks if not c[1]]
    for name, ok, detail in checks:
        sys.stdout.write("%s %-42s %s\n" % ("ok  " if ok else "FAIL", name, detail[:90]))
    if failed:
        sys.stderr.write("SELF-TEST FAIL: %d of %d fixtures\n" % (len(failed), len(checks)))
        return 1
    sys.stdout.write("SELF-TEST PASS: %d fixtures (2-column order, running header/footer, "
                     "single-column anti-false-positive, table rows, FlateDecode, scanned page, "
                     "ToUnicode CMap, CJK spacing, 3-column, continuation, non-PDF input, "
                     "damaged xref, heading false-positive, evidence gate)\n" % len(checks))
    return 0


# ------------------------------------------------------------------ CLI

def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="pdf_layout.py",
        description="Layout-aware PDF text extraction with page/block anchors, column reading "
                    "order, running header removal, table candidates and honest no-text-layer "
                    "reporting. Standard library only.")
    parser.add_argument("--pdf", help="path to a PDF (file, directory, or glob); if it does not "
                                      "resolve, the nearest */**.pdf is globbed")
    parser.add_argument("--input-dir", help="directory to auto-glob for *.pdf (largest first)")
    parser.add_argument("--case", help="optional /input/case.json, used only to locate the PDF "
                                       "and to echo case_id")
    parser.add_argument("--pages", default="", help="page selection, e.g. 1-5 or 1,3,7-9")
    parser.add_argument("--reading-order", default="auto",
                        choices=("auto", "single", "two-column"),
                        help="column order mode (default: auto-detect per page)")
    parser.add_argument("--engine", default="auto", choices=("auto", "builtin", "accelerator"),
                        help="auto probes accelerators for cross-check/gap-fill; builtin never "
                             "shells out")
    parser.add_argument("--json-out", help="write the JSON report here (stdout then carries a "
                                          "one-line summary instead of the full JSON)")
    parser.add_argument("--text-out", help="write reading-order plain text here")
    parser.add_argument("--layout", help="a layout JSON previously written by --json-out, used as "
                                        "the reference for --check-evidence")
    parser.add_argument("--check-evidence", metavar="RESULT_JSON",
                        help="audit a result.json: every evidence[].quote must exist verbatim in "
                             "the layout (exits 1 on a fabricated quote)")
    parser.add_argument("--fail-on-unreadable", action="store_true",
                        help="exit 1 if any selected page has no text layer")
    parser.add_argument("--self-test", action="store_true", help="run built-in fixtures")
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()

    if args.check_evidence:
        if not os.path.isfile(args.check_evidence):
            sys.stderr.write("pdf_layout: result not found: %s\n" % args.check_evidence)
            return 2
        try:
            with open(args.check_evidence, "r", encoding="utf-8-sig") as fh:
                result_obj = json.load(fh)
        except (OSError, ValueError, UnicodeDecodeError):
            sys.stderr.write("pdf_layout: %s is not valid UTF-8 JSON\n" % args.check_evidence)
            return 2
        layout = None
        if args.layout and os.path.isfile(args.layout):
            try:
                with open(args.layout, "r", encoding="utf-8-sig") as fh:
                    layout = json.load(fh)
            except (OSError, ValueError, UnicodeDecodeError):
                sys.stderr.write("pdf_layout: %s is not a layout JSON\n" % args.layout)
                return 2
        if layout is None:
            path = args.pdf or args.input_dir
            if not path:
                sys.stderr.write("pdf_layout: --check-evidence needs --layout or --pdf\n")
                return 2
            resolved, _ = resolve_input(args.pdf, args.input_dir, None)
            if not resolved:
                sys.stderr.write("pdf_layout: no PDF resolved for the evidence check\n")
                return 2
            layout = process(resolved, args.pages, args.reading_order, args.engine)
        total, fails, key = check_evidence(result_obj, layout)
        if total is None:
            for item in fails:
                sys.stderr.write("  - %s\n" % item)
            sys.stderr.write("EVIDENCE FAILED: no evidence list to check\n")
            return 1
        if fails:
            for item in fails:
                sys.stderr.write("  - %s\n" % item)
            sys.stderr.write("EVIDENCE FAILED: %d of %d quote(s) could not be traced to the layout\n"
                             % (len(fails), len(fails) + total))
            return 1
        sys.stdout.write("EVIDENCE OK: %d quote(s) found verbatim in the layout (field %r)\n"
                         % (total, key))
        return 0

    path, notes = resolve_input(args.pdf, args.input_dir, args.case)
    if not path:
        sys.stderr.write("pdf_layout: no PDF resolved\n")
        for note in notes:
            sys.stderr.write("  %s\n" % note)
        return 2
    result = process(path, args.pages, args.reading_order, args.engine)
    if args.case:
        try:
            with open(args.case, "r", encoding="utf-8-sig") as fh:
                case = json.load(fh)
            if isinstance(case, dict):
                result["case_id"] = case.get("case_id") or case.get("caseId") or case.get("id")
        except (OSError, ValueError, UnicodeDecodeError):
            result.setdefault("warnings", []).append("--case could not be read as JSON")
    result["warnings"] = notes + result.get("warnings", [])
    result["warnings"] = list(dict.fromkeys(result["warnings"]))

    blob = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.json_out:
        parent = os.path.dirname(os.path.abspath(args.json_out))
        if parent and not os.path.isdir(parent):
            os.makedirs(parent)
        with open(args.json_out, "w", encoding="utf-8") as fh:
            fh.write(blob)
    if args.text_out:
        parent = os.path.dirname(os.path.abspath(args.text_out))
        if parent and not os.path.isdir(parent):
            os.makedirs(parent)
        with open(args.text_out, "w", encoding="utf-8") as fh:
            fh.write(as_text(result))
    if args.json_out:
        sys.stdout.write("pdf_layout: wrote %s (%d pages, %d lines)\n"
                         % (args.json_out, len(result.get("pages", [])),
                            result.get("summary", {}).get("lines", 0)))
    else:
        sys.stdout.write(blob)

    s = result.get("summary", {})
    sys.stderr.write("pdf_layout: %s | %d page(s), %d line(s), %d table(s), "
                     "no-text-layer pages: %s\n"
                     % (result["status"], s.get("pages_processed", 0), s.get("lines", 0),
                        s.get("tables", 0),
                        ", ".join(str(x) for x in s.get("pages_without_text_layer", [])) or "none"))
    if args.fail_on_unreadable and (s.get("pages_without_text_layer") or result["status"] == "unable"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
