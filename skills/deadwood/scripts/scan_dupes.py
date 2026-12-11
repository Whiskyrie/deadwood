#!/usr/bin/env python3
"""Read-only clustered duplication and Rust<->TypeScript contract overlap scanner."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional, Set

from _common import (
    IGNORED_DIRS,
    emit_json,
    find_local_bin,
    git_changed_files,
    read_text_safe,
    resolve_root,
    run_cmd,
    to_rel_posix,
    walk_files,
)

SOURCE_EXTS = (".rs", ".ts", ".tsx", ".mts", ".cts")
KEYWORDS: Set[str] = {
    "fn", "pub", "struct", "enum", "impl", "trait", "match", "if", "else",
    "for", "while", "loop", "return", "async", "await", "let", "mut", "const",
    "static", "type", "where", "ref", "move", "break", "continue", "in", "as",
    "function", "class", "interface", "export", "import", "from", "try",
    "catch", "finally", "throw", "switch", "case", "default", "new", "var",
    "typeof", "keyof", "readonly", "extends", "implements", "yield", "void",
    "true", "false", "null", "undefined", "None", "Some", "Ok", "Err",
}

TOKEN_RE = re.compile(
    r"""
    (?P<str>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)
    |(?P<num>\b\d+(?:_\d+)*(?:\.\d+)?\b)
    |(?P<id>\b[A-Za-z_][A-Za-z0-9_]*\b)
    |(?P<op>===|!==|==|!=|<=|>=|=>|->|::|\|\||&&|\.\.=|\.\.|[+\-*/%&|^!~<>?:=.,;()\[\]{}])
    """,
    re.VERBOSE,
)

GENERIC_TYPE_NAMES: Set[str] = {
    "Config", "Options", "Error", "Errors", "State", "Result", "Props",
    "Params", "Context", "Item", "Node", "Event", "Response", "Request",
    "Data", "Meta", "Metadata", "Record", "Entry", "Summary", "Status",
}

RUST_STRUCT_RE = re.compile(
    r"(?m)^\s*(?:pub(?:\([^)]*\))?\s+)?struct\s+([A-Z][A-Za-z0-9_]*)\s*(?:<[^>]*>)?\s*\{"
)
TS_INTERFACE_RE = re.compile(
    r"(?m)^\s*(?:export\s+)?(?:interface\s+([A-Z][A-Za-z0-9_]*)\s*(?:<[^>]*>)?\s*(?:extends[^{]*)?\{|"
    r"type\s+([A-Z][A-Za-z0-9_]*)\s*(?:<[^>]*>)?\s*=\s*\{)"
)
CFG_TEST_RE = re.compile(r"^\s*#\[\s*cfg\s*\(\s*test\s*\)\s*\]")


def strip_comments_preserve_lines(text: str) -> list[str]:
    """Strip /* ... */ and // comments while keeping exact 1-based line alignment."""
    out: list[str] = []
    in_block = False
    for line in text.splitlines():
        i = 0
        n = len(line)
        buf: list[str] = []
        in_str: Optional[str] = None
        while i < n:
            ch = line[i]
            nxt = line[i + 1] if i + 1 < n else ""
            if in_block:
                if ch == "*" and nxt == "/":
                    in_block = False
                    i += 2
                else:
                    i += 1
                continue
            if in_str:
                buf.append(ch)
                if ch == "\\" and i + 1 < n:
                    buf.append(nxt)
                    i += 2
                    continue
                if ch == in_str:
                    in_str = None
                i += 1
                continue
            if ch in ('"', "'", "`"):
                in_str = ch
                buf.append(ch)
                i += 1
            elif ch == "/" and nxt == "/":
                break
            elif ch == "/" and nxt == "*":
                in_block = True
                i += 2
            else:
                buf.append(ch)
                i += 1
        out.append("".join(buf))
    return out


