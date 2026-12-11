#!/usr/bin/env python3
"""Read-only duplication and Rust<->TypeScript contract overlap scanner."""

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
    # Shared / Rust / TypeScript structural keywords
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


def tokenize_normalized(line: str) -> tuple[list[str], list[str]]:
    """Return (raw_tokens, normalized_tokens) for a single line."""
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
        if not (s.startswith("import ") or s.startswith("use ") or s.startswith("export ") and " from " in s):
            return False
    return True


def scan_stdlib_clones(
    root: Path,
    files: list[str],
    *,
    scope_files: Optional[Set[str]],
    min_lines: int,
    min_tokens: int,
    max_findings: int,
) -> list[dict[str, Any]]:
    # Build per-file logical line records: (orig_line_no, raw_line, raw_tokens, norm_tokens)
    per_file: dict[str, list[tuple[int, str, list[str], list[str]]]] = {}
    buckets: dict[str, list[tuple[str, int]]] = defaultdict(list)

    for rel in files:
        text = read_text_safe(root / rel)
        cleaned = strip_comments_preserve_lines(text)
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

    # Expand pairwise matches into maximal contiguous spans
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
                # Backtrack to true start of matching normalized run
                s1, s2 = idx1_, idx2_
                while s1 > 0 and s2 > 0 and rec1[s1 - 1][3] == rec2[s2 - 1][3]:
                    s1 -= 1
                    s2 -= 1
                # Extend forward
                e1, e2 = idx1_ + min_lines, idx2_ + min_lines
                while e1 < len(rec1) and e2 < len(rec2) and rec1[e1][3] == rec2[e2][3]:
                    e1 += 1
                    e2 += 1

                # Prevent self-overlap when both halves are in the same file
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

                exact = all(
                    rec1[s1 + k][2] == rec2[s2 + k][2] for k in range(e1 - s1)
                )
                pair_spans[(f1_, f2_)].append((s1, e1 - 1, s2, e2 - 1, exact))

    findings: list[dict[str, Any]] = []
    for (f1, f2), spans in pair_spans.items():
        rec1 = per_file[f1]
        rec2 = per_file[f2]
        # Keep maximal non-subsumed spans for each file pair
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
            logical_len = e1 - s1 + 1
            clone_type = "type-1-exact" if exact else "type-2-renamed"
            findings.append(
                {
                    "category": "duplication",
                    "tier": 3,
                    "confidence": "high" if exact else "medium",
                    "file": f1,
                    "line": l1_start,
                    "end_line": l1_end,
                    "duplicate_file": f2,
                    "duplicate_line": l2_start,
                    "duplicate_end_line": l2_end,
                    "logical_lines": logical_len,
                    "clone_type": clone_type,
                    "source": "deadwood-clone-scanner",
                    "message": (
                        f"{logical_len}-line {clone_type} clone between "
                        f"{f1}:{l1_start}-{l1_end} and {f2}:{l2_start}-{l2_end}"
                    ),
                }
            )

    findings.sort(
        key=lambda f: (-int(f.get("logical_lines", 0)), f["file"], f["line"], f["duplicate_file"])
    )
    return findings[:max_findings]


