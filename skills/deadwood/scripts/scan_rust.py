#!/usr/bin/env python3
"""Read-only Rust dead-code, suppression, feature, and dependency scanner."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Optional, Set

from _common import (
    IGNORED_DIRS,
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

TIER1_LINTS: Set[str] = {
    "unused_imports",
    "unused_variables",
    "unused_mut",
    "unreachable_code",
}

TIER2_LINTS: Set[str] = {
    "dead_code",
    "unused_assignments",
    "unused_macros",
    "unreachable_patterns",
    "unused_parens",
    "unexpected_cfgs",
    "clippy::redundant_clone",
    "clippy::redundant_closure",
    "clippy::needless_return",
}

ALL_TARGET_LINTS: Set[str] = TIER1_LINTS | TIER2_LINTS

SUPPRESSION_RE = re.compile(r"#!?\[\s*allow\s*\(([^)]*)\)\s*\]")
SUPPRESSED_LINT_TOKENS = {
    "dead_code",
    "unused",
    "unused_imports",
    "unused_variables",
    "unused_mut",
    "unused_assignments",
    "unreachable_code",
    "unused_macros",
}

MOD_DECL_RE = re.compile(
    r"(?m)^\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+([A-Za-z_][A-Za-z0-9_]*)\s*;"
)
PATH_ATTR_RE = re.compile(r'#\[\s*path\s*=\s*"([^"]+)"\s*\]')
INCLUDE_RE = re.compile(r'include!\s*\(\s*"([^"]+)"\s*\)')
TOML_PATH_RE = re.compile(r'(?m)^\s*path\s*=\s*"([^"]+\.rs)"')

CFG_FEATURE_ATTR_RE = re.compile(
    r'#!?\[\s*(?:cfg|cfg_attr)\s*\([^\]]*feature\s*=\s*"([^"]+)"'
)
TOML_SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
TOML_KEY_RE = re.compile(r'^\s*(?:"([^"]+)"|([A-Za-z0-9_-]+))\s*=')

RUST_COMMENT_CODE_RE = re.compile(
    r"\b(?:fn|let|struct|enum|impl|match|return|use|pub|const|trait|if|else|for|while)\b|[;{}]"
)


def select_cargo_roots(root: Path, cargo_files: list[str]) -> list[Path]:
    """Return top-level Cargo workspace/crate dirs without double-scanning members."""
    ordered = sorted((root / rel).parent for rel in cargo_files)
    selected: list[Path] = []
    for crate_dir in ordered:
        covered = False
        for existing in selected:
            try:
                crate_dir.relative_to(existing)
                existing_text = read_text_safe(existing / "Cargo.toml")
                if re.search(r"(?m)^\s*\[workspace\]", existing_text):
                    covered = True
                    break
            except ValueError:
                continue
        if not covered:
            selected.append(crate_dir)
    return selected


def parse_cargo_messages(
    stdout: str,
    root: Path,
    crate_dir: Path,
    subcmd: str,
    scope_files: Optional[Set[str]],
) -> tuple[list[dict[str, Any]], int]:
    """Parse `cargo check/clippy --message-format=json` output."""
    findings: list[dict[str, Any]] = []
    seen: Set[tuple[str, int, str, str]] = set()
    compile_errors = 0

    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if obj.get("reason") != "compiler-message":
            continue
        msg = obj.get("message") or {}
        if msg.get("level") == "error":
            compile_errors += 1
            continue
        code_obj = msg.get("code") or {}
        code = code_obj.get("code") or ""
        if code not in ALL_TARGET_LINTS:
            continue

        spans = msg.get("spans") or []
        primary = next((s for s in spans if s.get("is_primary")), spans[0] if spans else None)
        if not primary:
            continue

        raw_file = primary.get("file_name") or ""
        file_path = Path(raw_file)
        if not file_path.is_absolute():
            file_path = crate_dir / file_path
        rel_file = to_rel_posix(file_path, root)
        if scope_files is not None and rel_file not in scope_files:
            continue

        line_no = int(primary.get("line_start") or 1)
        text = (msg.get("message") or "").strip()
        dedup_key = (rel_file, line_no, code, text)
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        tier = 1 if code in TIER1_LINTS else 2
        finding: dict[str, Any] = {
            "category": code,
            "tier": tier,
            "confidence": "high",
            "file": rel_file,
            "line": line_no,
            "source": f"cargo-{subcmd}",
            "message": text,
        }
        if code == "unused_variables":
            finding["guardrail"] = "verify RAII/Drop guard before auto-removing"
        findings.append(finding)

    return findings, compile_errors


def run_cargo_diagnostics(
    root: Path,
    cargo_bin: str,
    use_clippy: bool,
    cargo_roots: list[Path],
    scope_files: Optional[Set[str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    findings: list[dict[str, Any]] = []
    errors: list[str] = []
    subcmd = "clippy" if use_clippy else "check"

    for crate_dir in cargo_roots:
        cmd = [cargo_bin, subcmd, "--all-targets", "--message-format=json"]
        res = run_cmd(cmd, cwd=crate_dir, timeout=180)
        parsed, compile_errors = parse_cargo_messages(
            res["stdout"], root, crate_dir, subcmd, scope_files
        )
        findings.extend(parsed)

        if not res["ok"]:
            rel_dir = to_rel_posix(crate_dir, root)
            if res["timed_out"]:
                errors.append(f"cargo {subcmd} in {rel_dir} timed out")
            elif compile_errors > 0:
                errors.append(
                    f"cargo {subcmd} in {rel_dir} reported {compile_errors} compile error(s); "
                    "dead-code diagnostics may be incomplete"
                )
            else:
                snippet = (res["stderr"] or "").strip().splitlines()[-3:]
                errors.append(
                    f"cargo {subcmd} in {rel_dir} exited {res['exit_code']}: {' | '.join(snippet)}"
                )

    return findings, errors


def parse_cargo_machete_output(
    stdout: str,
    root: Path,
    crate_dir: Path,
    scope_files: Optional[Set[str]] = None,
) -> list[dict[str, Any]]:
    """Parse `cargo machete` text output into structured unused-dependency findings."""
    findings: list[dict[str, Any]] = []
    current_manifest: Optional[str] = None
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m_hdr = re.match(r"^.+?--\s+(.+?Cargo\.toml):$", line)
        if m_hdr:
            manifest_path = Path(m_hdr.group(1))
            if not manifest_path.is_absolute():
                manifest_path = crate_dir / manifest_path
            current_manifest = to_rel_posix(manifest_path, root)
            continue
        if current_manifest and raw_line.startswith(("        ", "\t")):
            dep = line.split()[0]
            if scope_files is not None and current_manifest not in scope_files:
                continue
            findings.append(
                {
                    "category": "unused-dependency",
                    "tier": 2,
                    "confidence": "medium",
                    "file": current_manifest,
                    "line": 1,
                    "source": "cargo-machete",
                    "message": f"dependency '{dep}' appears unused (verify macros/features/build.rs)",
                }
            )
    return findings


def run_cargo_machete(
    root: Path,
    machete_bin: str,
    cargo_roots: list[Path],
    scope_files: Optional[Set[str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    findings: list[dict[str, Any]] = []
    errors: list[str] = []
    for crate_dir in cargo_roots:
        res = run_cmd([machete_bin], cwd=crate_dir, timeout=60)
        if res["timed_out"]:
            errors.append(f"cargo-machete timed out in {to_rel_posix(crate_dir, root)}")
            continue
        findings.extend(
            parse_cargo_machete_output(res["stdout"], root, crate_dir, scope_files=scope_files)
        )
    return findings, errors


def _parse_manifest_tables(text: str) -> tuple[Set[str], list[tuple[str, int, str]]]:
    """Extract declared feature names and (dep_name, line_no, section) from a Cargo.toml."""
    features: Set[str] = set()
    deps: list[tuple[str, int, str]] = []
    section = ""
    for idx, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        m_sec = TOML_SECTION_RE.match(line)
        if m_sec:
            section = m_sec.group(1).strip()
            continue
        m_key = TOML_KEY_RE.match(line)
        if not m_key:
            continue
        key = m_key.group(1) or m_key.group(2)
        if section == "features":
            features.add(key)
        elif section in {"dependencies", "dev-dependencies"}:
            deps.append((key, idx, section))
        elif section.startswith("dependencies.") or section.startswith("dev-dependencies."):
            parent_sec, dep_name = section.split(".", 1)
            if dep_name and not any(d[0] == dep_name and d[2] == parent_sec for d in deps):
                deps.append((dep_name, idx, parent_sec))
    return features, deps


def _crate_rs_files(crate_dir: Path) -> list[Path]:
    files: list[Path] = []
    for sub in ("src", "tests", "benches", "examples"):
        d = crate_dir / sub
        if d.is_dir():
            for p in sorted(d.rglob("*.rs")):
                if p.is_file() and not any(part in IGNORED_DIRS for part in p.parts):
                    files.append(p)
    build_rs = crate_dir / "build.rs"
    if build_rs.is_file():
        files.append(build_rs)
    return files


def scan_dead_cfg_features(
    root: Path,
    cargo_files: list[str],
    scope_files: Optional[Set[str]],
) -> list[dict[str, Any]]:
    """Flag #[cfg(feature = "...")] referencing features not declared in Cargo.toml."""
    findings: list[dict[str, Any]] = []
    for rel_manifest in cargo_files:
        manifest_path = root / rel_manifest
        manifest_text = read_text_safe(manifest_path)
        if not re.search(r"(?m)^\s*\[package\]", manifest_text):
            continue
        declared_features, _deps = _parse_manifest_tables(manifest_text)
        crate_dir = manifest_path.parent
        for rs_path in _crate_rs_files(crate_dir):
            rel_rs = to_rel_posix(rs_path, root)
            if scope_files is not None and rel_rs not in scope_files:
                continue
            text = read_text_safe(rs_path)
            for idx, line in enumerate(text.splitlines(), start=1):
                for m in CFG_FEATURE_ATTR_RE.finditer(line):
                    feat = m.group(1)
                    if feat not in declared_features:
                        findings.append(
                            {
                                "category": "dead-cfg-feature",
                                "tier": 2,
                                "confidence": "high",
                                "file": rel_rs,
                                "line": idx,
                                "source": "deadwood-heuristic",
                                "message": (
                                    f'cfg feature "{feat}" is not declared under [features] '
                                    f"in {rel_manifest}"
                                ),
                            }
                        )
    return findings


