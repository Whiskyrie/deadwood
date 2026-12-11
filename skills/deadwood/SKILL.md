---
name: deadwood
description: >-
  Use when auditing, reviewing, or cleaning up dead code, unused exports or
  dependencies, code duplication, single-use abstractions, suppressed dead-code
  warnings, or AI-generated clutter in Rust, TypeScript, or Rust + TypeScript
  repositories.
---

# deadwood

A disciplined five-stage review for dead code, duplication, and structural
clutter in **Rust** and **TypeScript** repositories.

It operates in **hybrid mode**: strictly local mechanical cleanups (Tier 1) may
be applied automatically and verified immediately; every higher-risk removal or
refactor (Tier 2 and Tier 3) is reported with evidence and waits for explicit
human approval.

If the user asks for an audit only ("review only", "do not edit", "report
only"), skip Stage 4 and make zero edits.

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

## Stage 4: Safe mechanical cleanup (Tier 1 only)

Run Stage 4 only if **all three** hold:

- The user did not ask for a read-only audit.
- The target is inside a Git repository (`inventory.git.is_git_repo == true`)
  so edits can be diffed and reverted cleanly.
- At least one confirmed Tier 1 finding exists.

Procedure:

1. Apply only Tier 1 edits. Never touch Tier 2 or Tier 3 items in this stage.
2. Immediately run the project's fast verification command:
   - Rust: `cargo check --all-targets` (and `cargo test` when practical).
   - TypeScript: `tsc --noEmit` (or the project's typecheck/test script).
3. If verification fails, revert the offending edit, keep the build green, and
   demote that item to Tier 2 in the report with the failure note.

## Stage 5: Structured report and approval gate

Present the findings using [references/report-template.md](./references/report-template.md):

1. Summarize Tier 1 auto-cleanups with the exact verification command and exit
   status (or state that none were applied and why).
2. List every Tier 2 and Tier 3 finding with a stable ID (`DW-01`, `DW-02`,
   ...), `file:line`, category, confidence, evidence, and the false-positive
   check performed.
3. **Stop and wait for explicit human approval** before editing any Tier 2 or
   Tier 3 item.
4. Once the human approves specific IDs (or `all-tier2`), apply them in small,
   logical batches, re-run the project's build and test commands after each
   batch, and report the verified final state.