def is_test_file_path(rel_posix: str) -> bool:
    p = Path(rel_posix)
    name = p.name.lower()
    if any(tag in name for tag in (".test.", ".spec.", "_test.rs", ".stories.")):
        return True
    return any(part in {"tests", "__tests__", "e2e", "benches", "examples", "fixtures"} for part in p.parts)


def rust_cfg_test_ranges(cleaned_lines: list[str]) -> list[tuple[int, int]]:
    """Return 1-based (start_line, end_line) spans covered by #[cfg(test)] items."""
    ranges: list[tuple[int, int]] = []
    n = len(cleaned_lines)
    i = 0
    while i < n:
        if CFG_TEST_RE.match(cleaned_lines[i]):
            start = i + 1
            depth = 0
            saw_brace = False
            j = i
            while j < n:
                ln = cleaned_lines[j]
                for ch in ln:
                    if ch == "{":
                        depth += 1
                        saw_brace = True
                    elif ch == "}":
                        depth -= 1
                if saw_brace and depth <= 0:
                    ranges.append((start, j + 1))
                    i = j
                    break
                if not saw_brace and j > i and ";" in ln:
                    ranges.append((start, j + 1))
                    i = j
                    break
                j += 1
            else:
                ranges.append((start, n))
                break
        i += 1
    return ranges


def span_is_in_test(
    rel_posix: str,
    start_line: int,
    end_line: int,
    test_ranges_by_file: dict[str, list[tuple[int, int]]],
) -> bool:
    if is_test_file_path(rel_posix):
        return True
    for ts, te in test_ranges_by_file.get(rel_posix, []):
        if start_line >= ts and end_line <= te:
            return True
    return False


def tokenize_normalized(line: str) -> tuple[list[str], list[str]]:
    raw_toks: list[str] = []
    norm_toks: list[str] = []
    for m in TOKEN_RE.finditer(line):
        kind = m.lastgroup
        val = m.group()
        raw_toks.append(val)
        if kind == "str" or kind == "num":
            norm_toks.append("LIT")
        elif kind == "id":
            norm_toks.append(val if val in KEYWORDS else "ID")
        else:
            norm_toks.append(val)
    return raw_toks, norm_toks


def is_import_only_block(lines: list[str]) -> bool:
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        if not (s.startswith("import ") or s.startswith("use ") or (s.startswith("export ") and " from " in s)):
            return False
    return True


def _spans_overlap_strongly(a: tuple[str, int, int], b: tuple[str, int, int]) -> bool:
    if a[0] != b[0]:
        return False
    ov = min(a[2], b[2]) - max(a[1], b[1]) + 1
    if ov <= 0:
        return False
    union = max(a[2], b[2]) - min(a[1], b[1]) + 1
    return (ov / union) >= 0.75


