# Design: `deadwood`, a skill for reviewing dead code and duplication in Rust and TypeScript

Date: 2026-12-10 · Status: approved

## Intent

A portable, self-contained agent skill (`SKILL.md`, modular `references/`, and read-only Python 3 stdlib scripts) that gives coding agents a repeatable procedure for finding dead code, code duplication, and structural clutter in **Rust** and **TypeScript** repositories (including Rust + TypeScript monorepos).

`deadwood` is designed to be distributed via Git (`npx skills add Whiskyrie/deadwood` or symlinked into Antigravity, Claude Code, Hermes, Cursor, or any skills-compatible agent) with the same documentation rigour, honesty about limits, and test discipline as [cister](https://github.com/Whiskyrie/cister) — without requiring a compiled binary or hidden package downloads.

## Understanding summary

- **What is being built:** a pure skill repository (`skills/deadwood/`) targeting Rust and TypeScript dead code, duplication, and structural hygiene, backed by read-only deterministic collection scripts and a test suite.
- **Why it exists:** coding agents routinely leave behind orphan files, unused exports/dependencies, copy-pasted logic, `#[allow(dead_code)]`/`@ts-ignore` suppressions, and single-use abstractions — or, when asked to "clean up", delete live code referenced dynamically or exported as public API.
- **Who it is for:** developers using coding agents on Rust, TypeScript, or Rust + TypeScript repositories.
- **Core operational model (hybrid):**
  - **Tier 1 (automatic mechanical cleanup):** when not in read-only mode and inside a tracked Git repository, the agent may automatically remove strictly local, low-risk dead items (unused private imports, unused local bindings, provably unreachable code inside private blocks) and must immediately verify with the project's compiler/test command, reverting any item that causes a failure.
  - **Tier 2 & Tier 3 (report + human approval gate):** file deletions, public/exported symbols (`pub`, TS `export`), unused dependencies (`Cargo.toml` / `package.json`), forgotten suppressions, structural deduplication, cross-language contract drift, and removing abstractions always produce an evidence-backed report and wait for explicit human approval.
- **Explicit non-goals:** code formatting (`rustfmt`, `prettier`), cosmetic lint nits, security/OWASP auditing, micro-performance tuning, and building a standalone Rust AST/CLI engine in v1.

## Non-functional requirements and assumptions

- **Context budget:** `SKILL.md` stays concise (under ~180 lines) using progressive disclosure; language playbooks and templates live in `references/` and are loaded only when relevant to the detected stack.
- **Scale and scope:** supports both `--diff` mode (changed files / branch review) and `--full` mode (whole repository or target directory), always excluding build/vendor directories (`target/`, `node_modules/`, `dist/`, `build/`, `.git/`, etc.).
- **Security and offline predictability:** 100% local, zero model/API calls, zero hidden downloads (never runs `npx` to pull remote packages). Scripts invoke only tools already installed locally and degrade gracefully when optional tools are absent.
- **Reliability:** scripts are strictly read-only; automated Tier 1 edits require Git traceability and mandatory build/test verification; explicit false-positive checklists protect public library APIs, macros/codegen, `#[cfg]`, FFI/WASM/Tauri commands, dynamic imports, and framework magic entrypoints.
- **Language and distribution:** English documentation and skill instructions (consistent with `cister`), MIT licence, self-contained `skills/deadwood/` directory compatible with `npx skills add Whiskyrie/deadwood`.

## Approaches considered

1. **Lean skill + modular `references/` + read-only Python 3 stdlib scripts (chosen):** keeps token usage low via progressive disclosure while providing deterministic, testable evidence collection (including stdlib token-normalized clone pre-screening and suppression scanning when `jscpd`/`knip`/`fallow` are absent).
2. **Purely declarative skill (Markdown only, no scripts):** lowest maintenance, but inconsistent across agents/models, no deterministic clone pre-screening without external tools, and nothing executable to test in CI beyond frontmatter checks.
3. **Multi-skill split (`deadwood`, `deadwood-rust`, `deadwood-ts`):** fragments discovery, duplicates hybrid-gate rules across files, and weakens cross-language monorepo inspection. Rejected under YAGNI because progressive disclosure in `references/` solves context cost cleanly.

## Architecture

```text
deadwood/
├── skills/deadwood/                 # Self-contained skill package (npx skills add)
│   ├── SKILL.md                     # Core procedure: 5 stages, hybrid tiers, guardrails
│   ├── references/
│   │   ├── rust.md                  # Rust dead code, Cargo.toml, suppressions, false positives
│   │   ├── typescript.md            # TS reachability, exports, package.json, false positives
│   │   ├── duplication-hygiene.md   # Clone tiers, Rule of Three, Rust<->TS drift, AI slop
│   │   └── report-template.md       # Structured report format and approval prompt
│   └── scripts/                     # Read-only Python 3 stdlib scripts
│       ├── _common.py               # Shared ignore lists, git helpers, JSON output, subprocess runner
│       ├── run_audit.py             # Single-entry orchestrator running inventory + matching scanners
│       ├── detect_tools.py          # Stack, git state, scope suggestion, local tool inventory
│       ├── scan_rust.py             # cargo/clippy JSON, suppressions, orphan src, #[cfg(feature)], cargo-machete/fallback deps
│       ├── scan_ts.py               # knip/fallow/tsc (if installed), suppressions, relative + tsconfig-alias orphan graph
│       └── scan_dupes.py            # jscpd (if installed) or clustered token-normalized clones (in_test aware) + Rust<->TS types
├── docs/design.md
├── assets/logo/                     # Brand mark built with logo-design (build_logo.py, SVGs, PNGs, GUIDELINES.md)
├── tests/                           # Skill contract tests + Rust/TS fixtures testing every script
├── .github/workflows/ci.yml
├── README.md
├── CONTRIBUTING.md
├── SECURITY.md
└── LICENSE
```

All runtime references inside `skills/deadwood/SKILL.md` use paths relative to `skills/deadwood/`, so copying or symlinking that directory alone works identically in Antigravity (`~/.gemini/config/skills/` or `.agents/skills/`), Claude Code (`.claude/skills/`), Hermes (`.hermes/skills/`), and `npx skills add`.

## Execution flow

1. **Scope & Inventory (`detect_tools.py`):** detects Rust (`Cargo.toml`), TypeScript (`tsconfig.json`/`package.json`), Git status, default scope (`--diff` vs `--full`), and locally available binaries. The agent loads only the matching `references/*.md` files.
2. **Deterministic Collection (`scan_rust.py`, `scan_ts.py`, `scan_dupes.py`):** read-only scripts emit a uniform JSON schema (`tool`, `root`, `scope`, `status`, `tools_used`, `tools_missing`, `findings`, `errors`). Missing or failing optional tools yield `status: "partial"` or `"unavailable"` rather than aborting silently.
3. **Semantic Verification & False-Positive Filtering:** the agent inspects findings, performs semantic checks tools miss (renamed logic clones, single-use abstractions, Rust ↔ TypeScript contract drift, AI-generated clutter), and filters out false positives using the language checklists.
4. **Safe Mechanical Cleanup (Tier 1):** runs only when read-only mode was not requested and Git traceability is present. Limited to unused private imports, unused local bindings, and provably unreachable local code. Followed immediately by build/test verification; any item that breaks verification is reverted and demoted to the report.
5. **Report & Human Approval Gate (Tier 2 & Tier 3):** reports Tier 1 edits (with verification output) and lists Tier 2/3 findings with IDs (`DW-01`, ...), `file:line`, category, confidence, risk, and evidence. Stops and waits for human approval before modifying any Tier 2 or Tier 3 item.

## Testing strategy

- **Skill integrity tests:** verify YAML frontmatter (`name`, `description`), confirm every relative link in `SKILL.md` resolves inside `skills/deadwood/`, guard against hardcoded host paths or unprompted `npx` download commands, verify logo SVGs stay in sync with `assets/logo/build_logo.py`, and check `SKILL.md` line count stays concise.
- **External parser unit tests (`tests/test_parsers.py`):** exercise the parsers for `knip`, `fallow`, `tsc`, `jscpd`, `cargo-machete`, and `cargo` JSON messages against representative output fixtures, plus a live `tsc --noEmit` test when `tsc` is installed.
- **Script unit and fixture tests (`tests/test_scripts.py`):** run against real minimal Rust and TypeScript fixtures in temporary directories containing dead code, `#[allow(dead_code)]`, undeclared `#[cfg(feature = "...")]`, fallback unused Cargo deps, `@ts-ignore`, `tsconfig.json` JSONC/`paths` aliases, orphan source files, commented-out code, 3-way clustered clones, `#[cfg(test)]` separation, and `run_audit.py` orchestration. Assert JSON schema compliance, `--diff` vs `--full` filtering, ignored-directory exclusion, graceful degradation without optional tools, and zero filesystem mutations on target fixtures.
- **CI (`.github/workflows/ci.yml`):** runs on `push` and `pull_request` with Python 3, Node + TypeScript (`tsc`), and the Rust toolchain (`cargo` + `clippy`) to exercise unit tests alongside live Rust and TypeScript integration.

## Stated limits

- **Advisory gate:** a skill is instruction text, not a harness hook. Nothing technical stops an agent from editing Tier 2/3 items without approval if it ignores `SKILL.md`.
- **False positives cannot be zero:** reflection, dynamic `import()`, procedural macros, FFI/WASM/Tauri bindings, build scripts, and public library APIs consumed by external callers can appear unused within a single repository.
- **Stdlib clone fallback is lexical, not AST:** `scan_dupes.py`'s built-in fallback normalizes tokens (identifiers and literals) over sliding line windows; it catches exact and renamed clones, while purely semantic duplication still requires the agent's review.
- **Depth depends on installed tools:** `scan_rust.py` and `scan_ts.py` never download packages on the fly. Richer static findings require locally installed tools (`cargo`/`clippy`, `cargo-machete`, `tsc`, `knip` or `fallow`, `jscpd`).

## Decision log

| # | Decision | Alternatives considered | Rationale |
|---|----------|------------------------|-----------|
| D1 | Pure skill repository (`SKILL.md` + `references/` + `scripts/`), no Rust binary | Compiled Rust CLI + minimal skill (exact `cister` model); pure skill first with CLI planned for v2 | Faster to maintain across two ecosystems while leveraging battle-tested static tools (`cargo`, `tsc`, `knip`, `fallow`, `jscpd`) and still matching `cister`'s repository discipline |
| D2 | Hybrid execution mode (Tier 1 mechanical auto-clean + verify; Tier 2/3 report + human approval gate) | Read-only audit only; approval gate for every single edit including unused imports | Removes low-risk friction while protecting against destructive deletions of public APIs, dynamic code, and architectural abstractions |
| D3 | Name `deadwood` (`Whiskyrie/deadwood`), Rust + TypeScript scope, Nordic/Cistercian-inspired geometric seal logo via `logo-design` | `pare`, `winnow`, `sift` | Literal, immediately discoverable on GitHub and `skills.sh`, while the seal keeps visual kinship with `cister` |
| D4 | Approach A: lean `SKILL.md` + modular `references/` + read-only Python 3 stdlib scripts + unittest/CI | Markdown-only declarative skill; multi-skill package (`deadwood-rust`, `deadwood-ts`) | Balances low context footprint, deterministic/testable evidence, zero external Python dependencies, and unified Rust + TS monorepo support |
| D5 | Self-contained `skills/deadwood/` layout, 5-stage pipeline, explicit `Stated limits`, CI running `python3 -m unittest` | Repo-root `SKILL.md`; shell-only scripts | Standard `npx skills add` discovery, clean multi-harness symlinking, cross-platform JSON handling in Python stdlib |
| D6 | Add single-entry `run_audit.py`, `tsconfig.json` JSONC `paths`/`baseUrl` resolution, clustered/`in_test`-aware clones, Rust `#[cfg(feature)]` + fallback dep check, external parser tests, GitHub templates, and Node/`tsc` CI | Keeping four separate agent commands and pairwise-only clones | Cuts agent tool-call overhead, reduces TS alias and Rust test-code false positives, and validates external tool parsers + live `tsc` in CI |

## Revision: refactor mode (2026-12-14)

D2's approval gate made the skill an audit in practice: only unused imports and
locals were ever changed. The default is now **refactor mode**: every
`high`-confidence finding in Tier 1, 2 and 3 is applied in batches, each
verified by build and tests and reverted on failure, and the report leads with
the net line delta. Medium-confidence items, published library APIs, unprovable
dynamic entrypoints and cross-language contract choices still go to an
"Ask first" list. Large string literals (LLM prompts, templates, fixtures) are
explicitly not treated as bloat. "Report only" keeps the read-only audit.
