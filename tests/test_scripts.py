"""Unit and real-fixture integration tests for deadwood's read-only scripts."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "deadwood" / "scripts"


def run_script(
    name: str,
    args: list[str],
    *,
    env_extra: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / name), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(
            f"{name} did not emit valid JSON (exit {proc.returncode}).\n"
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
        ) from exc
    return proc.returncode, payload


def snapshot_tree(root: Path) -> dict[str, str]:
    snap: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if ".git" in path.parts or not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        snap[rel] = hashlib.sha1(path.read_bytes()).hexdigest()
    return snap


def write_files(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        fpath = root / rel
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(content, encoding="utf-8")


def init_git_repo(root: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=str(root), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Deadwood Test"], cwd=str(root), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(root), capture_output=True, check=True)
    subprocess.run(["git", "add", "."], cwd=str(root), capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=str(root), capture_output=True, check=True)


class TestDetectTools(unittest.TestCase):
    def test_detects_monorepo_ignores_build_dirs_and_recommends_diff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_files(
                root,
                {
                    "Cargo.toml": '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n',
                    "src/main.rs": "fn main() {}\n",
                    "web/package.json": '{"name": "web"}\n',
                    "web/tsconfig.json": '{"compilerOptions": {"strict": true}}\n',
                    "web/src/index.ts": "export const ok = 1;\n",
                    "target/ignored.rs": "fn nope() {}\n",
                    "node_modules/pkg/index.ts": "export const nope = 2;\n",
                },
            )
            init_git_repo(root)
            before = snapshot_tree(root)

            code, data = run_script("detect_tools.py", ["--root", str(root)])
            self.assertEqual(code, 0)
            self.assertEqual(data["status"], "ok")
            self.assertTrue(data["stack"]["rust"])
            self.assertTrue(data["stack"]["typescript"])
            self.assertTrue(data["stack"]["monorepo"])
            self.assertEqual(data["stack"]["rust_file_count"], 1)
            self.assertEqual(data["stack"]["typescript_file_count"], 1)
            self.assertEqual(data["recommended_scope"], "full")
            self.assertTrue(data["tier1_auto_clean_eligible"])
            self.assertIn("references/rust.md", data["references_to_load"])
            self.assertIn("references/typescript.md", data["references_to_load"])
            self.assertEqual(before, snapshot_tree(root))

            # Modify a TS file and verify recommended_scope switches to diff
            (root / "web/src/index.ts").write_text("export const ok = 2;\n", encoding="utf-8")
            code, data = run_script("detect_tools.py", ["--root", str(root)])
            self.assertEqual(code, 0)
            self.assertEqual(data["recommended_scope"], "diff")
            self.assertEqual(data["changed_files"]["typescript"], ["web/src/index.ts"])

    def test_rust_only_progressive_disclosure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_files(
                root,
                {
                    "Cargo.toml": '[package]\nname = "onlyrust"\nversion = "0.1.0"\nedition = "2021"\n',
                    "src/lib.rs": "pub fn add(a: i32, b: i32) -> i32 { a + b }\n",
                },
            )
            code, data = run_script("detect_tools.py", ["--root", str(root)])
            self.assertEqual(code, 0)
            self.assertTrue(data["stack"]["rust"])
            self.assertFalse(data["stack"]["typescript"])
            self.assertIn("references/rust.md", data["references_to_load"])
            self.assertNotIn("references/typescript.md", data["references_to_load"])
            self.assertFalse(data["tier1_auto_clean_eligible"])

    def test_invalid_root_returns_error(self) -> None:
        code, data = run_script("detect_tools.py", ["--root", "/nonexistent-deadwood-path-xyz"])
        self.assertEqual(code, 1)
        self.assertEqual(data["status"], "error")
        self.assertTrue(data["errors"])


class TestScanRust(unittest.TestCase):
    def test_heuristics_find_suppression_orphan_and_commented_code_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_files(
                root,
                {
                    "Cargo.toml": '[package]\nname = "sample"\nversion = "0.1.0"\nedition = "2021"\n',
                    "src/main.rs": (
                        "mod active;\n"
                        "#[allow(dead_code)]\n"
                        "fn kept_quiet() {}\n"
                        "fn main() {\n"
                        "    active::run();\n"
                        "    // let a = 1;\n"
                        "    // let b = 2;\n"
                        "    // if a < b {\n"
                        "    //     println!(\"{}\", a);\n"
                        "    //     return;\n"
                        "    // }\n"
                        "}\n"
                    ),
                    "src/active.rs": "pub fn run() {}\n",
                    "src/ghost.rs": "pub fn never_mounted() {}\n",
                    "target/fake.rs": "#[allow(dead_code)]\nfn ignored() {}\n",
                },
            )
            before = snapshot_tree(root)
            code, data = run_script("scan_rust.py", ["--root", str(root), "--no-cargo"])
            self.assertEqual(code, 0)
            self.assertEqual(data["status"], "ok")
            self.assertEqual(before, snapshot_tree(root), "scan_rust --no-cargo must not mutate files")

            categories = {(f["category"], f["file"]) for f in data["findings"]}
            self.assertIn(("suppressed-warning", "src/main.rs"), categories)
            self.assertIn(("orphan-file", "src/ghost.rs"), categories)
            self.assertIn(("commented-code", "src/main.rs"), categories)
            self.assertNotIn(("orphan-file", "src/active.rs"), categories)
            self.assertNotIn(("suppressed-warning", "target/fake.rs"), categories)

    @unittest.skipUnless(shutil.which("cargo"), "cargo not installed")
    def test_live_cargo_check_detects_tier1_and_tier2_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as cargo_target:
            root = Path(tmp)
            write_files(
                root,
                {
                    "Cargo.toml": '[package]\nname = "livecheck"\nversion = "0.1.0"\nedition = "2021"\n',
                    "Cargo.lock": (
                        "# This file is automatically @generated by Cargo.\n"
                        "version = 3\n\n"
                        "[[package]]\n"
                        'name = "livecheck"\n'
                        'version = "0.1.0"\n'
                    ),
                    "src/main.rs": (
                        "use std::collections::HashMap;\n"
                        "fn unused_helper() -> i32 { 42 }\n"
                        "fn main() {\n"
                        "    let untouched = 7;\n"
                        "}\n"
                    ),
                },
            )
            code, data = run_script(
                "scan_rust.py",
                ["--root", str(root)],
                env_extra={"CARGO_TARGET_DIR": cargo_target},
            )
            self.assertEqual(code, 0)
            self.assertIn(data["status"], ("ok", "partial"))

            by_cat = {f["category"]: f for f in data["findings"]}
            self.assertIn("unused_imports", by_cat)
            self.assertEqual(by_cat["unused_imports"]["tier"], 1)
            self.assertIn("unused_variables", by_cat)
            self.assertEqual(by_cat["unused_variables"]["tier"], 1)
            self.assertIn("guardrail", by_cat["unused_variables"])
            self.assertIn("dead_code", by_cat)
            self.assertEqual(by_cat["dead_code"]["tier"], 2)

    def test_diff_mode_filters_findings_to_changed_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_files(
                root,
                {
                    "Cargo.toml": '[package]\nname = "difftest"\nversion = "0.1.0"\nedition = "2021"\n',
                    "src/main.rs": "mod a;\nmod b;\nfn main() { a::x(); b::y(); }\n",
                    "src/a.rs": "#[allow(dead_code)]\npub fn x() {}\n",
                    "src/b.rs": "pub fn y() {}\n",
                },
            )
            init_git_repo(root)
            (root / "src/b.rs").write_text("#[allow(dead_code)]\npub fn y() {}\n", encoding="utf-8")

            code, data = run_script("scan_rust.py", ["--root", str(root), "--diff", "--no-cargo"])
            self.assertEqual(code, 0)
            files_flagged = {f["file"] for f in data["findings"]}
            self.assertEqual(files_flagged, {"src/b.rs"})


class TestScanTs(unittest.TestCase):
    def test_detects_orphan_suppressions_and_commented_code_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_files(
                root,
                {
                    "package.json": '{"name": "ts-demo", "main": "src/index.ts"}\n',
                    "tsconfig.json": '{"compilerOptions": {"strict": true}}\n',
                    "src/index.ts": 'import { greet } from "./used.js";\nconsole.log(greet());\n',
                    "src/used.ts": (
                        "// @ts-ignore\n"
                        "export function greet(): string {\n"
                        "  // eslint-disable-next-line @typescript-eslint/no-unused-vars\n"
                        "  const x = 1;\n"
                        "  // const old1 = 1;\n"
                        "  // const old2 = 2;\n"
                        "  // if (old1 < old2) {\n"
                        "  //   return 'old';\n"
                        "  // }\n"
                        "  // export const dead = true;\n"
                        "  return 'hi';\n"
                        "}\n"
                    ),
                    "src/orphan.ts": "export const forgotten = 123;\n",
                    "src/feature.test.ts": "export const testOnly = true;\n",
                    "node_modules/lib/src/bad.ts": "// @ts-ignore\nexport const x = 1;\n",
                },
            )
            before = snapshot_tree(root)
            code, data = run_script("scan_ts.py", ["--root", str(root), "--no-tools"])
            self.assertEqual(code, 0)
            self.assertEqual(data["status"], "ok")
            self.assertEqual(before, snapshot_tree(root), "scan_ts must be strictly read-only")

            pairs = {(f["category"], f["file"]) for f in data["findings"]}
            self.assertIn(("orphan-file", "src/orphan.ts"), pairs)
            self.assertNotIn(("orphan-file", "src/used.ts"), pairs)
            self.assertNotIn(("orphan-file", "src/index.ts"), pairs)
            self.assertNotIn(("orphan-file", "src/feature.test.ts"), pairs)
            self.assertIn(("suppressed-warning", "src/used.ts"), pairs)
            self.assertIn(("commented-code", "src/used.ts"), pairs)
            self.assertNotIn(("suppressed-warning", "node_modules/lib/src/bad.ts"), pairs)


class TestScanDupes(unittest.TestCase):
    def test_detects_exact_ts_clones_renamed_rust_clones_and_cross_language_contracts(self) -> None:
        ts_block = (
            "export function normalizeInvoice(items: { amount: number; tax: number }[]): number {\n"
            "  let subtotal = 0;\n"
            "  let totalTax = 0;\n"
            "  for (const item of items) {\n"
            "    if (item.amount <= 0) {\n"
            "      continue;\n"
            "    }\n"
            "    subtotal += item.amount;\n"
            "    totalTax += item.amount * item.tax;\n"
            "  }\n"
            "  return Math.round((subtotal + totalTax) * 100) / 100;\n"
            "}\n"
        )
        rust_a = (
            "pub struct InvoiceSummary {\n"
            "    pub invoice_id: String,\n"
            "    pub total_cents: i64,\n"
            "    pub currency_code: String,\n"
            "}\n\n"
            "pub fn compute_alpha(values: &[i64], limit: i64) -> i64 {\n"
            "    let mut acc = 0;\n"
            "    let mut seen = 0;\n"
            "    for v in values {\n"
            "        if *v <= 0 {\n"
            "            continue;\n"
            "        }\n"
            "        acc += *v * 2;\n"
            "        seen += 1;\n"
            "        if seen >= limit {\n"
            "            break;\n"
            "        }\n"
            "    }\n"
            "    acc + seen\n"
            "}\n"
        )
        rust_b = (
            "pub fn compute_beta(entries: &[i64], cap: i64) -> i64 {\n"
            "    let mut total = 0;\n"
            "    let mut count = 0;\n"
            "    for item in entries {\n"
            "        if *item <= 0 {\n"
            "            continue;\n"
            "        }\n"
            "        total += *item * 5;\n"
            "        count += 1;\n"
            "        if count >= cap {\n"
            "            break;\n"
            "        }\n"
            "    }\n"
            "    total + count\n"
            "}\n"
        )
        ts_contract = (
            "export interface InvoiceSummary {\n"
            "  invoiceId: string;\n"
            "  totalCents: number;\n"
            "  discountApplied: boolean;\n"
            "}\n"
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_files(
                root,
                {
                    "src/a.rs": rust_a,
                    "src/b.rs": rust_b,
                    "web/src/billingA.ts": ts_block,
                    "web/src/billingB.ts": ts_block,
                    "web/src/contracts.ts": ts_contract,
                    "target/copy.rs": rust_a,
                },
            )
            before = snapshot_tree(root)
            code, data = run_script("scan_dupes.py", ["--root", str(root), "--no-jscpd"])
            self.assertEqual(code, 0)
            self.assertEqual(data["status"], "ok")
            self.assertEqual(before, snapshot_tree(root), "scan_dupes must be strictly read-only")

            dupes = [f for f in data["findings"] if f["category"] == "duplication"]
            ts_dupe = [
                f for f in dupes
                if {f["file"], f["duplicate_file"]} == {"web/src/billingA.ts", "web/src/billingB.ts"}
            ]
            self.assertTrue(ts_dupe, f"expected exact TS clone, got {dupes}")
            self.assertEqual(ts_dupe[0]["clone_type"], "type-1-exact")

            rs_dupe = [
                f for f in dupes
                if {f["file"], f["duplicate_file"]} == {"src/a.rs", "src/b.rs"}
            ]
            self.assertTrue(rs_dupe, f"expected Type 2 renamed Rust clone, got {dupes}")
            self.assertEqual(rs_dupe[0]["clone_type"], "type-2-renamed")

            # Ignored target/ file must not appear
            for f in dupes:
                self.assertNotIn("target/copy.rs", (f["file"], f["duplicate_file"]))

            contracts = [f for f in data["findings"] if f["category"] == "cross-language-contract"]
            self.assertEqual(len(contracts), 1)
            self.assertEqual(contracts[0]["symbol"], "InvoiceSummary")
            self.assertIn("field drift detected", contracts[0]["message"])
            self.assertIn("currencycode", contracts[0]["message"])
            self.assertIn("discountapplied", contracts[0]["message"])

    def test_diff_mode_keeps_only_clusters_touching_changed_files(self) -> None:
        block = "\n".join(
            [
                "export function calc(xs: number[]): number {",
                "  let sum = 0;",
                "  let count = 0;",
                "  for (const x of xs) {",
                "    if (x > 0) {",
                "      sum += x * 3;",
                "      count += 1;",
                "    }",
                "  }",
                "  return count === 0 ? 0 : sum / count;",
                "}",
            ]
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_files(
                root,
                {
                    "src/a.ts": block + "\n",
                    "src/b.ts": block + "\n",
                    "src/c.ts": "export const untouched = 1;\n",
                },
            )
            init_git_repo(root)
            (root / "src/c.ts").write_text("export const untouched = 2;\n", encoding="utf-8")

            code, data = run_script("scan_dupes.py", ["--root", str(root), "--diff", "--no-jscpd"])
            self.assertEqual(code, 0)
            self.assertEqual(data["findings"], [])

    def test_same_file_clones_never_self_overlap_or_emit_subspans(self) -> None:
        repeated = (
            "export function handleA(xs: number[]): number {\n"
            "  let total = 0;\n"
            "  let count = 0;\n"
            "  for (const x of xs) {\n"
            "    if (x > 0) {\n"
            "      total += x * 2;\n"
            "      count += 1;\n"
            "    }\n"
            "  }\n"
            "  return count === 0 ? 0 : total / count;\n"
            "}\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_files(
                root,
                {
                    "src/repeat.ts": repeated + "\n" + repeated.replace("handleA", "handleB") + "\n" + repeated.replace("handleA", "handleC"),
                },
            )
            code, data = run_script("scan_dupes.py", ["--root", str(root), "--no-jscpd"])
            self.assertEqual(code, 0)
            dupes = data["findings"]
            self.assertTrue(dupes)
            for f in dupes:
                self.assertEqual(f["file"], f["duplicate_file"])
                self.assertLess(f["end_line"], f["duplicate_line"], f"overlapping same-file clone: {f}")


if __name__ == "__main__":
    unittest.main()