def cluster_clone_pairs(
    pairs: list[dict[str, Any]],
    *,
    exclude_tests: bool,
    max_findings: int,
) -> list[dict[str, Any]]:
    """Group transitive clone pairs (A-B, B-C, A-C) into multi-location clusters."""
    if not pairs:
        return []

    # Build canonical span nodes by merging strongly overlapping spans on the same file
    nodes: list[tuple[str, int, int, bool]] = []

    def get_node(file: str, start: int, end: int, in_test: bool) -> int:
        cand = (file, start, end)
        for idx, (nf, ns, ne, nt) in enumerate(nodes):
            if _spans_overlap_strongly(cand, (nf, ns, ne)):
                # Expand representative lightly only if same length band; keep wider span
                if (end - start) > (ne - ns):
                    nodes[idx] = (nf, start, end, nt and in_test)
                return idx
        nodes.append((file, start, end, in_test))
        return len(nodes) - 1

    parent: list[int] = []

    def ensure_uf(idx: int) -> None:
        while len(parent) <= idx:
            parent.append(len(parent))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    edges: list[tuple[int, int, dict[str, Any]]] = []
    for p in pairs:
        u = get_node(p["file"], p["line"], p["end_line"], p["in_test_a"])
        v = get_node(p["duplicate_file"], p["duplicate_line"], p["duplicate_end_line"], p["in_test_b"])
        ensure_uf(max(u, v))
        if u != v:
            union(u, v)
            edges.append((u, v, p))

    groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    group_nodes: dict[int, Set[int]] = defaultdict(set)
    for u, v, p in edges:
        root_id = find(u)
        groups[root_id].append(p)
        group_nodes[root_id].add(u)
        group_nodes[root_id].add(v)

    clustered: list[dict[str, Any]] = []
    for root_id, members in groups.items():
        locs = sorted(
            (nodes[idx] for idx in group_nodes[root_id]),
            key=lambda x: (x[3], x[0], x[1], x[2]),  # production locations first
        )
        if len(locs) < 2:
            continue
        all_in_test = all(loc[3] for loc in locs)
        if exclude_tests and all_in_test:
            continue

        max_logical = max(int(m["logical_lines"]) for m in members)
        sources = sorted({m["source"] for m in members})
        all_exact = all(m["clone_type"] == "type-1-exact" for m in members)
        if any(m["clone_type"] == "jscpd" for m in members):
            clone_type = "jscpd"
            confidence = "high"
        elif all_exact:
            clone_type = "type-1-exact"
            confidence = "high"
        else:
            clone_type = "type-2-renamed"
            confidence = "medium"

        loc_dicts = [
            {"file": f, "line": s, "end_line": e, "in_test": t}
            for f, s, e, t in locs
        ]
        loc_labels = [f"{f}:{s}-{e}" for f, s, e, _ in locs]
        if len(locs) == 2:
            msg = f"{max_logical}-line {clone_type} clone between {loc_labels[0]} and {loc_labels[1]}"
        else:
            msg = f"{max_logical}-line {clone_type} clone across {len(locs)} locations: {', '.join(loc_labels)}"
        if all_in_test:
            msg += " (test code)"

        first, second = loc_dicts[0], loc_dicts[1]
        clustered.append(
            {
                "category": "duplication",
                "tier": 3,
                "confidence": confidence,
                "file": first["file"],
                "line": first["line"],
                "end_line": first["end_line"],
                "duplicate_file": second["file"],
                "duplicate_line": second["line"],
                "duplicate_end_line": second["end_line"],
                "occurrences": len(loc_dicts),
                "locations": loc_dicts,
                "all_in_test": all_in_test,
                "logical_lines": max_logical,
                "clone_type": clone_type,
                "source": sources[0],
                "message": msg,
            }
        )

    # Sort production clones ahead of test-only clones, then by total duplicated lines
    clustered.sort(
        key=lambda f: (
            f["all_in_test"],
            -(int(f["logical_lines"]) * int(f["occurrences"])),
            -int(f["logical_lines"]),
            f["file"],
            f["line"],
        )
    )
    return clustered[:max_findings]


