#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify_contract.py -- deterministic output-contract gate for BUCT P1 skill runs.

Purpose
-------
Every case on this platform hands the agent `/input/case.json` (or a sibling path)
that carries a `case_id` plus an `output_contract`. The grader reads
`/app/output/result.json`; a run that misses one contract field, or echoes the
wrong `case_id`, loses points that have nothing to do with the science. This
script makes that failure mode impossible to reach silently.

It is standard-library only (Python 3.8+): no pip install, no network, no
container tool probing. It refuses to guess: anything it cannot decide is
reported as a `warning`, never silently passed or failed.

Commands
--------
  --case PATH          Path to case.json (required unless --self-test).
  --result PATH        Path to result.json (default: /app/output/result.json;
                       falls back to ./result.json when that is absent).
  --scaffold PATH      Write a skeleton result.json holding every contract field
                       with an explicit TODO marker, then exit 0. Use --force to
                       overwrite an existing scaffold.
  --strict             Treat warnings (unknown fields, unverifiable types) as errors.
  --json               Emit the machine-readable report on stdout.
  --quiet              Only exit code, no human report.
  --self-test          Run built-in positive/negative fixtures and exit 0 iff both
                       the accept case and every reject case behave as declared.

Exit codes
----------
  0  contract satisfied (or --self-test passed)
  1  contract violated (missing/empty/mistyped field, case_id mismatch, self-test failure)
  2  usage error or unreadable/invalid JSON input

