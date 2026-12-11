<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo/deadwood-horizontal-color-on-dark.svg">
    <img src="assets/logo/deadwood-horizontal-color.svg" alt="deadwood" width="420">
  </picture>
</p>

# deadwood

A portable agent skill for reviewing dead code, code duplication, and structural clutter in **Rust** and **TypeScript** repositories (including Rust + TypeScript monorepos).

`deadwood` pairs a lean `SKILL.md` with modular language references and read-only Python 3 stdlib scripts that collect deterministic evidence without hidden downloads or model API calls. It runs in **hybrid mode**: strictly local mechanical cleanups (Tier 1) are applied and verified immediately, while higher-risk removals and refactors (Tier 2 and Tier 3) are reported with evidence and wait for explicit human approval.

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

- **Rust:** compiler and Clippy dead/redundant diagnostics, `pub` leaking dead code in binary/internal crates, `#[allow(dead_code)]` suppressions, orphan `.rs` modules, unused `Cargo.toml` dependencies (`cargo-machete` when installed), dead `#[cfg(feature = "...")]` gates, and commented-out code blocks.
- **TypeScript:** reachability and orphan files (`knip`/`fallow` when installed, or built-in relative import graph fallback), unused exports/types/dependencies, `tsc` unused diagnostics, `@ts-ignore`/`eslint-disable` suppressions hiding dead code, and commented-out blocks.
- **Duplication & hygiene:** Type 1 (exact) and Type 2 (renamed) clones via `jscpd` or the built-in token-normalized scanner, cross-language Rust ↔ TypeScript contract drift in monorepos, single-use abstractions, and AI-generated clutter.
- **Non-goals:** formatting (`rustfmt`, `prettier`), cosmetic lint nits, security/OWASP audits, and micro-performance tuning.

## The five stages

| # | Stage | What happens |
|---|---|---|
| 1 | Scope & inventory | `scripts/detect_tools.py` detects Rust/TS stack, Git state, `--diff` vs `--full` scope, and locally installed tools; loads only matching `references/*.md` |
| 2 | Deterministic collection | Read-only scripts (`scan_rust.py`, `scan_ts.py`, `scan_dupes.py`) emit structured JSON without downloading packages |
| 3 | Semantic verification | Filters false positives (library `pub` APIs, proc-macros, FFI/WASM/Tauri, `#[cfg]`, dynamic imports, framework entrypoints) and checks semantic clones/abstractions |
| 4 | Safe mechanical cleanup | **Tier 1 only** (unused private imports, local variables, local unreachable code) when Git is present and not read-only; verified immediately with build/tests and reverted on failure |
| 5 | Report & approval gate | Presents Tier 1 results + Tier 2/3 findings with IDs (`DW-01`, ...), evidence, and risk; stops until the human approves |

## Helper scripts

All scripts live in `skills/deadwood/scripts/`, use only the Python 3 standard library, and are read-only:

```sh
python3 skills/deadwood/scripts/detect_tools.py --root .
python3 skills/deadwood/scripts/scan_rust.py --root . --diff
python3 skills/deadwood/scripts/scan_ts.py --root . --diff
python3 skills/deadwood/scripts/scan_dupes.py --root . --diff
```

## Testing

```sh
python3 -m unittest discover -s tests -v
```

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