def scan_stdlib_clones(
    root: Path,
    files: list[str],
    *,
    scope_files: Optional[Set[str]],
    min_lines: int,
    min_tokens: int,
    max_findings: int,
    exclude_tests: bool,
) -> list[dict[str, Any]]:
    per_file: dict[str, list[tuple[int, str, list[str], list[str]]]] = {}
    test_ranges: dict[str, list[tuple[int, int]]] = {}
    buckets: dict[str, list[tuple[str, int]]] = defaultdict(list)

    for rel in files:
        text = read_text_safe(root / rel)
        cleaned = strip_comments_preserve_lines(text)
        if rel.endswith(".rs"):
            test_ranges[rel] = rust_cfg_test_ranges(cleaned)
        records: list[tuple[int, str, list[str], list[str]]] = []
        for lineno, line in enumerate(cleaned, start=1):
            raw_toks, norm_toks = tokenize_normalized(line)
            if not norm_toks:
                continue
            records.append((lineno, line, raw_toks, norm_toks))
        per_file[rel] = records

        if len(records) < min_lines:
            continue

        for start in range(0, len(records) - min_lines + 1):
            window = records[start : start + min_lines]
            tok_count = sum(len(r[3]) for r in window)
            if tok_count < min_tokens:
                continue
            if is_import_only_block([r[1] for r in window]):
                continue
            sig = "\n".join(" ".join(r[3]) for r in window)
            digest = hashlib.sha1(sig.encode("utf-8")).hexdigest()
            buckets[digest].append((rel, start))

    pair_spans: dict[tuple[str, str], list[tuple[int, int, int, int, bool]]] = defaultdict(list)
    seen_seeds: Set[tuple[str, int, str, int]] = set()

    for occs in buckets.values():
        if len(occs) < 2 or len(occs) > 40:
            continue
        for i in range(len(occs)):
            f1, idx1 = occs[i]
            for j in range(i + 1, len(occs)):
                f2, idx2 = occs[j]
                if f1 == f2 and abs(idx1 - idx2) < min_lines:
                    continue
                if (f1, idx1) > (f2, idx2):
                    f1_, idx1_, f2_, idx2_ = f2, idx2, f1, idx1
                else:
                    f1_, idx1_, f2_, idx2_ = f1, idx1, f2, idx2
                if (f1_, idx1_, f2_, idx2_) in seen_seeds:
                    continue

                rec1 = per_file[f1_]
                rec2 = per_file[f2_]
                s1, s2 = idx1_, idx2_
                while s1 > 0 and s2 > 0 and rec1[s1 - 1][3] == rec2[s2 - 1][3]:
                    s1 -= 1
                    s2 -= 1
                e1, e2 = idx1_ + min_lines, idx2_ + min_lines
                while e1 < len(rec1) and e2 < len(rec2) and rec1[e1][3] == rec2[e2][3]:
                    e1 += 1
                    e2 += 1

                if f1_ == f2_ and e1 > s2:
                    allowed = s2 - s1
                    if allowed < min_lines:
                        continue
                    e1 = s1 + allowed
                    e2 = s2 + allowed

                if (e1 - s1) < min_lines:
                    continue

                for offset in range(0, (e1 - s1) - min_lines + 1):
                    seen_seeds.add((f1_, s1 + offset, f2_, s2 + offset))

                if scope_files is not None and f1_ not in scope_files and f2_ not in scope_files:
                    continue

                exact = all(rec1[s1 + k][2] == rec2[s2 + k][2] for k in range(e1 - s1))
                pair_spans[(f1_, f2_)].append((s1, e1 - 1, s2, e2 - 1, exact))

    raw_pairs: list[dict[str, Any]] = []
    for (f1, f2), spans in pair_spans.items():
        rec1 = per_file[f1]
        rec2 = per_file[f2]
        spans_sorted = sorted(spans, key=lambda s: (-(s[1] - s[0]), s[0], s[2]))
        kept: list[tuple[int, int, int, int, bool]] = []
        for cand in spans_sorted:
            cs1, ce1, cs2, ce2, _ = cand
            if any(
                ks1 <= cs1 and ce1 <= ke1 and ks2 <= cs2 and ce2 <= ke2
                for ks1, ke1, ks2, ke2, _ in kept
            ):
                continue
            kept.append(cand)

        for s1, e1, s2, e2, exact in kept:
            l1_start, l1_end = rec1[s1][0], rec1[e1][0]
            l2_start, l2_end = rec2[s2][0], rec2[e2][0]
            if f1 == f2 and l1_end >= l2_start:
                continue
            raw_pairs.append(
                {
                    "file": f1,
                    "line": l1_start,
                    "end_line": l1_end,
                    "duplicate_file": f2,
                    "duplicate_line": l2_start,
                    "duplicate_end_line": l2_end,
                    "in_test_a": span_is_in_test(f1, l1_start, l1_end, test_ranges),
                    "in_test_b": span_is_in_test(f2, l2_start, l2_end, test_ranges),
                    "logical_lines": e1 - s1 + 1,
                    "clone_type": "type-1-exact" if exact else "type-2-renamed",
                    "source": "deadwood-clone-scanner",
                }
            )

    return cluster_clone_pairs(raw_pairs, exclude_tests=exclude_tests, max_findings=max_findings)


