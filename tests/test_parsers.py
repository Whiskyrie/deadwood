"""Unit tests for external static-tool output parsers (knip, fallow, tsc, jscpd, cargo, cargo-machete)."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "deadwood" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import scan_dupes  # noqa: E402
import scan_rust  # noqa: E402
import scan_ts  # noqa: E402


class TestExternalToolParsers(unittest.TestCase):
    def test_parse_knip_json_extracts_files_deps_exports_and_types(self) -> None:
        sample = json.dumps(
            {
                "files": ["src/orphan.ts", "src/unused.ts"],
                "issues": [
                    {
                        "file": "package.json",
                        "dependencies": [{"name": "lodash", "line": 12}],
                        "devDependencies": ["rimraf"],
                    },
                    {
                        "file": "src/helpers.ts",
                        "exports": [{"name": "oldFormat", "line": 44}],
                        "types": [{"name": "LegacyPayload", "line": 9}],
                        "enumMembers": {"Status.Deprecated": {"name": "Deprecated", "line": 3}},
                    },
                ],
            }
        )
        findings, errs, ok = scan_ts.parse_knip_json(sample)
        self.assertTrue(ok)
        self.assertEqual(errs, [])
        cats = {(f["category"], f["file"], f["line"]) for f in findings}
        self.assertIn(("orphan-file", "src/orphan.ts", 1), cats)
        self.assertIn(("unused-dependency", "package.json", 12), cats)
        self.assertIn(("unused-dev-dependency", "package.json", 1), cats)
        self.assertIn(("unused-export", "src/helpers.ts", 44), cats)
        self.assertIn(("unused-type", "src/helpers.ts", 9), cats)
        self.assertIn(("unused-enum-member", "src/helpers.ts", 3), cats)

        # Scope filtering keeps only matching files
        scoped, _, _ = scan_ts.parse_knip_json(sample, scope_files={"src/helpers.ts"})
        self.assertEqual({f["file"] for f in scoped}, {"src/helpers.ts"})

    def test_parse_fallow_json_extracts_dead_code_fields(self) -> None:
        sample = json.dumps(
            {
                "unused_files": ["src/dead.ts", {"path": "src/old.tsx"}],
                "unused_exports": [{"path": "src/api.ts", "name": "fetchLegacy", "line": 27}],
                "unused_types": [{"file": "src/types.ts", "name": "UnusedDto", "line": 5}],
                "unused_dependencies": [{"file": "package.json", "dependency": "moment", "line": 18}],
            }
        )
        findings, errs, ok = scan_ts.parse_fallow_json(sample)
        self.assertTrue(ok)
        self.assertEqual(errs, [])
        cats = {(f["category"], f["file"], f["line"]) for f in findings}
        self.assertIn(("orphan-file", "src/dead.ts", 1), cats)
        self.assertIn(("orphan-file", "src/old.tsx", 1), cats)
        self.assertIn(("unused-export", "src/api.ts", 27), cats)
        self.assertIn(("unused-type", "src/types.ts", 5), cats)
        self.assertIn(("unused-dependency", "package.json", 18), cats)

    def test_parse_tsc_output_extracts_unused_and_unreachable_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = "\n".join(
                [
                    "src/app.ts(4,10): error TS6133: 'unusedVar' is declared but its value is never read.",
                    "src/app.ts(1,1): error TS6192: All imports in import declaration are unused.",
                    "src/types.ts(8,6): error TS6196: 'Ghost' is declared but never used.",
                    "src/app.ts(19,3): error TS7027: Unreachable code detected.",
                    "src/app.ts(22,5): error TS2322: Type 'string' is not assignable to type 'number'.",
                ]
            )
            findings = scan_ts.parse_tsc_output(output, root)
            by_code = {(f["category"], f["tier"], f["file"], f["line"]) for f in findings}
            self.assertIn(("unused-symbol", 1, "src/app.ts", 4), by_code)
            self.assertIn(("unused-imports", 1, "src/app.ts", 1), by_code)
            self.assertIn(("unused-type", 2, "src/types.ts", 8), by_code)
            self.assertIn(("unreachable-code", 1, "src/app.ts", 19), by_code)
            # Non-dead-code type error TS2322 must be ignored
            self.assertEqual(len(findings), 4)

    @unittest.skipUnless(shutil.which("tsc"), "tsc not installed")
    def test_live_tsc_detects_unused_locals_and_imports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tsconfig.json").write_text(
                json.dumps(
                    {
                        "compilerOptions": {
                            "target": "ES2020",
                            "module": "ESNext",
                            "strict": True,
                            "noUnusedLocals": True,
                            "noUnusedParameters": True,
                            "allowUnreachableCode": False,
                        }
                    }
                ),
                encoding="utf-8",
            )
            (root / "src").mkdir()
            (root / "src/helper.ts").write_text("export const used = 1;\n", encoding="utf-8")
            (root / "src/main.ts").write_text(
                'import { used } from "./helper";\n'
                "export function run(): number {\n"
                "  const deadLocal = 99;\n"
                "  return 1;\n"
                "}\n",
                encoding="utf-8",
            )
            data = scan_ts.scan_ts(root)
            self.assertIn("tsc", data["tools_used"])
            cats = {f["category"] for f in data["findings"] if f["source"] == "tsc"}
            self.assertTrue(cats & {"unused-imports", "unused-symbol"})

    def test_parse_jscpd_json_clusters_three_way_clones(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = json.dumps(
                {
                    "duplicates": [
                        {
                            "lines": 12,
                            "firstFile": {"name": str(root / "src/a.ts"), "startLoc": {"line": 1}, "endLoc": {"line": 12}},
                            "secondFile": {"name": str(root / "src/b.ts"), "startLoc": {"line": 5}, "endLoc": {"line": 16}},
                        },
                        {
                            "lines": 12,
                            "firstFile": {"name": str(root / "src/b.ts"), "startLoc": {"line": 5}, "endLoc": {"line": 16}},
                            "secondFile": {"name": str(root / "src/c.ts"), "startLoc": {"line": 2}, "endLoc": {"line": 13}},
                        },
                    ]
                }
            )
            findings, errs, ok = scan_dupes.parse_jscpd_json(report, root)
            self.assertTrue(ok)
            self.assertEqual(errs, [])
            self.assertEqual(len(findings), 1)
            self.assertEqual(findings[0]["occurrences"], 3)
            self.assertEqual(
                [loc["file"] for loc in findings[0]["locations"]],
                ["src/a.ts", "src/b.ts", "src/c.ts"],
            )

    def test_parse_cargo_machete_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stdout = (
                "cargo-machete found the following unused dependencies in your project:\n"
                "my-crate -- ./Cargo.toml:\n"
                "        regex\n"
                "        chrono\n"
                "sub-crate -- crates/sub/Cargo.toml:\n"
                "        uuid\n"
            )
            findings = scan_rust.parse_cargo_machete_output(stdout, root, root)
            self.assertEqual(len(findings), 3)
            pairs = [(f["file"], f["message"]) for f in findings]
            self.assertTrue(any(f == "Cargo.toml" and "'regex'" in m for f, m in pairs))
            self.assertTrue(any(f == "Cargo.toml" and "'chrono'" in m for f, m in pairs))
            self.assertTrue(any(f == "crates/sub/Cargo.toml" and "'uuid'" in m for f, m in pairs))

    def test_parse_cargo_messages_handles_warnings_and_counts_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lines = "\n".join(
                [
                    json.dumps(
                        {
                            "reason": "compiler-message",
                            "message": {
                                "level": "warning",
                                "message": "unused import: `std::io`",
                                "code": {"code": "unused_imports"},
                                "spans": [{"file_name": "src/lib.rs", "line_start": 2, "is_primary": True}],
                            },
                        }
                    ),
                    json.dumps(
                        {
                            "reason": "compiler-message",
                            "message": {
                                "level": "error",
                                "message": "mismatched types",
                                "code": {"code": "E0308"},
                                "spans": [{"file_name": "src/lib.rs", "line_start": 10, "is_primary": True}],
                            },
                        }
                    ),
                ]
            )
            findings, err_count = scan_rust.parse_cargo_messages(lines, root, root, "clippy", None)
            self.assertEqual(err_count, 1)
            self.assertEqual(len(findings), 1)
            self.assertEqual(findings[0]["category"], "unused_imports")
            self.assertEqual(findings[0]["tier"], 1)


if __name__ == "__main__":
    unittest.main()
