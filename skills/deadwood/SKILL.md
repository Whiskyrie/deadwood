---
name: deadwood
description: >-
  Use when refactoring to shrink a codebase: removing dead code, unused exports
  or dependencies, code duplication, single-use abstractions, suppressed
  dead-code warnings, or AI-generated clutter in Rust, TypeScript, or Rust +
  TypeScript repositories. Applies verified cuts and reports the line delta.
---

# deadwood

A five-stage **refactor** that deletes dead code, collapses duplication, and
removes structural clutter in **Rust** and **TypeScript** repositories. The goal
is fewer lines of code with identical behavior. Finding problems is only the
means: the deliverable is a smaller, still-green codebase plus its line delta.

It operates in **refactor mode** by default: every confirmed `high`-confidence
finding (Tier 1, 2 and 3) is applied in small batches, each verified by the
project's build and tests and reverted if it fails. Only findings that need
human domain knowledge (see Stage 4 "Ask first") wait for approval.

If the user asks for an audit only ("review only", "do not edit", "report
only"), skip Stage 4 and make zero edits.

## What is not bloat

Measure and cut logic, not content. Do not shorten, split, or "deduplicate"
LLM prompts, templates, fixtures, SQL, copy text, or other large string
literals: their length is the product, not clutter. Exclude them from the line
count you attribute to "code size" and say so in the report when they dominate
a file. Moving a prompt to a separate file is in scope only if the user asks.

## Non-goals

Do not report or fix formatting (`rustfmt`, `prettier`), cosmetic lint nits,
security/OWASP vulnerabilities, or micro-performance tweaks unless they directly
involve dead or duplicated code.

## Stage 1 & 2: Inventory and deterministic collection

Run the single-entry read-only orchestrator from this skill's directory against
the target repository root:

```sh
python3 scripts/run_audit.py --root <target-root>
```

Common flags:

- `--diff` / `--full` — override automatic scope selection (defaults to `diff`
  when changed Rust/TS files or `--base` are present, otherwise `full`).
- `--base <git-ref>` — diff against a branch/commit for PR reviews.
- `--exclude-tests` — omit test-only duplication clusters when focusing on
  production code.

For targeted single-domain runs, the underlying read-only scripts remain
callable directly: `scripts/detect_tools.py`, `scripts/scan_rust.py`,
`scripts/scan_ts.py`, and `scripts/scan_dupes.py`.

1. Load only the references matching `inventory.references_to_load`:
   - Rust present: read [references/rust.md](./references/rust.md).
   - TypeScript present: read [references/typescript.md](./references/typescript.md).
   - Always read [references/duplication-hygiene.md](./references/duplication-hygiene.md)
     and [references/report-template.md](./references/report-template.md).
2. Note any missing optional tools (`cargo-machete`, `knip`, `fallow`, `jscpd`)
   so the report states its coverage honestly.

If Python 3 is unavailable, run the equivalent shell checks listed in the
language references directly. Never run `npx` or any package manager to download
tools silently.

## Stage 3: Semantic verification and false-positive filtering

Do not copy raw scanner output into the report. Verify every candidate:

1. Read the surrounding code and confirm whether references exist outside what
   static analysis saw.
2. Apply every false-positive check in the loaded language reference (library
   `pub` APIs, proc-macros, `#[cfg]`, FFI/WASM/Tauri commands, dynamic
   `import()`, framework entrypoints, re-exported barrels, test helpers).
3. Perform semantic passes static tools miss:
   - Logic duplicated with different names or control-flow shapes.
   - Duplicated Rust ↔ TypeScript contracts (structs/enums mirrored manually as
     TS interfaces/types) in monorepos.
   - Single-use abstractions (traits, wrappers, factories) with no polymorphism
     or test-seam justification.
   - Refactoring leftovers and AI-generated clutter (commented-out code blocks,
     impossible fallbacks, stale TODOs referencing deleted symbols).
4. Classify each confirmed finding into one tier:
   - **Tier 1 (Mechanical / Safe):** unused private imports, unused local
     variables/bindings inside a function, provably unreachable statements
     inside a private block.
   - **Tier 2 (Safe with Review):** orphan files, unused `pub`/`export` symbols,
     unused `Cargo.toml`/`package.json` dependencies, forgotten
     `#[allow(dead_code)]`/`@ts-ignore`/`eslint-disable`, dead `#[cfg]` gates,
     commented-out code blocks.
   - **Tier 3 (Structural / Refactoring):** code duplication clusters,
     cross-language contract drift, single-use abstractions, redundant wrappers.

## Stage 4: Refactor (apply verified cuts)

Run Stage 4 unless the user asked for a read-only audit. Outside a Git
repository (`inventory.git.is_git_repo == false`), ask once before editing,
since edits cannot be diffed or reverted cleanly.

1. Record the baseline: `git diff --shortstat` must be empty for the files you
   will touch (otherwise note pre-existing changes), and note the current HEAD.
2. Apply `high`-confidence findings in small logical batches, cheapest first:
   Tier 1 → Tier 2 (dead files, unused symbols/deps, stale suppressions,
   commented-out blocks, dead `#[cfg]`) → Tier 3 (extract one shared helper per
   clone cluster, inline single-use abstractions and pass-through wrappers).
   Each Tier 3 change must make the code shorter; skip one that does not.
3. After each batch run the project's verification:
   - Rust: `cargo check --all-targets`, then `cargo test`.
   - TypeScript: `tsc --noEmit` (or the project's typecheck script), then tests.
4. If verification fails, revert that batch only (`git checkout -- <files>` /
   `git restore`), move its items to "Ask first" with the failure output, and
   continue with the next batch.

**Ask first** (do not apply without approval):

- `medium`-confidence findings.
- Public API of a published library crate/package (`pub` in a lib crate
  consumed elsewhere, exported symbols of an npm package).
- Code reachable only through things static analysis cannot see and you could
  not rule out (FFI/WASM/Tauri commands, dynamic `import()`, reflection,
  framework entrypoints, feature flags).
- Two similar blocks that may be intentionally decoupled (different domains
  that only look alike today).
- Any change with no test or build coverage to verify it.

## Stage 5: Report

Present the result using [references/report-template.md](./references/report-template.md):

1. Lines removed/added per batch and in total (`git diff --shortstat <baseline>`),
   with the verification command and exit status for each batch.
2. Every applied finding with a stable ID (`DW-01`, ...), `file:line`, and
   category; every reverted batch with its failure note.
3. The "Ask first" list with evidence and proposed action. Once the human
   approves IDs (or `all`), apply them the same way (batch → verify → revert on
   failure) and report the new total delta.
4. Do not commit unless the user asks.
