#!/usr/bin/env python3
"""Single-entry read-only orchestrator running inventory + matching deadwood scanners."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Optional

from _common import emit_json, resolve_root
from detect_tools import collect_inventory
from scan_dupes import scan_dupes
from scan_rust import scan_rust
from scan_ts import scan_ts


def run_audit(
    root: Path,
    *,
    scope: Optional[str] = None,
    base: Optional[str] = None,
    exclude_tests: bool = False,
    no_cargo: bool = False,
    no_ts_tools: bool = False,
    no_jscpd: bool = False,
) -> dict[str, Any]:
    inventory = collect_inventory(root, base=base)
    effective_scope = scope or ("diff" if base else inventory["recommended_scope"])
    use_diff = effective_scope == "diff"

    stack = inventory["stack"]
    scans: dict[str, Optional[dict[str, Any]]] = {
        "rust": None,
        "typescript": None,
        "duplication": None,
    }

    if stack["rust"]:
        scans["rust"] = scan_rust(root, diff=use_diff, base=base, no_cargo=no_cargo)
    if stack["typescript"]:
        scans["typescript"] = scan_ts(root, diff=use_diff, base=base, no_tools=no_ts_tools)
    if stack["rust"] or stack["typescript"]:
        scans["duplication"] = scan_dupes(
            root,
            diff=use_diff,
            base=base,
            no_jscpd=no_jscpd,
            exclude_tests=exclude_tests,
        )

    errors: list[str] = list(inventory.get("errors", []))
    tier_counts = {1: 0, 2: 0, 3: 0}
    for scan in scans.values():
        if not scan:
            continue
        errors.extend(scan.get("errors", []))
        for finding in scan.get("findings", []):
            tier = int(finding.get("tier") or 2)
            if tier in tier_counts:
                tier_counts[tier] += 1

    scope_label = f"diff:{base}" if (use_diff and base) else ("diff:working-tree" if use_diff else "full")
    status = "ok" if not errors else "partial"
    return {
        "tool": "run_audit",
        "root": str(root),
        "scope": scope_label,
        "status": status,
        "inventory": inventory,
        "scans": scans,
        "summary": {
            "tier1_count": tier_counts[1],
            "tier2_count": tier_counts[2],
            "tier3_count": tier_counts[3],
            "total_findings": sum(tier_counts.values()),
        },
        "errors": errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run deadwood inventory and all applicable read-only scanners in one shot."
    )
    parser.add_argument("--root", default=".", help="Target repository root")
    scope_group = parser.add_mutually_exclusive_group()
    scope_group.add_argument("--diff", action="store_true", help="Force diff scope")
    scope_group.add_argument("--full", action="store_true", help="Force full repository scope")
    parser.add_argument("--base", default=None, help="Git base ref (implies diff scope)")
    parser.add_argument("--exclude-tests", action="store_true", help="Omit test-only clone clusters")
    parser.add_argument("--no-cargo", action="store_true", help="Skip cargo check/clippy/machete")
    parser.add_argument("--no-ts-tools", action="store_true", help="Skip knip, fallow, and tsc")
    parser.add_argument("--no-jscpd", action="store_true", help="Force stdlib clone scanner")
    args = parser.parse_args()

    try:
        root = resolve_root(args.root)
    except ValueError as exc:
        emit_json({"tool": "run_audit", "status": "error", "errors": [str(exc)]}, exit_code=1)
        return

    explicit_scope: Optional[str] = "diff" if args.diff else ("full" if args.full else None)
    emit_json(
        run_audit(
            root,
            scope=explicit_scope,
            base=args.base,
            exclude_tests=args.exclude_tests,
            no_cargo=args.no_cargo,
            no_ts_tools=args.no_ts_tools,
            no_jscpd=args.no_jscpd,
        )
    )


if __name__ == "__main__":
    main()