def run_jscpd(
    root: Path,
    jscpd_bin: str,
    scope_files: Optional[Set[str]],
    min_lines: int,
    min_tokens: int,
    max_findings: int,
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
        try:
            data = json.loads(read_text_safe(report_path))
        except json.JSONDecodeError as exc:
            return [], [f"failed to parse jscpd JSON: {exc}"], False

        findings: list[dict[str, Any]] = []
        for dup in data.get("duplicates", []):
            first = dup.get("firstFile") or {}
            second = dup.get("secondFile") or {}
            f1 = to_rel_posix(Path(first.get("name", "")), root)
            f2 = to_rel_posix(Path(second.get("name", "")), root)
            if scope_files is not None and f1 not in scope_files and f2 not in scope_files:
                continue
            l1s = int((first.get("startLoc") or {}).get("line") or first.get("start") or 1)
            l1e = int((first.get("endLoc") or {}).get("line") or first.get("end") or l1s)
            l2s = int((second.get("startLoc") or {}).get("line") or second.get("start") or 1)
            l2e = int((second.get("endLoc") or {}).get("line") or second.get("end") or l2s)
            lines_count = int(dup.get("lines") or max(1, l1e - l1s + 1))
            findings.append(
                {
                    "category": "duplication",
                    "tier": 3,
                    "confidence": "high",
                    "file": f1,
                    "line": l1s,
                    "end_line": l1e,
                    "duplicate_file": f2,
                    "duplicate_line": l2s,
                    "duplicate_end_line": l2e,
                    "logical_lines": lines_count,
                    "clone_type": "jscpd",
                    "source": "jscpd",
                    "message": (
                        f"{lines_count}-line clone reported by jscpd between "
                        f"{f1}:{l1s}-{l1e} and {f2}:{l2s}-{l2e}"
                    ),
                }
            )
        findings.sort(key=lambda f: (-int(f["logical_lines"]), f["file"], f["line"]))
        return findings[:max_findings], [], True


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


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only duplication scanner for Rust and TypeScript.")
    parser.add_argument("--root", default=".", help="Target repository root")
    parser.add_argument("--diff", action="store_true", help="Keep only findings touching changed files")
    parser.add_argument("--base", default=None, help="Git base ref (implies --diff)")
    parser.add_argument("--min-lines", type=int, default=8, help="Minimum logical lines per clone")
    parser.add_argument("--min-tokens", type=int, default=45, help="Minimum tokens per clone")
    parser.add_argument("--max-findings", type=int, default=30, help="Maximum clone findings to return")
    parser.add_argument("--no-jscpd", action="store_true", help="Force built-in stdlib clone scanner")
    args = parser.parse_args()

    try:
        root = resolve_root(args.root)
    except ValueError as exc:
        emit_json({"tool": "scan_dupes", "status": "error", "errors": [str(exc)]}, exit_code=1)
        return

    errors: list[str] = []
    scope_files: Optional[Set[str]] = None
    scope_label = "full"
    if args.diff or args.base:
        scope_label = f"diff:{args.base}" if args.base else "diff:working-tree"
        scope_files, git_errs = git_changed_files(root, base=args.base)
        errors.extend(git_errs)

    all_files = walk_files(root, SOURCE_EXTS)
    rs_files = [f for f in all_files if f.endswith(".rs")]
    ts_files = [f for f in all_files if not f.endswith(".rs")]

    if not all_files:
        emit_json(
            {
                "tool": "scan_dupes",
                "root": str(root),
                "scope": scope_label,
                "status": "unavailable",
                "tools_used": [],
                "tools_missing": [],
                "findings": [],
                "errors": errors,
            }
        )
        return

    tools_used: list[str] = []
    tools_missing: list[str] = []
    findings: list[dict[str, Any]] = []

    used_jscpd = False
    if not args.no_jscpd:
        jscpd_bin = find_local_bin(root, "jscpd")
        if jscpd_bin:
            j_findings, j_errs, j_ok = run_jscpd(
                root,
                jscpd_bin,
                scope_files,
                args.min_lines,
                args.min_tokens,
                args.max_findings,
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
                min_lines=args.min_lines,
                min_tokens=args.min_tokens,
                max_findings=args.max_findings,
            )
        )

    if rs_files and ts_files:
        tools_used.append("deadwood-contract-scanner")
        findings.extend(scan_cross_language_contracts(root, rs_files, ts_files, scope_files))

    status = "ok" if not errors else "partial"
    emit_json(
        {
            "tool": "scan_dupes",
            "root": str(root),
            "scope": scope_label,
            "status": status,
            "tools_used": tools_used,
            "tools_missing": tools_missing,
            "findings": findings,
            "errors": errors,
        }
    )


if __name__ == "__main__":
    main()
