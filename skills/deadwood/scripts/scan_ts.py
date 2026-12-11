#!/usr/bin/env python3
"""Read-only TypeScript dead-code, alias-aware orphan, and suppression scanner."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Optional, Set

from _common import (
    emit_json,
    find_commented_code_blocks,
    find_files_named,
    find_local_bin,
    git_changed_files,
    read_text_safe,
    resolve_root,
    run_cmd,
    to_rel_posix,
    walk_files,
)

TS_EXTS = (".ts", ".tsx", ".mts", ".cts")
TS_UNUSED_CODES: dict[str, tuple[str, int]] = {
    "TS6133": ("unused-symbol", 1),
    "TS6192": ("unused-imports", 1),
    "TS6196": ("unused-type", 2),
    "TS6198": ("unused-destructured", 1),
    "TS6199": ("unused-variables", 1),
    "TS7027": ("unreachable-code", 1),
}

TSC_DIAG_RE = re.compile(r"^(.+?)\((\d+),(\d+)\):\s+error\s+(TS\d+):\s+(.+)$")

TS_SUPPRESSION_RE = re.compile(
    r"(@ts-ignore|@ts-nocheck|@ts-expect-error|"
    r"eslint-disable(?:-next-line|-line)?(?:\s+[^\n*]*)?)"
)
ESLINT_UNUSED_HINTS = (
    "no-unused-vars",
    "@typescript-eslint/no-unused-vars",
    "no-unreachable",
)

IMPORT_SPEC_RE = re.compile(
    r"""(?:import|export)\s+(?:[^'"]*?\s+from\s+)?['"]([^'"]+)['"]|"""
    r"""(?:import|require)\s*\(\s*['"]([^'"]+)['"]\s*\)"""
)

TS_COMMENT_CODE_RE = re.compile(
    r"\b(?:const|let|var|function|return|import|export|interface|type|class|async|await|if|else)\b|=>|[;{}]"
)

CONVENTION_ENTRY_NAMES = {
    "index",
    "main",
    "app",
    "page",
    "layout",
    "route",
    "loading",
    "error",
    "not-found",
    "middleware",
    "instrumentation",
    "+page",
    "+layout",
    "+server",
    "+error",
}


def strip_jsonc(text: str) -> str:
    """Strip // and /* */ comments and trailing commas from JSONC (tsconfig.json)."""
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(nxt)
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == "/" and nxt == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
        elif ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
        else:
            out.append(ch)
            i += 1
    cleaned = "".join(out)
    # Remove trailing commas before } or ] outside strings
    return re.sub(r",(\s*[}\]])", r"\1", cleaned)


def load_tsconfig_aliases(tsconfig_path: Path, seen: Optional[Set[Path]] = None) -> tuple[Path, dict[str, list[str]]]:
    """Load merged (base_dir, paths) from a tsconfig.json (following local extends)."""
    resolved = tsconfig_path.resolve()
    visited = set() if seen is None else seen
    if resolved in visited or not resolved.is_file():
        return resolved.parent, {}
    visited.add(resolved)

    try:
        data = json.loads(strip_jsonc(read_text_safe(resolved)))
    except json.JSONDecodeError:
        return resolved.parent, {}
    if not isinstance(data, dict):
        return resolved.parent, {}

    base_dir = resolved.parent
    merged_paths: dict[str, list[str]] = {}

    extends = data.get("extends")
    if isinstance(extends, str) and extends.startswith("."):
        parent_cand = (resolved.parent / extends)
        if not parent_cand.suffix:
            parent_cand = parent_cand.with_suffix(".json")
        if parent_cand.is_file():
            p_base, p_paths = load_tsconfig_aliases(parent_cand, visited)
            base_dir = p_base
            merged_paths.update(p_paths)

    opts = data.get("compilerOptions")
    if isinstance(opts, dict):
        if isinstance(opts.get("baseUrl"), str):
            base_dir = (resolved.parent / opts["baseUrl"]).resolve()
        raw_paths = opts.get("paths")
        if isinstance(raw_paths, dict):
            for pat, targets in raw_paths.items():
                if isinstance(pat, str) and isinstance(targets, list):
                    merged_paths[pat] = [t for t in targets if isinstance(t, str)]

    return base_dir, merged_paths


