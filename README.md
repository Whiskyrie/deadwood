<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo/deadwood-horizontal-color-on-dark.svg">
    <img src="assets/logo/deadwood-horizontal-color.svg" alt="deadwood" width="420">
  </picture>
</p>

# deadwood

A portable agent skill that refactors away dead code, code duplication, and structural clutter in **Rust** and **TypeScript** repositories (including Rust + TypeScript monorepos).

`deadwood` pairs a lean `SKILL.md` with modular language references and read-only Python 3 stdlib scripts that collect deterministic evidence without hidden downloads or model API calls. It runs in **refactor mode**: every high-confidence finding (Tier 1, 2 and 3) is applied in small batches, each verified by the project's build and tests and reverted on failure, and the report gives the net line delta. Only ambiguous findings (medium confidence, published library APIs, dynamic entrypoints) wait for approval. LLM prompts, templates and other large string literals are not treated as bloat. Ask for "report only" to get a read-only audit.

Logo usage rules: [assets/logo/GUIDELINES.md](assets/logo/GUIDELINES.md).

## Install

### Via `skills.sh` (recommended)

```sh
npx skills add Whiskyrie/deadwood
```

### Manual install (any harness)

Clone the repository and copy or symlink `skills/deadwood` into your agent's skills directory:

| Harness | Skill directory |
|---|---|
| Antigravity (global) | `~/.gemini/config/skills/deadwood` |
| Antigravity / Open Skills (project) | `.agents/skills/deadwood` |
| Claude Code | `.claude/skills/deadwood` |
| Hermes | `.hermes/skills/deadwood` (then `hermes skills trust`) |

## What it reviews

- **Rust:** compiler and Clippy dead/redundant diagnostics, `pub` leaking dead code in binary/internal crates, `#[allow(dead_code)]` suppressions, orphan `.rs` modules, undeclared `#[cfg(feature = "...")]` gates, unused `Cargo.toml` dependencies (`cargo-machete` when installed, or built-in reference pre-screen), and commented-out code blocks.
- **TypeScript:** reachability and orphan files (`knip`/`fallow` when installed, or built-in relative + `tsconfig.json` `paths`/`baseUrl` import graph fallback), unused exports/types/dependencies, `tsc` unused diagnostics, `@ts-ignore`/`eslint-disable` suppressions hiding dead code, and commented-out blocks.
- **Duplication & hygiene:** Type 1 (exact) and Type 2 (renamed) clones clustered across 2+ locations via `jscpd` or the built-in token-normalized scanner (with `in_test` tagging and `--exclude-tests`), cross-language Rust ↔ TypeScript contract drift in monorepos, single-use abstractions, and AI-generated clutter.
- **Non-goals:** formatting (`rustfmt`, `prettier`), cosmetic lint nits, security/OWASP audits, and micro-performance tuning.

## The five stages

| # | Stage | What happens |
|---|---|---|
| 1 | Scope & inventory | `scripts/run_audit.py` detects Rust/TS stack, Git state, `--diff` vs `--full` scope, and locally installed tools; loads only matching `references/*.md` |
| 2 | Deterministic collection | Runs only the matching read-only scanners (`scan_rust.py`, `scan_ts.py`, `scan_dupes.py`) and returns one consolidated JSON payload without downloading packages |
| 3 | Semantic verification | Filters false positives (library `pub` APIs, proc-macros, FFI/WASM/Tauri, `#[cfg]`, dynamic imports, framework entrypoints) and checks semantic clones/abstractions |
| 4 | Refactor | Applies high-confidence Tier 1 → 2 → 3 cuts in batches; runs build/tests after each batch and reverts a failing batch |
| 5 | Report | Net line delta, applied/reverted batches with verification, and an "Ask first" list for ambiguous findings |

## Example report

```markdown
# deadwood report

- **Scope:** `diff (main)` · **Stack:** Rust + TypeScript · **Mode:** refactor
- **Net change:** `-142 / +18 lines`

## 1. Applied (verified)

| Batch | IDs | Change | Lines | Verification |
|---|---|---|---|---|
| 1 | `DW-01`, `DW-02` | Removed dead `#[cfg(feature = "legacy_export")]` branch and orphan `web/src/legacyBanner.tsx` | -96 / +0 | `cargo test` (exit 0), `tsc --noEmit` (exit 0) |
| 2 | `DW-03` | Extracted shared `normalizeInvoice` from two 29-line clones | -46 / +18 | `tsc --noEmit` (exit 0), `npm test` (exit 0) |

## 2. Reverted

None.

## 3. Ask first

| ID | Category | Confidence | Location | Why it needs you | Proposed action | Est. lines |
|---|---|---|---|---|---|---|
| `DW-04` | cross-language-contract | medium | `src/billing.rs:18`, `web/src/types.ts:9` | Pick a source of truth for `InvoiceSummary` | Generate TS types with `ts-rs` | -12 |
```

## Helper scripts

All scripts live in `skills/deadwood/scripts/`, use only the Python 3 standard library, and are read-only:

```sh
# Recommended single-entry audit (auto-detects stack and diff/full scope)
python3 skills/deadwood/scripts/run_audit.py --root . --exclude-tests

# Individual targeted scripts
python3 skills/deadwood/scripts/detect_tools.py --root .
python3 skills/deadwood/scripts/scan_rust.py --root . --diff
python3 skills/deadwood/scripts/scan_ts.py --root . --diff
python3 skills/deadwood/scripts/scan_dupes.py --root . --diff --exclude-tests
```

## Using with `cister`

If a repository uses [cister](https://github.com/Whiskyrie/cister) for staged changes, run `deadwood` in `--diff` mode near the end of Stage 4 (`implement`) before `cister verify`:

1. Finish implementing the tasks in `tasks.md`.
2. Ask your agent to run a `deadwood` diff review (`--diff`).
3. Approve any Tier 2/3 cleanups you want included in the change.
4. Run `cister verify` so the recorded fingerprint matches the cleaned code, then archive.

## Testing

```sh
python3 -m unittest discover -s tests -v
```

CI runs the full suite with Python 3, Rust (`cargo` + `clippy`), and Node/TypeScript (`tsc`).

## Stated limits

- **Advisory gate:** a skill is instruction text, not a harness hook. Nothing technical prevents an agent from editing Tier 2 or Tier 3 items without waiting for human approval if it ignores `SKILL.md`.
- **False positives cannot be zero:** reflection, dynamic `import()`, procedural macros, FFI/WASM/Tauri bindings, build scripts, and public library APIs consumed outside the repository can look unused locally.
- **Lexical clone fallback:** when `jscpd` is not installed, `scan_dupes.py` uses a token-normalized sliding window over logical lines. It catches exact and renamed clones, while purely semantic duplication still relies on the agent's reading.
- **Optional static tools:** `deadwood` never downloads tools silently. Deeper static coverage requires locally installed binaries (`cargo`, `clippy`, `cargo-machete`, `tsc`, `knip` or `fallow`, `jscpd`).
- **Build directory side effect:** running `cargo check` / `cargo clippy` populates Cargo's target directory (`target/` or `CARGO_TARGET_DIR`) and executes build scripts/proc-macros in the scanned Rust project.

## Design

See [docs/design.md](docs/design.md) for the full architecture, non-functional assumptions, and decision log.

## Licence

MIT. See [LICENSE](LICENSE).
