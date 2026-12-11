#!/usr/bin/env python3
"""Read-only stack, git scope, and local tool inventory for deadwood."""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any, Optional

from _common import (
    emit_json,
    find_files_named,
    find_local_bin,
    git_changed_files,
    git_info,
    read_text_safe,
    resolve_root,
    run_cmd,
    walk_files,
)

RUST_EXTS = (".rs",)
TS_EXTS = (".ts", ".tsx", ".mts", ".cts")


def inspect_rust_manifests(root: Path, cargo_files: list[str]) -> list[dict[str, Any]]:
    manifests: list[dict[str, Any]] = []
    for rel in cargo_files:
        path = root / rel
        text = read_text_safe(path)
        parent = path.parent
        manifests.append(
            {
                "path": rel,
                "is_workspace": bool(re.search(r"(?m)^\s*\[workspace\]", text)),
                "has_lib": (parent / "src" / "lib.rs").is_file()
                or bool(re.search(r"(?m)^\s*\[lib\]", text)),
                "has_bin": (parent / "src" / "main.rs").is_file()
                or (parent / "src" / "bin").is_dir()
                or bool(re.search(r"(?m)^\s*\[\[bin\]\]", text)),
                "publish_false": bool(re.search(r"(?m)^\s*publish\s*=\s*false\b", text)),
            }
        )
    return manifests


def detect_tools(root: Path) -> dict[str, Any]:
    cargo = find_local_bin(root, "cargo")
    clippy_ok = False
    if cargo:
        clippy_res = run_cmd([cargo, "clippy", "--version"], cwd=root, timeout=15)
        clippy_ok = clippy_res["ok"]

    return {
        "rust": {
            "cargo": cargo,
            "rustc": find_local_bin(root, "rustc"),
            "clippy": cargo if clippy_ok else None,
            "cargo_machete": find_local_bin(root, "cargo-machete"),
            "cargo_udeps": find_local_bin(root, "cargo-udeps"),
        },
        "typescript": {
            "node": find_local_bin(root, "node"),
            "tsc": find_local_bin(root, "tsc"),
            "knip": find_local_bin(root, "knip"),
            "fallow": find_local_bin(root, "fallow"),
        },
        "shared": {
            "jscpd": find_local_bin(root, "jscpd"),
            "rg": find_local_bin(root, "rg"),
        },
    }


def collect_inventory(root: Path, base: Optional[str] = None) -> dict[str, Any]:
    cargo_files = find_files_named(root, ["Cargo.toml"])
    package_files = find_files_named(root, ["package.json"])
    tsconfig_files = [
        rel
        for rel in walk_files(root, (".json",))
        if Path(rel).name == "tsconfig.json" or Path(rel).name.startswith("tsconfig.")
    ]

    rs_files = walk_files(root, RUST_EXTS)
    ts_files = walk_files(root, TS_EXTS)

    has_rust = bool(cargo_files or rs_files)
    has_ts = bool(tsconfig_files or ts_files)

    git = git_info(root)
    changed_errors: list[str] = []
    changed: set[str] = set()
    if git["is_git_repo"]:
        changed, changed_errors = git_changed_files(root, base=base)

    changed_rust = sorted(f for f in changed if Path(f).suffix.lower() in RUST_EXTS)
    changed_ts = sorted(f for f in changed if Path(f).suffix.lower() in TS_EXTS)

    tools = detect_tools(root)

    refs = ["references/duplication-hygiene.md", "references/report-template.md"]
    if has_rust:
        refs.insert(0, "references/rust.md")
    if has_ts:
        refs.insert(1 if has_rust else 0, "references/typescript.md")

    recommended_scope = "diff" if (base or changed_rust or changed_ts) else "full"

    return {
        "tool": "detect_tools",
        "root": str(root),
        "status": "ok" if not changed_errors else "partial",
        "stack": {
            "rust": has_rust,
            "typescript": has_ts,
            "monorepo": has_rust and has_ts,
            "rust_file_count": len(rs_files),
            "typescript_file_count": len(ts_files),
            "cargo_manifests": inspect_rust_manifests(root, cargo_files),
            "package_manifests": package_files,
            "tsconfig_files": tsconfig_files,
        },
        "git": git,
        "changed_files": {
            "base": base,
            "rust": changed_rust,
            "typescript": changed_ts,
            "total": len(changed),
        },
        "tools": tools,
        "recommended_scope": recommended_scope,
        "references_to_load": refs,
        "tier1_auto_clean_eligible": bool(git["is_git_repo"]),
        "errors": changed_errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Detect stack, git state, and local tools.")
    parser.add_argument("--root", default=".", help="Target repository root")
    parser.add_argument("--base", default=None, help="Optional git base ref for diff scope")
    args = parser.parse_args()

    try:
        root = resolve_root(args.root)
    except ValueError as exc:
        emit_json({"tool": "detect_tools", "status": "error", "errors": [str(exc)]}, exit_code=1)
        return

    emit_json(collect_inventory(root, base=args.base))


if __name__ == "__main__":
    main()