def parse_knip_json(
    stdout: str,
    scope_files: Optional[Set[str]] = None,
) -> tuple[list[dict[str, Any]], list[str], bool]:
    text = stdout.strip()
    if not text.startswith("{"):
        return [], [], False
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return [], [f"failed to parse knip JSON: {exc}"], False

    findings: list[dict[str, Any]] = []
    for rel in data.get("files", []) or []:
        rel_posix = Path(rel).as_posix()
        if scope_files is not None and rel_posix not in scope_files:
            continue
        findings.append(
            {
                "category": "orphan-file",
                "tier": 2,
                "confidence": "high",
                "file": rel_posix,
                "line": 1,
                "source": "knip",
                "message": "file is not reachable from configured entrypoints",
            }
        )

    for issue in data.get("issues", []) or []:
        rel_posix = Path(issue.get("file", "")).as_posix()
        if not rel_posix:
            continue
        if scope_files is not None and rel_posix not in scope_files:
            continue
        for key, category in (
            ("dependencies", "unused-dependency"),
            ("devDependencies", "unused-dev-dependency"),
            ("exports", "unused-export"),
            ("types", "unused-type"),
            ("enumMembers", "unused-enum-member"),
            ("classMembers", "unused-class-member"),
        ):
            items = issue.get(key) or []
            if isinstance(items, dict):
                items = list(items.values())
            for item in items:
                if isinstance(item, dict):
                    name = item.get("name") or item.get("symbol") or str(item)
                    line_no = int(item.get("line") or 1)
                else:
                    name = str(item)
                    line_no = 1
                findings.append(
                    {
                        "category": category,
                        "tier": 2,
                        "confidence": "high",
                        "file": rel_posix,
                        "line": line_no,
                        "source": "knip",
                        "message": f"unused {category.replace('-', ' ')}: '{name}'",
                    }
                )
    return findings, [], True


def run_knip(
    root: Path,
    knip_bin: str,
    scope_files: Optional[Set[str]],
) -> tuple[list[dict[str, Any]], list[str], bool]:
    res = run_cmd([knip_bin, "--reporter", "json"], cwd=root, timeout=120)
    if res["timed_out"]:
        return [], ["knip timed out"], False
    stdout = res["stdout"].strip()
    if not stdout.startswith("{"):
        if not res["ok"]:
            snippet = (res["stderr"] or stdout).splitlines()[-2:]
            return [], [f"knip did not produce JSON: {' | '.join(snippet)}"], False
        return [], [], True
    return parse_knip_json(stdout, scope_files=scope_files)


def parse_fallow_json(
    stdout: str,
    scope_files: Optional[Set[str]] = None,
) -> tuple[list[dict[str, Any]], list[str], bool]:
    text = stdout.strip()
    if not text or not (text.startswith("{") or text.startswith("[")):
        return [], [], False
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return [], [f"failed to parse fallow JSON: {exc}"], False

    findings: list[dict[str, Any]] = []
    if isinstance(data, dict):
        for rel in data.get("unused_files", []) or []:
            rel_posix = Path(rel if isinstance(rel, str) else rel.get("path", "")).as_posix()
            if rel_posix and (scope_files is None or rel_posix in scope_files):
                findings.append(
                    {
                        "category": "orphan-file",
                        "tier": 2,
                        "confidence": "high",
                        "file": rel_posix,
                        "line": 1,
                        "source": "fallow",
                        "message": "unused file reported by fallow",
                    }
                )
        for key, cat in (
            ("unused_exports", "unused-export"),
            ("unused_types", "unused-type"),
            ("unused_dependencies", "unused-dependency"),
        ):
            for item in data.get(key, []) or []:
                if not isinstance(item, dict):
                    continue
                rel_posix = Path(item.get("path") or item.get("file") or "package.json").as_posix()
                if scope_files is not None and rel_posix not in scope_files:
                    continue
                name = item.get("name") or item.get("export") or item.get("dependency") or "symbol"
                findings.append(
                    {
                        "category": cat,
                        "tier": 2,
                        "confidence": "high",
                        "file": rel_posix,
                        "line": int(item.get("line") or 1),
                        "source": "fallow",
                        "message": f"{cat.replace('-', ' ')}: '{name}'",
                    }
                )
    return findings, [], True