Why it exists
-------------
The whiteboard agent writes prose; it does not re-read the contract after
writing. This gate is the mechanical step that keeps the deliverable shape
identical across all three hidden cases, whatever their field names are.
"""

import argparse
import json
import os
import re
import sys

DEFAULT_RESULT = "/app/output/result.json"
FALLBACK_RESULT = "result.json"

# Type names that may show up in an output_contract spec.
_TYPE_ALIASES = {
    "str": "string", "text": "string", "string": "string", "markdown": "string",
    "md": "string", "latex": "string", "json_string": "string",
    "int": "number", "integer": "number", "float": "number", "double": "number",
    "number": "number", "numeric": "number", "decimal": "number",
    "bool": "boolean", "boolean": "boolean",
    "list": "array", "array": "array", "tuple": "array", "sequence": "array",
    "dict": "object", "object": "object", "map": "object", "json": "object",
}

FIELD_NAME_KEYS = ("name", "field", "key", "id", "name_zh", "property")
REQUIRED_KEYS = ("required", "is_required", "must", "mandatory")
TYPE_KEYS = ("type", "value_type", "dtype", "format_type")
DESC_KEYS = ("description", "desc", "meaning", "说明", "要求", "title", "label")
ENUM_KEYS = ("enum", "allowed", "choices", "values", "options")
CONTRACT_KEYS = ("output_contract", "outputContract", "contract", "output_schema",
                 "outputs", "expected_output", "expected_outputs")
ID_KEYS = ("case_id", "caseId", "id", "case")

_MISSING = object()


# ---------------------------------------------------------------- utilities

def load_json(path):
    """Load JSON with a readable error. Raises SystemExit(2) on failure."""
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except FileNotFoundError:
        sys.stderr.write("verify_contract: input not found: %s\n" % path)
        raise SystemExit(2)
    except UnicodeDecodeError as exc:
        sys.stderr.write("verify_contract: %s is not UTF-8 (%s)\n" % (path, exc))
        raise SystemExit(2)
    except json.JSONDecodeError as exc:
        sys.stderr.write("verify_contract: %s is not valid JSON (%s)\n" % (path, exc))
        raise SystemExit(2)


def first_key(mapping, keys, default=_MISSING):
    for key in keys:
        if isinstance(mapping, dict) and key in mapping:
            return key, mapping[key]
    return None, default


def norm_type(value):
    """Map a loose type label onto one of string/number/boolean/array/object."""
    if isinstance(value, list):
        for item in value:
            got = norm_type(item)
            if got:
                return got
        return None
    if not isinstance(value, str):
        return None
    token = value.strip().lower().strip("<>")
    return _TYPE_ALIASES.get(token)


def is_empty(value):
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    if isinstance(value, (list, tuple, dict)):
        return len(value) == 0
    return False


def type_ok(value, wanted):
    if wanted == "string":
        return isinstance(value, str)
    if wanted == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if wanted == "boolean":
        return isinstance(value, bool)
    if wanted == "array":
        return isinstance(value, list)
    if wanted == "object":
        return isinstance(value, dict)
    return True


# ---------------------------------------------------------------- contract

def extract_contract(case):
    """Return (case_id, ordered list of field specs).

    The contract shape is not pinned by the platform, so accept the shapes seen
    in practice and degrade to a warning-only mode (no required fields) rather
    than inventing requirements.
    """
    case_id = None
    if isinstance(case, dict):
        _, case_id = first_key(case, ID_KEYS, None)
        if case_id is None:
            meta = case.get("metadata") or case.get("meta") or {}
            if isinstance(meta, dict):
                _, case_id = first_key(meta, ID_KEYS, None)

    _, contract = first_key(case, CONTRACT_KEYS, None)
    if contract is None and isinstance(case, dict):
        # Some cases nest the real payload one level down.
        for nested_key in ("case", "input", "task", "spec"):
            nested = case.get(nested_key)
            if isinstance(nested, dict):
                _, contract = first_key(nested, CONTRACT_KEYS, None)
                if contract is not None:
                    break

    return case_id, normalise_fields(contract)


def normalise_fields(contract):
    """Flatten any supported contract shape into [{name, required, type, ...}]."""
    fields = []

    def add(name, spec):
        if not isinstance(name, str) or not name.strip():
            return
        entry = {"name": name.strip(), "required": True, "type": None,
                 "description": "", "enum": None}
        if isinstance(spec, dict):
            _, req = first_key(spec, REQUIRED_KEYS, _MISSING)
            if req is not _MISSING:
                entry["required"] = bool(req if not isinstance(req, str)
                                         else req.strip().lower() in ("true", "yes", "1", "required"))
            _, tval = first_key(spec, TYPE_KEYS, _MISSING)
            if tval is not _MISSING:
                entry["type"] = norm_type(tval)
            _, desc = first_key(spec, DESC_KEYS, _MISSING)
            if isinstance(desc, str) and desc.strip():
                entry["description"] = desc.strip()
            _, enum = first_key(spec, ENUM_KEYS, _MISSING)
            if isinstance(enum, list) and enum:
                entry["enum"] = enum
        elif isinstance(spec, str):
            entry["type"] = norm_type(spec)
            if entry["type"] is None and spec.strip():
                entry["description"] = spec.strip()
        elif isinstance(spec, bool):
            entry["required"] = spec
        fields.append(entry)

    if isinstance(contract, list):
        for item in contract:
            if isinstance(item, dict):
                key, val = first_key(item, FIELD_NAME_KEYS, _MISSING)
                if key is not None and isinstance(val, str):
                    add(val, item)
            elif isinstance(item, str):
                add(item, {})
    elif isinstance(contract, dict):
        for wrap_key in ("fields", "required_fields", "properties", "schema", "items"):
            inner = contract.get(wrap_key)
            if isinstance(inner, (dict, list)):
                return normalise_fields(inner)
        for key, val in contract.items():
            add(key, val)

    # De-duplicate by name, keeping the first (strictest) declaration.
    seen = {}
    for entry in fields:
        seen.setdefault(entry["name"], entry)
    return list(seen.values())


# ---------------------------------------------------------------- check

def verify(case_path, result_path, strict=False):
    report = {"case_path": case_path, "result_path": result_path,
              "case_id_case_file": None, "case_id_result": None,
              "fields_required": [], "fields_present": [],
              "errors": [], "warnings": [], "ok": True}

    case = load_json(case_path)
    case_id, fields = extract_contract(case)
    report["case_id_case_file"] = case_id
    report["fields_required"] = [f["name"] for f in fields if f["required"]]

    if not os.path.exists(result_path):
        report["errors"].append("result file missing: %s" % result_path)
        report["ok"] = False
        return report

    result = load_json(result_path)
    if not isinstance(result, dict):
        report["errors"].append("result.json must be a JSON object, got %s" % type(result).__name__)
        report["ok"] = False
        return report

    result_id = None
    _, result_id = first_key(result, ID_KEYS, None)
    report["case_id_result"] = result_id

    if case_id is None:
        report["warnings"].append("case.json carries no case_id; identity not cross-checked")
    elif result_id is None:
        report["errors"].append("result.json has no case_id (expected %r)" % case_id)
    elif str(result_id).strip() != str(case_id).strip():
        report["errors"].append("case_id mismatch: case.json=%r result.json=%r"
                                % (case_id, result_id))
    else:
        report["warnings"].append("")  # placeholder removed below
        report["warnings"].pop()

    if not fields:
        report["warnings"].append(
            "no parseable output_contract in case.json; only identity was checked")

    for entry in fields:
        name = entry["name"]
        value = result.get(name, _MISSING)
        if value is _MISSING:
            if entry["required"]:
                report["errors"].append("missing required field: %s" % name)
            else:
                report["warnings"].append("optional field absent: %s" % name)
            continue
        report["fields_present"].append(name)
        if entry["required"] and is_empty(value):
            report["errors"].append("required field is empty: %s" % name)
            continue
        if entry["enum"] is not None and not is_empty(value) and value not in entry["enum"]:
            report["errors"].append("field %s=%r not in allowed values %r"
                                    % (name, value, entry["enum"]))
        if entry["type"] and not is_empty(value) and not type_ok(value, entry["type"]):
            report["errors"].append("field %s expected %s, got %s"
                                    % (name, entry["type"], type(value).__name__))

    contract_names = {f["name"] for f in fields}
    for key in result:
        if key in contract_names or key in ID_KEYS or key.startswith("_"):
            continue
        report["warnings"].append("extra field not named by the contract: %s" % key)

    if strict:
        report["errors"].extend("strict: " + w for w in report["warnings"])
        report["warnings"] = []

    report["ok"] = not report["errors"]
    return report


def scaffold(case_path, out_path, force=False):
    case = load_json(case_path)
    case_id, fields = extract_contract(case)
    if os.path.exists(out_path) and not force:
        sys.stderr.write("verify_contract: %s exists; pass --force to overwrite\n" % out_path)
        return 2
    skeleton = {"case_id": case_id if case_id is not None else "TODO_CASE_ID"}
    for entry in fields:
        label = entry["description"] or entry["type"] or "value"
        skeleton[entry["name"]] = ("TODO: fill %s (%s)" % (entry["name"], label[:80])
                                   if entry["required"] else None)
    skeleton["_scaffold_note"] = (
        "Placeholders must be replaced with real, evidence-backed content before "
        "final check. Fields declared optional may stay null.")
    parent = os.path.dirname(os.path.abspath(out_path))
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(skeleton, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    sys.stderr.write("verify_contract: scaffold written to %s (%d contract fields)\n"
                     % (out_path, len(fields)))
    return 0


# ---------------------------------------------------------------- self-test

def self_test():
    import tempfile
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        case_path = os.path.join(tmp, "case.json")
        case_obj = {
            "case_id": "demo-001",
            "output_contract": {
                "polished_text": {"type": "string", "required": True,
                                  "description": "全稿润色结果"},
                "edit_log": {"type": "array", "required": True},
                "uncertainty": {"type": "string", "required": False},
            },
        }
        with open(case_path, "w", encoding="utf-8") as fh:
            json.dump(case_obj, fh, ensure_ascii=False)

        cases = [
            ("good", {"case_id": "demo-001", "polished_text": "text",
                      "edit_log": [{"orig": "a", "new": "b"}]}, True),
            ("wrong-id", {"case_id": "demo-999", "polished_text": "text",
                          "edit_log": [1]}, False),
            ("missing-field", {"case_id": "demo-001", "polished_text": "text"}, False),
            ("empty-field", {"case_id": "demo-001", "polished_text": "   ",
                             "edit_log": [1]}, False),
            ("bad-type", {"case_id": "demo-001", "polished_text": "t",
                          "edit_log": "not-a-list"}, False),
        ]
        for name, payload, want_ok in cases:
            path = os.path.join(tmp, "result_%s.json" % name)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False)
            rep = verify(case_path, path)
            if rep["ok"] != want_ok:
                failures.append("%s: expected ok=%s got ok=%s errors=%s"
                                % (name, want_ok, rep["ok"], rep["errors"]))

        # scaffold must produce a file the verifier then rejects only for placeholders
        scaf = os.path.join(tmp, "scaffold.json")
        if scaffold(case_path, scaf) != 0:
            failures.append("scaffold did not write a file")
        else:
            with open(scaf, "r", encoding="utf-8") as fh:
                got = json.load(fh)
            if got.get("case_id") != "demo-001" or set(got) < {"polished_text", "edit_log"}:
                failures.append("scaffold missing contract fields: %r" % sorted(got))
        # unknown contract shape must degrade to warnings, not crash
        odd_case = os.path.join(tmp, "odd.json")
        with open(odd_case, "w", encoding="utf-8") as fh:
            json.dump({"id": "x", "output_contract": ["answer", "notes"]}, fh)
        odd_res = os.path.join(tmp, "odd_result.json")
        with open(odd_res, "w", encoding="utf-8") as fh:
            json.dump({"id": "x", "answer": "a", "notes": "n"}, fh)
        if not verify(odd_case, odd_res)["ok"]:
            failures.append("list-shaped contract rejected a valid result")

    if failures:
        for item in failures:
            sys.stderr.write("SELF-TEST FAIL: %s\n" % item)
        return 1
    sys.stdout.write("SELF-TEST PASS: 5 fixture results + 2 shape probes behaved as declared\n")
    return 0


# ---------------------------------------------------------------- CLI

def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="verify_contract.py",
        description="Check result.json against the case's output_contract and case_id.")
    parser.add_argument("--case", help="path to /input/case.json")
    parser.add_argument("--result", default=None,
                        help="path to result.json (default /app/output/result.json)")
    parser.add_argument("--scaffold", default=None,
                        help="write a skeleton result.json here and exit")
    parser.add_argument("--force", action="store_true", help="overwrite an existing scaffold")
    parser.add_argument("--strict", action="store_true", help="treat warnings as errors")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--quiet", action="store_true", help="no human-readable report")
    parser.add_argument("--self-test", action="store_true", help="run built-in fixtures")
    args = parser.parse_args(argv)

    if args.self_test:
        return self_test()
    if not args.case:
        parser.error("--case is required (or pass --self-test)")

    if args.scaffold:
        return scaffold(args.case, args.scaffold, force=args.force)

    result_path = args.result
    if result_path is None:
        result_path = DEFAULT_RESULT if os.path.exists(DEFAULT_RESULT) else FALLBACK_RESULT

    report = verify(args.case, result_path, strict=args.strict)
    if args.json:
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    elif not args.quiet:
        if report["ok"]:
            sys.stdout.write(
                "CONTRACT OK: case_id=%s | %d/%d required fields present%s\n" % (
                    report["case_id_result"],
                    len(set(report["fields_required"]) & set(report["fields_present"])),
                    len(report["fields_required"]),
                    "" if not report["warnings"] else " | warnings=%d" % len(report["warnings"])))
            for warn in report["warnings"][:8]:
                sys.stdout.write("  note: %s\n" % warn)
        else:
            sys.stderr.write("CONTRACT FAILED (%d error(s)):\n" % len(report["errors"]))
            for err in report["errors"][:20]:
                sys.stderr.write("  - %s\n" % err)
            if report["fields_present"]:
                sys.stderr.write("  fields seen: %s\n" % ", ".join(sorted(set(report["fields_present"]))))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
