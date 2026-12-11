"""Shared read-only utilities for deadwood scanner scripts (Python 3 stdlib only)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence, Set

IGNORED_DIRS: Set[str] = {
    ".git",
    "target",
    "node_modules",
    "dist",
    "build",
    "out",
    ".next",
    ".nuxt",
    ".svelte-kit",
    ".astro",
    ".turbo",
    ".cache",
    "coverage",
    "vendor",
    "__pycache__",
    ".venv",
    "venv",
    ".mypy_cache",
    ".pytest_cache",
}


def resolve_root(raw_root: str) -> Path:
    root = Path(raw_root).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"target root does not exist or is not a directory: {raw_root}")
    return root


def is_ignored_rel(rel_posix: str) -> bool:
    parts = Path(rel_posix).parts
    return any(part in IGNORED_DIRS for part in parts)


def to_rel_posix(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def read_text_safe(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def run_cmd(
    cmd: Sequence[str],
    cwd: Path,
    timeout: int = 120,
) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            list(cmd),
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return {
            "ok": proc.returncode == 0,
            "exit_code": proc.returncode,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
            "timed_out": False,
        }
    except FileNotFoundError:
        return {
            "ok": False,
            "exit_code": None,
            "stdout": "",
            "stderr": f"command not found: {cmd[0]}",
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "exit_code": None,
            "stdout": exc.stdout if isinstance(exc.stdout, str) else "",
            "stderr": f"command timed out after {timeout}s",
            "timed_out": True,
        }


def find_local_bin(root: Path, name: str) -> Optional[str]:
    """Find a locally installed tool without downloading anything."""
    candidates = [root / "node_modules" / ".bin" / name]
    if os.name == "nt":
        candidates.insert(0, root / "node_modules" / ".bin" / f"{name}.cmd")
    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return shutil.which(name)


def git_info(root: Path) -> dict[str, Any]:
    inside = run_cmd(["git", "rev-parse", "--is-inside-work-tree"], cwd=root, timeout=10)
    if not inside["ok"] or inside["stdout"].strip() != "true":
        return {
            "is_git_repo": False,
            "branch": None,
            "head": None,
            "is_dirty": False,
            "dirty_files": [],
        }

    branch_res = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=root, timeout=10)
    head_res = run_cmd(["git", "rev-parse", "--short", "HEAD"], cwd=root, timeout=10)
    status_res = run_cmd(["git", "status", "--porcelain"], cwd=root, timeout=15)

    dirty_files: list[str] = []
    if status_res["ok"]:
        for raw_line in status_res["stdout"].splitlines():
            if len(raw_line) < 4:
                continue
            entry = raw_line[3:].strip()
            if " -> " in entry:
                entry = entry.split(" -> ", 1)[1].strip()
            entry = entry.strip('"')
            if entry and not is_ignored_rel(entry):
                dirty_files.append(entry)

    return {
        "is_git_repo": True,
        "branch": branch_res["stdout"].strip() if branch_res["ok"] else None,
        "head": head_res["stdout"].strip() if head_res["ok"] else None,
        "is_dirty": bool(dirty_files),
        "dirty_files": sorted(set(dirty_files)),
    }


def git_changed_files(root: Path, base: Optional[str] = None) -> tuple[Set[str], list[str]]:
    """Return changed relative POSIX paths (working tree and optionally against base)."""
    errors: list[str] = []
    info = git_info(root)
    if not info["is_git_repo"]:
        return set(), ["target root is not a git repository; --diff cannot be computed"]

    changed: Set[str] = set()
    cmds: list[list[str]] = [
        ["git", "diff", "--name-only", "--diff-filter=ACMR"],
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        ["git", "ls-files", "--others", "--exclude-standard"],
    ]
    if base:
        cmds.insert(0, ["git", "diff", "--name-only", "--diff-filter=ACMR", f"{base}...HEAD"])

    for cmd in cmds:
        res = run_cmd(cmd, cwd=root, timeout=20)
        if not res["ok"]:
            if base and f"{base}...HEAD" in cmd:
                errors.append(f"git diff against base '{base}' failed: {res['stderr'].strip()}")
            continue
        for line in res["stdout"].splitlines():
            rel = line.strip().strip('"')
            if rel and not is_ignored_rel(rel) and (root / rel).is_file():
                changed.add(Path(rel).as_posix())

    return changed, errors


def walk_files(
    root: Path,
    extensions: Iterable[str],
    scope_files: Optional[Set[str]] = None,
) -> list[str]:
    ext_set = {e.lower() for e in extensions}
    results: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)
        base = Path(dirpath)
        for fname in sorted(filenames):
            fpath = base / fname
            if fpath.suffix.lower() not in ext_set:
                continue
            rel = fpath.relative_to(root).as_posix()
            if scope_files is not None and rel not in scope_files:
                continue
            results.append(rel)
    return results


def find_files_named(root: Path, names: Iterable[str]) -> list[str]:
    name_set = set(names)
    results: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)
        base = Path(dirpath)
        for fname in sorted(filenames):
            if fname in name_set:
                results.append((base / fname).relative_to(root).as_posix())
    return results


def find_commented_code_blocks(
    rel_path: str,
    text: str,
    *,
    doc_prefixes: tuple[str, ...],
    code_re: re.Pattern[str],
    min_lines: int = 6,
) -> list[dict[str, Any]]:
    """Detect contiguous // commented-out code blocks while skipping doc comments."""
    findings: list[dict[str, Any]] = []
    lines = text.splitlines()
    block_start: Optional[int] = None
    block_lines: list[str] = []

    def flush(end_line: int) -> None:
        nonlocal block_start, block_lines
        if block_start is not None and len(block_lines) >= min_lines:
            code_hits = sum(1 for ln in block_lines if code_re.search(ln))
            if code_hits >= max(3, min_lines // 2):
                findings.append(
                    {
                        "category": "commented-code",
                        "tier": 2,
                        "confidence": "medium",
                        "file": rel_path,
                        "line": block_start,
                        "end_line": end_line,
                        "source": "deadwood-heuristic",
                        "message": (
                            f"{len(block_lines)}-line commented-out code block "
                            f"({code_hits} code-like lines)"
                        ),
                    }
                )
        block_start = None
        block_lines = []

    for idx, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        is_comment = stripped.startswith("//") and not any(
            stripped.startswith(dp) for dp in doc_prefixes
        )
        if is_comment:
            body = stripped[2:].strip()
            if block_start is None:
                block_start = idx
            if body:
                block_lines.append(body)
        else:
            flush(idx - 1)
    flush(len(lines))
    return findings


def emit_json(payload: dict[str, Any], exit_code: int = 0) -> None:
    json.dump(payload, sys.stdout, indent=2, sort_keys=False)
    sys.stdout.write("\n")
    sys.exit(exit_code)