def scan_unused_cargo_deps_fallback(
    root: Path,
    cargo_files: list[str],
    scope_files: Optional[Set[str]],
) -> list[dict[str, Any]]:
    """Lightweight dependency reference pre-screen when cargo-machete is absent."""
    findings: list[dict[str, Any]] = []
    for rel_manifest in cargo_files:
        manifest_path = root / rel_manifest
        manifest_text = read_text_safe(manifest_path)
        if not re.search(r"(?m)^\s*\[package\]", manifest_text):
            continue
        if scope_files is not None and rel_manifest not in scope_files:
            continue
        _features, deps = _parse_manifest_tables(manifest_text)
        if not deps:
            continue
        crate_dir = manifest_path.parent
        crate_code = "\n".join(read_text_safe(p) for p in _crate_rs_files(crate_dir))
        for dep_name, line_no, section in deps:
            ident = dep_name.replace("-", "_")
            if re.search(rf"\b{re.escape(ident)}\b", crate_code):
                continue
            findings.append(
                {
                    "category": "unused-dependency",
                    "tier": 2,
                    "confidence": "medium",
                    "file": rel_manifest,
                    "line": line_no,
                    "source": "deadwood-heuristic",
                    "message": (
                        f"'{dep_name}' in [{section}] has no '{ident}' identifier reference in crate "
                        "(verify proc-macros, feature unification, and build scripts)"
                    ),
                }
            )
    return findings