def parse_jscpd_json(
    report_text: str,
    root: Path,
    *,
    scope_files: Optional[Set[str]] = None,
    exclude_tests: bool = False,
    max_findings: int = 30,
) -> tuple[list[dict[str, Any]], list[str], bool]:
    try:
        data = json.loads(report_text)
    except json.JSONDecodeError as exc:
        return [], [f"failed to parse jscpd JSON: {exc}"], False

    raw_pairs: list[dict[str, Any]] = []
    test_ranges: dict[str, list[tuple[int, int]]] = {}
    for dup in data.get("duplicates", []) or []:
        first = dup.get("firstFile") or {}
        second = dup.get("secondFile") or {}
        f1 = to_rel_posix(Path(first.get("name", "")), root)
        f2 = to_rel_posix(Path(second.get("name", "")), root)
        if not f1 or not f2:
            continue
        if scope_files is not None and f1 not in scope_files and f2 not in scope_files:
            continue
        l1s = int((first.get("startLoc") or {}).get("line") or first.get("start") or 1)
        l1e = int((first.get("endLoc") or {}).get("line") or first.get("end") or l1s)
        l2s = int((second.get("startLoc") or {}).get("line") or second.get("start") or 1)
        l2e = int((second.get("endLoc") or {}).get("line") or second.get("end") or l2s)
        lines_count = int(dup.get("lines") or max(1, l1e - l1s + 1))

        for rel in (f1, f2):
            if rel.endswith(".rs") and rel not in test_ranges:
                fpath = root / rel
                test_ranges[rel] = (
                    rust_cfg_test_ranges(strip_comments_preserve_lines(read_text_safe(fpath)))
                    if fpath.is_file()
                    else []
                )

        raw_pairs.append(
            {
                "file": f1,
                "line": l1s,
                "end_line": l1e,
                "duplicate_file": f2,
                "duplicate_line": l2s,
                "duplicate_end_line": l2e,
                "in_test_a": span_is_in_test(f1, l1s, l1e, test_ranges),
                "in_test_b": span_is_in_test(f2, l2s, l2e, test_ranges),
                "logical_lines": lines_count,
                "clone_type": "jscpd",
                "source": "jscpd",
            }
        )

    clustered = cluster_clone_pairs(raw_pairs, exclude_tests=exclude_tests, max_findings=max_findings)
    return clustered, [], True


def run_jscpd(
    root: Path,
    jscpd_bin: str,
    scope_files: Optional[Set[str]],
    min_lines: int,
    min_tokens: int,
    max_findings: int,
    exclude_tests: bool,
) -> tuple[list[dict[str, Any]], list[str], bool]:
    ignore_glob = ",".join(f"**/{d}/**" for d in sorted(IGNORED_DIRS))
    with tempfile.TemporaryDirectory(prefix="deadwood-jscpd-") as tmp:
        cmd = [
            jscpd_bin,
            "--silent",
            "--reporters",
            "json",
            "--output",
            tmp,
            "--min-lines",
            str(min_lines),
            "--min-tokens",
            str(min_tokens),
            "--format",
            "rust,typescript,tsx",
            "--ignore",
            ignore_glob,
            str(root),
        ]
        res = run_cmd(cmd, cwd=root, timeout=120)
        if res["timed_out"]:
            return [], ["jscpd timed out"], False
        report_path = Path(tmp) / "jscpd-report.json"
        if not report_path.is_file():
            return [], [f"jscpd did not produce a report (exit {res['exit_code']})"], False
        return parse_jscpd_json(
            read_text_safe(report_path),
            root,
            scope_files=scope_files,
            exclude_tests=exclude_tests,
            max_findings=max_findings,
        )


