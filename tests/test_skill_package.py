"""Integrity tests for the self-contained skills/deadwood package."""

from __future__ import annotations

import ast
import py_compile
import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = REPO_ROOT / "skills" / "deadwood"
SKILL_MD = SKILL_DIR / "SKILL.md"


class TestSkillPackage(unittest.TestCase):
    def test_skill_md_exists_and_has_valid_frontmatter(self) -> None:
        self.assertTrue(SKILL_MD.is_file(), "skills/deadwood/SKILL.md must exist")
        text = SKILL_MD.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertEqual(lines[0].strip(), "---", "SKILL.md must start with YAML frontmatter")
        try:
            end_idx = lines[1:].index("---") + 1
        except ValueError as exc:
            self.fail(f"SKILL.md frontmatter is not closed: {exc}")

        fm_block = "\n".join(lines[1:end_idx])
        self.assertRegex(fm_block, r"(?m)^name:\s*deadwood\s*$")
        self.assertRegex(fm_block, r"(?m)^description:\s*.+")
        self.assertIn("Rust", fm_block)
        self.assertIn("TypeScript", fm_block)

    def test_skill_md_stays_concise(self) -> None:
        line_count = len(SKILL_MD.read_text(encoding="utf-8").splitlines())
        self.assertLessEqual(
            line_count,
            200,
            f"SKILL.md should stay concise (<= 200 lines for progressive disclosure), got {line_count}",
        )

    def test_all_relative_links_and_scripts_resolve_inside_skill_dir(self) -> None:
        text = SKILL_MD.read_text(encoding="utf-8")
        md_links = re.findall(r"\[[^\]]+\]\((\./[^)]+)\)", text)
        self.assertGreaterEqual(len(md_links), 4, "SKILL.md should link its references")
        for rel in md_links:
            target = (SKILL_DIR / rel).resolve()
            self.assertTrue(target.is_file(), f"broken relative link in SKILL.md: {rel}")
            target.relative_to(SKILL_DIR.resolve())

        script_refs = re.findall(r"scripts/[A-Za-z0-9_.-]+\.py", text)
        self.assertGreaterEqual(len(script_refs), 5, "SKILL.md should reference run_audit and all four scripts")
        for rel in script_refs:
            target = (SKILL_DIR / rel).resolve()
            self.assertTrue(target.is_file(), f"missing referenced script: {rel}")

    def test_no_hardcoded_host_paths_in_skill_package(self) -> None:
        forbidden = re.compile(r"(/home/[A-Za-z0-9_.-]+|/Users/[A-Za-z0-9_.-]+|[A-Za-z]:\\Users\\)")
        for path in SKILL_DIR.rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            self.assertIsNone(
                forbidden.search(text),
                f"hardcoded host path found in {path.relative_to(REPO_ROOT)}",
            )

    def test_scripts_compile_use_only_stdlib_and_never_invoke_npx(self) -> None:
        stdlib = set(sys.stdlib_module_names)
        scripts_dir = SKILL_DIR / "scripts"
        py_files = sorted(scripts_dir.glob("*.py"))
        self.assertGreaterEqual(len(py_files), 6)
        allowed = stdlib | {p.stem for p in py_files}

        for script in py_files:
            py_compile.compile(str(script), doraise=True)
            src = script.read_text(encoding="utf-8")
            self.assertNotRegex(
                src,
                r'["\']npx["\']',
                f"{script.name} must never invoke npx to download packages",
            )
            tree = ast.parse(src, filename=str(script))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        self.assertIn(top, allowed, f"non-stdlib import '{top}' in {script.name}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0]
                    self.assertIn(top, allowed, f"non-stdlib import '{top}' in {script.name}")

    def test_logo_svgs_match_build_script_and_have_no_live_text(self) -> None:
        logo_dir = REPO_ROOT / "assets" / "logo"
        builder = logo_dir / "build_logo.py"
        self.assertTrue(builder.is_file(), "assets/logo/build_logo.py must exist")

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            proc = subprocess.run(
                [sys.executable, str(builder), str(out_dir)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            generated = sorted(p.name for p in out_dir.glob("*.svg"))
            self.assertGreaterEqual(len(generated), 15)
            for name in generated:
                committed = logo_dir / name
                self.assertTrue(committed.is_file(), f"missing committed logo file: {name}")
                expected_text = (out_dir / name).read_text(encoding="utf-8")
                actual_text = committed.read_text(encoding="utf-8")
                self.assertEqual(actual_text, expected_text, f"{name} is out of sync with build_logo.py")
                self.assertNotIn("<text", actual_text, f"{name} must not contain live <text>")
                ET.fromstring(actual_text)


if __name__ == "__main__":
    unittest.main()