def run_fallow(
    root: Path,
    fallow_bin: str,
    scope_files: Optional[Set[str]],
) -> tuple[list[dict[str, Any]], list[str], bool]:
    res = run_cmd([fallow_bin, "dead-code", "--format", "json"], cwd=root, timeout=120)
    if res["timed_out"]:
        return [], ["fallow timed out"], False
    findings, errs, ok = parse_fallow_json(res["stdout"], scope_files=scope_files)
    if not ok and not errs:
        return [], [f"fallow did not emit JSON (exit {res['exit_code']})"], False
    return findings, errs, ok


def parse_tsc_output(
    output: str,
    root: Path,
    scope_files: Optional[Set[str]] = None,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    seen: Set[tuple[str, int, str]] = set()
    for line in output.splitlines():
        m = TSC_DIAG_RE.match(line.strip())
        if not m:
            continue
        raw_file, line_str, _col, code, msg = m.groups()
        if code not in TS_UNUSED_CODES:
            continue
        fpath = Path(raw_file)
        if not fpath.is_absolute():
            fpath = root / fpath
        rel_file = to_rel_posix(fpath, root)
        if scope_files is not None and rel_file not in scope_files:
            continue
        line_no = int(line_str)
        key = (rel_file, line_no, code)
        if key in seen:
            continue
        seen.add(key)
        cat, tier = TS_UNUSED_CODES[code]
        findings.append(
            {
                "category": cat,
                "tier": tier,
                "confidence": "high",
                "file": rel_file,
                "line": line_no,
                "source": "tsc",
                "message": f"{code}: {msg}",
            }
        )
    return findings


def run_tsc(
    root: Path,
    tsc_bin: str,
    tsconfig_files: list[str],
    scope_files: Optional[Set[str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    findings: list[dict[str, Any]] = []
    errors: list[str] = []
    targets = [rel for rel in tsconfig_files if Path(rel).name == "tsconfig.json"]
    if not targets:
        return [], []

    for rel_cfg in targets:
        cfg_path = root / rel_cfg
        res = run_cmd([tsc_bin, "--noEmit", "--pretty", "false", "-p", str(cfg_path)], cwd=root, timeout=120)
        if res["timed_out"]:
            errors.append(f"tsc timed out for {rel_cfg}")
            continue
        combined = "\n".join([res["stdout"], res["stderr"]])
        findings.extend(parse_tsc_output(combined, root, scope_files=scope_files))
    return findings, errors


def scan_suppressions_and_comments(root: Path, ts_files: list[str]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for rel in ts_files:
        text = read_text_safe(root / rel)
        for idx, line in enumerate(text.splitlines(), start=1):
            for match in TS_SUPPRESSION_RE.finditer(line):
                token = match.group(1).strip()
                if token.startswith("eslint-disable"):
                    parts = token.split(None, 1)
                    rule_list = parts[1].strip() if len(parts) > 1 else ""
                    if rule_list and not any(h in rule_list for h in ESLINT_UNUSED_HINTS):
                        continue
                findings.append(
                    {
                        "category": "suppressed-warning",
                        "tier": 2,
                        "confidence": "medium",
                        "file": rel,
                        "line": idx,
                        "source": "deadwood-heuristic",
                        "message": f"suppression directive: {token}",
                    }
                )
        findings.extend(
            find_commented_code_blocks(
                rel,
                text,
                doc_prefixes=("///",),
                code_re=TS_COMMENT_CODE_RE,
            )
        )
    return findings


def _match_ts_candidate(base: Path, root: Path, all_set: Set[str]) -> Optional[str]:
    candidates: list[Path] = []
    ext_map = {".js": (".ts", ".tsx"), ".jsx": (".tsx", ".ts"), ".mjs": (".mts",), ".cjs": (".cts",)}
    if base.suffix in ext_map:
        for ts_ext in ext_map[base.suffix]:
            candidates.append(base.with_suffix(ts_ext))
    else:
        candidates.append(base)
        for ext in TS_EXTS:
            candidates.append(Path(f"{base}{ext}"))
        for ext in TS_EXTS:
            candidates.append(base / f"index{ext}")

    for cand in candidates:
        rel = to_rel_posix(cand, root)
        if rel in all_set:
            return rel
    return None


def _resolve_ts_specifier(
    importer: Path,
    spec: str,
    root: Path,
    all_set: Set[str],
    tsconfig_map: list[tuple[Path, Path, dict[str, list[str]]]],
) -> Optional[str]:
    if spec.startswith("."):
        return _match_ts_candidate((importer.parent / spec).resolve(), root, all_set)

    # Try nearest matching tsconfig's paths / baseUrl
    imp_resolved = importer.resolve()
    for cfg_dir, base_dir, paths in tsconfig_map:
        try:
            imp_resolved.relative_to(cfg_dir)
        except ValueError:
            continue
        for pat, targets in paths.items():
            if "*" in pat:
                prefix, suffix = pat.split("*", 1)
                if spec.startswith(prefix) and spec.endswith(suffix):
                    wild = spec[len(prefix) : len(spec) - len(suffix) if suffix else len(spec)]
                    for target in targets:
                        mapped = target.replace("*", wild, 1)
                        hit = _match_ts_candidate((base_dir / mapped).resolve(), root, all_set)
                        if hit:
                            return hit
            elif spec == pat:
                for target in targets:
                    hit = _match_ts_candidate((base_dir / target).resolve(), root, all_set)
                    if hit:
                        return hit
        # Also allow bare baseUrl imports (e.g. "components/Button" with baseUrl: "src")
        hit = _match_ts_candidate((base_dir / spec).resolve(), root, all_set)
        if hit:
            return hit
    return None


def _is_entry_or_test(rel: str, pkg_mentions: str) -> bool:
    p = Path(rel)
    name = p.name
    stem = p.stem
    if name.endswith(".d.ts"):
        return True
    if any(tag in name for tag in (".test.", ".spec.", ".stories.", ".config.")):
        return True
    if stem.lower() in CONVENTION_ENTRY_NAMES:
        return True
    if any(part in {"tests", "__tests__", "e2e", "pages", "app", "routes", "bin"} for part in p.parts):
        return True
    if rel in pkg_mentions or (stem in pkg_mentions and f"{stem}." in pkg_mentions):
        return True
    return False


def scan_orphan_ts_files(
    root: Path,
    all_ts_files: list[str],
    tsconfig_files: list[str],
    scope_files: Optional[Set[str]],
) -> list[dict[str, Any]]:
    all_set = set(all_ts_files)
    # Sort tsconfigs deepest-first so nested workspace packages match before root
    tsconfig_map: list[tuple[Path, Path, dict[str, list[str]]]] = []
    for rel_cfg in sorted(tsconfig_files, key=lambda s: (-len(Path(s).parts), s)):
        cfg_path = root / rel_cfg
        base_dir, paths = load_tsconfig_aliases(cfg_path)
        tsconfig_map.append((cfg_path.parent.resolve(), base_dir, paths))

    imported: Set[str] = set()
    for rel in all_ts_files:
        fpath = root / rel
        text = read_text_safe(fpath)
        for match in IMPORT_SPEC_RE.finditer(text):
            spec = match.group(1) or match.group(2)
            if not spec:
                continue
            resolved = _resolve_ts_specifier(fpath, spec, root, all_set, tsconfig_map)
            if resolved:
                imported.add(resolved)

    pkg_blobs = "\n".join(
        read_text_safe(root / pkg) for pkg in find_files_named(root, ["package.json"])
    )

    findings: list[dict[str, Any]] = []
    for rel in all_ts_files:
        if scope_files is not None and rel not in scope_files:
            continue
        if rel in imported:
            continue
        if "src" not in Path(rel).parts:
            continue
        if _is_entry_or_test(rel, pkg_blobs):
            continue
        findings.append(
            {
                "category": "orphan-file",
                "tier": 2,
                "confidence": "medium",
                "file": rel,
                "line": 1,
                "source": "deadwood-heuristic",
                "message": (
                    "no relative or tsconfig-alias import references this file "
                    "(verify dynamic imports, bundler aliases, and package entrypoints)"
                ),
            }
        )
    return findings


def scan_ts(
    root: Path,
    *,
    diff: bool = False,
    base: Optional[str] = None,
    no_tools: bool = False,
) -> dict[str, Any]:
    errors: list[str] = []
    scope_files: Optional[Set[str]] = None
    scope_label = "full"
    if diff or base:
        scope_label = f"diff:{base}" if base else "diff:working-tree"
        scope_files, git_errs = git_changed_files(root, base=base)
        errors.extend(git_errs)

    all_ts_files = walk_files(root, TS_EXTS)
    scoped_ts_files = (
        [f for f in all_ts_files if f in scope_files] if scope_files is not None else all_ts_files
    )
    tsconfig_files = [
        rel
        for rel in walk_files(root, (".json",))
        if Path(rel).name == "tsconfig.json" or Path(rel).name.startswith("tsconfig.")
    ]

    if not all_ts_files and not tsconfig_files:
        return {
            "tool": "scan_ts",
            "root": str(root),
            "scope": scope_label,
            "status": "unavailable",
            "tools_used": [],
            "tools_missing": [],
            "findings": [],
            "errors": errors,
        }

    tools_used: list[str] = ["deadwood-heuristic"]
    tools_missing: list[str] = []
    findings: list[dict[str, Any]] = []
    has_graph_tool = False

    if not no_tools:
        knip_bin = find_local_bin(root, "knip")
        if knip_bin:
            k_findings, k_errs, k_ok = run_knip(root, knip_bin, scope_files)
            if k_ok:
                tools_used.append("knip")
                has_graph_tool = True
            findings.extend(k_findings)
            errors.extend(k_errs)
        else:
            tools_missing.append("knip")

        fallow_bin = find_local_bin(root, "fallow")
        if fallow_bin and not has_graph_tool:
            f_findings, f_errs, f_ok = run_fallow(root, fallow_bin, scope_files)
            if f_ok:
                tools_used.append("fallow")
                has_graph_tool = True
            findings.extend(f_findings)
            errors.extend(f_errs)
        elif not fallow_bin:
            tools_missing.append("fallow")

        tsc_bin = find_local_bin(root, "tsc")
        if tsc_bin and tsconfig_files:
            tools_used.append("tsc")
            t_findings, t_errs = run_tsc(root, tsc_bin, tsconfig_files, scope_files)
            findings.extend(t_findings)
            errors.extend(t_errs)
        elif not tsc_bin:
            tools_missing.append("tsc")

    findings.extend(scan_suppressions_and_comments(root, scoped_ts_files))
    if not has_graph_tool:
        findings.extend(scan_orphan_ts_files(root, all_ts_files, tsconfig_files, scope_files))

    findings.sort(key=lambda f: (f["tier"], f["file"], f["line"], f["category"]))
    status = "ok" if not errors else "partial"
    return {
        "tool": "scan_ts",
        "root": str(root),
        "scope": scope_label,
        "status": status,
        "tools_used": tools_used,
        "tools_missing": tools_missing,
        "findings": findings,
        "errors": errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only TypeScript dead-code scanner.")
    parser.add_argument("--root", default=".", help="Target repository root")
    parser.add_argument("--diff", action="store_true", help="Restrict findings to git changed files")
    parser.add_argument("--base", default=None, help="Git base ref (implies --diff)")
    parser.add_argument("--no-tools", action="store_true", help="Skip knip, fallow, and tsc")
    args = parser.parse_args()

    try:
        root = resolve_root(args.root)
    except ValueError as exc:
        emit_json({"tool": "scan_ts", "status": "error", "errors": [str(exc)]}, exit_code=1)
        return

    emit_json(scan_ts(root, diff=args.diff, base=args.base, no_tools=args.no_tools))


if __name__ == "__main__":
    main()