def _extract_brace_body(text: str, open_brace_idx: int) -> str:
    depth = 0
    for idx in range(open_brace_idx, len(text)):
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[open_brace_idx + 1 : idx]
    return ""


def _canon_field(name: str) -> str:
    return re.sub(r"_", "", name).lower()


def _extract_rust_fields(body: str) -> list[str]:
    fields: list[str] = []
    for line in body.splitlines():
        s = line.strip()
        if not s or s.startswith("//") or s.startswith("#["):
            continue
        m = re.match(r"^(?:pub(?:\([^)]*\))?\s+)?([a-z_][a-z0-9_]*)\s*:", s)
        if m:
            fields.append(m.group(1))
    return fields


def _extract_ts_fields(body: str) -> list[str]:
    fields: list[str] = []
    for line in body.splitlines():
        s = line.strip()
        if not s or s.startswith("//") or s.startswith("/*") or s.startswith("*"):
            continue
        m = re.match(r"^(?:readonly\s+)?([A-Za-z_][A-Za-z0-9_]*)\??\s*:", s)
        if m:
            fields.append(m.group(1))
    return fields


def scan_cross_language_contracts(
    root: Path,
    rs_files: list[str],
    ts_files: list[str],
    scope_files: Optional[Set[str]],
) -> list[dict[str, Any]]:
    if not rs_files or not ts_files:
        return []

    rust_types: dict[str, list[tuple[str, int, list[str]]]] = defaultdict(list)
    for rel in rs_files:
        text = read_text_safe(root / rel)
        for m in RUST_STRUCT_RE.finditer(text):
            name = m.group(1)
            if name in GENERIC_TYPE_NAMES:
                continue
            line_no = text.count("\n", 0, m.start()) + 1
            body = _extract_brace_body(text, m.end() - 1)
            fields = _extract_rust_fields(body)
            if fields:
                rust_types[name].append((rel, line_no, fields))

    ts_types: dict[str, list[tuple[str, int, list[str]]]] = defaultdict(list)
    for rel in ts_files:
        text = read_text_safe(root / rel)
        for m in TS_INTERFACE_RE.finditer(text):
            name = m.group(1) or m.group(2)
            if not name or name in GENERIC_TYPE_NAMES:
                continue
            line_no = text.count("\n", 0, m.start()) + 1
            body = _extract_brace_body(text, m.end() - 1)
            fields = _extract_ts_fields(body)
            if fields:
                ts_types[name].append((rel, line_no, fields))

    findings: list[dict[str, Any]] = []
    for name in sorted(set(rust_types) & set(ts_types)):
        for r_file, r_line, r_fields in rust_types[name]:
            for t_file, t_line, t_fields in ts_types[name]:
                if scope_files is not None and r_file not in scope_files and t_file not in scope_files:
                    continue
                r_canon = {_canon_field(f) for f in r_fields}
                t_canon = {_canon_field(f) for f in t_fields}
                only_rust = sorted(r_canon - t_canon)
                only_ts = sorted(t_canon - r_canon)
                drift = (
                    f"field drift detected (rust-only: {only_rust or 'none'}, ts-only: {only_ts or 'none'})"
                    if (only_rust or only_ts)
                    else "matching fields mirrored manually in both Rust and TypeScript"
                )
                findings.append(
                    {
                        "category": "cross-language-contract",
                        "tier": 3,
                        "confidence": "medium",
                        "file": r_file,
                        "line": r_line,
                        "duplicate_file": t_file,
                        "duplicate_line": t_line,
                        "symbol": name,
                        "source": "deadwood-contract-scanner",
                        "message": f"type '{name}' defined in both {r_file}:{r_line} and {t_file}:{t_line}; {drift}",
                    }
                )
    return findings