def scan_suppressions_and_comments(
    root: Path,
    rs_files: list[str],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for rel in rs_files:
        text = read_text_safe(root / rel)
        for idx, line in enumerate(text.splitlines(), start=1):
            for match in SUPPRESSION_RE.finditer(line):
                raw_items = [item.strip() for item in match.group(1).split(",")]
                hit = [item for item in raw_items if item in SUPPRESSED_LINT_TOKENS]
                if hit:
                    findings.append(
                        {
                            "category": "suppressed-warning",
                            "tier": 2,
                            "confidence": "medium",
                            "file": rel,
                            "line": idx,
                            "source": "deadwood-heuristic",
                            "message": f"suppression attribute hides {', '.join(hit)}",
                        }
                    )
        findings.extend(
            find_commented_code_blocks(
                rel,
                text,
                doc_prefixes=("///", "//!"),
                code_re=RUST_COMMENT_CODE_RE,
            )
        )
    return findings


def scan_orphan_rs_files(
    root: Path,
    cargo_files: list[str],
    scope_files: Optional[Set[str]],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for rel_manifest in cargo_files:
        crate_dir = (root / rel_manifest).parent
        src_dir = crate_dir / "src"
        if not src_dir.is_dir():
            continue

        manifest_text = read_text_safe(root / rel_manifest)
        manifest_paths: Set[str] = set()
        for m in TOML_PATH_RE.finditer(manifest_text):
            manifest_paths.add((crate_dir / m.group(1)).resolve().as_posix())

        crate_rs = [p for p in sorted(src_dir.rglob("*.rs")) if p.is_file()]
        declared_mods: Set[str] = set()
        explicit_paths: Set[str] = set()

        for fpath in crate_rs:
            text = read_text_safe(fpath)
            for m in MOD_DECL_RE.finditer(text):
                declared_mods.add(m.group(1))
            for m in PATH_ATTR_RE.finditer(text):
                explicit_paths.add((fpath.parent / m.group(1)).resolve().as_posix())
            for m in INCLUDE_RE.finditer(text):
                explicit_paths.add((fpath.parent / m.group(1)).resolve().as_posix())

        for fpath in crate_rs:
            rel_in_src = fpath.relative_to(src_dir)
            rel_from_root = to_rel_posix(fpath, root)
            if scope_files is not None and rel_from_root not in scope_files:
                continue
            if fpath.name in {"main.rs", "lib.rs", "mod.rs", "build.rs"}:
                continue
            if len(rel_in_src.parts) >= 2 and rel_in_src.parts[0] == "bin":
                continue
            resolved_str = fpath.resolve().as_posix()
            if resolved_str in manifest_paths or resolved_str in explicit_paths:
                continue
            if fpath.stem in declared_mods:
                continue
            findings.append(
                {
                    "category": "orphan-file",
                    "tier": 2,
                    "confidence": "medium",
                    "file": rel_from_root,
                    "line": 1,
                    "source": "deadwood-heuristic",
                    "message": (
                        f"src file has no matching `mod {fpath.stem};` declaration in crate "
                        "(verify Cargo.toml targets and #[path] attributes)"
                    ),
                }
            )
    return findings


def scan_rust(
    root: Path,
    *,
    diff: bool = False,
    base: Optional[str] = None,
    no_cargo: bool = False,
) -> dict[str, Any]:
    errors: list[str] = []
    scope_files: Optional[Set[str]] = None
    scope_label = "full"
    if diff or base:
        scope_label = f"diff:{base}" if base else "diff:working-tree"
        scope_files, git_errs = git_changed_files(root, base=base)
        errors.extend(git_errs)

    cargo_files = find_files_named(root, ["Cargo.toml"])
    rs_files = walk_files(root, (".rs",), scope_files=scope_files)

    if not cargo_files and not rs_files:
        return {
            "tool": "scan_rust",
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
    used_machete = False

    if not no_cargo and cargo_files:
        cargo_roots = select_cargo_roots(root, cargo_files)
        cargo_bin = find_local_bin(root, "cargo")
        if cargo_bin:
            clippy_ok = run_cmd([cargo_bin, "clippy", "--version"], cwd=root, timeout=15)["ok"]
            tools_used.append("cargo-clippy" if clippy_ok else "cargo-check")
            if not clippy_ok:
                tools_missing.append("clippy")
            cargo_findings, cargo_errs = run_cargo_diagnostics(
                root, cargo_bin, clippy_ok, cargo_roots, scope_files
            )
            findings.extend(cargo_findings)
            errors.extend(cargo_errs)
        else:
            tools_missing.append("cargo")

        machete_bin = find_local_bin(root, "cargo-machete")
        if machete_bin:
            tools_used.append("cargo-machete")
            used_machete = True
            m_findings, m_errs = run_cargo_machete(root, machete_bin, cargo_roots, scope_files)
            findings.extend(m_findings)
            errors.extend(m_errs)
        else:
            tools_missing.append("cargo-machete")

    findings.extend(scan_suppressions_and_comments(root, rs_files))
    findings.extend(scan_orphan_rs_files(root, cargo_files, scope_files))
    findings.extend(scan_dead_cfg_features(root, cargo_files, scope_files))
    if not used_machete and cargo_files:
        findings.extend(scan_unused_cargo_deps_fallback(root, cargo_files, scope_files))

    findings.sort(key=lambda f: (f["tier"], f["file"], f["line"], f["category"]))
    status = "ok" if not errors else "partial"
    return {
        "tool": "scan_rust",
        "root": str(root),
        "scope": scope_label,
        "status": status,
        "tools_used": tools_used,
        "tools_missing": tools_missing,
        "findings": findings,
        "errors": errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only Rust dead-code scanner.")
    parser.add_argument("--root", default=".", help="Target repository root")
    parser.add_argument("--diff", action="store_true", help="Restrict findings to git changed files")
    parser.add_argument("--base", default=None, help="Git base ref (implies --diff)")
    parser.add_argument("--no-cargo", action="store_true", help="Skip cargo check/clippy/machete")
    args = parser.parse_args()

    try:
        root = resolve_root(args.root)
    except ValueError as exc:
        emit_json({"tool": "scan_rust", "status": "error", "errors": [str(exc)]}, exit_code=1)
        return

    emit_json(scan_rust(root, diff=args.diff, base=args.base, no_cargo=args.no_cargo))


if __name__ == "__main__":
    main()