def scan_dupes(
    root: Path,
    *,
    diff: bool = False,
    base: Optional[str] = None,
    min_lines: int = 8,
    min_tokens: int = 45,
    max_findings: int = 30,
    no_jscpd: bool = False,
    exclude_tests: bool = False,
) -> dict[str, Any]:
    errors: list[str] = []
    scope_files: Optional[Set[str]] = None
    scope_label = "full"
    if diff or base:
        scope_label = f"diff:{base}" if base else "diff:working-tree"
        scope_files, git_errs = git_changed_files(root, base=base)
        errors.extend(git_errs)

    all_files = walk_files(root, SOURCE_EXTS)
    rs_files = [f for f in all_files if f.endswith(".rs")]
    ts_files = [f for f in all_files if not f.endswith(".rs")]

    if not all_files:
        return {
            "tool": "scan_dupes",
            "root": str(root),
            "scope": scope_label,
            "status": "unavailable",
            "tools_used": [],
            "tools_missing": [],
            "findings": [],
            "errors": errors,
        }

    tools_used: list[str] = []
    tools_missing: list[str] = []
    findings: list[dict[str, Any]] = []

    used_jscpd = False
    if not no_jscpd:
        jscpd_bin = find_local_bin(root, "jscpd")
        if jscpd_bin:
            j_findings, j_errs, j_ok = run_jscpd(
                root,
                jscpd_bin,
                scope_files,
                min_lines,
                min_tokens,
                max_findings,
                exclude_tests,
            )
            if j_ok:
                tools_used.append("jscpd")
                used_jscpd = True
                findings.extend(j_findings)
            errors.extend(j_errs)
        else:
            tools_missing.append("jscpd")

    if not used_jscpd:
        tools_used.append("deadwood-clone-scanner")
        findings.extend(
            scan_stdlib_clones(
                root,
                all_files,
                scope_files=scope_files,
                min_lines=min_lines,
                min_tokens=min_tokens,
                max_findings=max_findings,
                exclude_tests=exclude_tests,
            )
        )

    if rs_files and ts_files:
        tools_used.append("deadwood-contract-scanner")
        findings.extend(scan_cross_language_contracts(root, rs_files, ts_files, scope_files))

    status = "ok" if not errors else "partial"
    return {
        "tool": "scan_dupes",
        "root": str(root),
        "scope": scope_label,
        "status": status,
        "tools_used": tools_used,
        "tools_missing": tools_missing,
        "findings": findings,
        "errors": errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only duplication scanner for Rust and TypeScript.")
    parser.add_argument("--root", default=".", help="Target repository root")
    parser.add_argument("--diff", action="store_true", help="Keep only findings touching changed files")
    parser.add_argument("--base", default=None, help="Git base ref (implies --diff)")
    parser.add_argument("--min-lines", type=int, default=8, help="Minimum logical lines per clone")
    parser.add_argument("--min-tokens", type=int, default=45, help="Minimum tokens per clone")
    parser.add_argument("--max-findings", type=int, default=30, help="Maximum clone clusters to return")
    parser.add_argument("--no-jscpd", action="store_true", help="Force built-in stdlib clone scanner")
    parser.add_argument("--exclude-tests", action="store_true", help="Omit test-only clone clusters")
    args = parser.parse_args()

    try:
        root = resolve_root(args.root)
    except ValueError as exc:
        emit_json({"tool": "scan_dupes", "status": "error", "errors": [str(exc)]}, exit_code=1)
        return

    emit_json(
        scan_dupes(
            root,
            diff=args.diff,
            base=args.base,
            min_lines=args.min_lines,
            min_tokens=args.min_tokens,
            max_findings=args.max_findings,
            no_jscpd=args.no_jscpd,
            exclude_tests=args.exclude_tests,
        )
    )


if __name__ == "__main__":
    main()
