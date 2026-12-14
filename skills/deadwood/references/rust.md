# Rust Dead Code and Hygiene Reference

Load this reference when `Cargo.toml` is present in the target repository.

## What to inspect

1. **Compiler and Clippy dead/redundant diagnostics:**
   - `dead_code`, `unused_imports`, `unused_variables`, `unused_mut`,
     `unused_assignments`, `unreachable_code`, `unreachable_patterns`,
     `unused_macros`, `unused_parens`.
   - Redundancy lints directly tied to clutter: `clippy::redundant_clone`,
     `clippy::redundant_closure`, `clippy::needless_return`.
   - Manual fallback command if Python is unavailable:
     `cargo clippy --all-targets --message-format=short` (or `cargo check --all-targets`).

2. **Visibility leaking dead code (`pub` vs `pub(crate)`):**
   - In a **binary crate** (`src/main.rs` with no external library consumers),
     `pub` items in internal modules suppress `dead_code` warnings even when
     nothing in the binary calls them. Check whether internal modules expose
     `pub` items with zero references across the crate/workspace.
   - In a **workspace**, check whether `pub` items in internal workspace-only
     crates (`publish = false`) are referenced by any sibling crate.

3. **Suppressed warnings (`#[allow(...)]`):**
   - Inspect every `#[allow(dead_code)]`, `#![allow(dead_code)]`,
     `#[allow(unused)]`, `#[allow(unused_imports)]`, and
     `#[allow(unused_variables)]`.
   - Legitimate cases: FFI/ABI structs, `#[cfg]` platform shims, test helpers
     shared across integration test targets, or explicitly documented staged
     APIs. Everything else is a Tier 2 finding.

4. **Orphan `.rs` modules:**
   - Files under `src/` never declared by `mod <name>;`, `#[path = "..."]`, or
     `include!(...)` are silently ignored by `rustc` (excluding `main.rs`,
     `lib.rs`, `mod.rs`, `build.rs`, and `src/bin/*.rs`).
   - Always check `Cargo.toml` for custom `[[bin]]`, `[lib]`, `[[example]]`,
     or `[[bench]]` `path = "..."` entries before flagging a file as orphan.

5. **Unused Cargo dependencies:**
   - If `cargo-machete` is installed, `scan_rust.py` runs it automatically.
   - If not installed, inspect `[dependencies]` and `[dev-dependencies]` in
     `Cargo.toml` against `use <crate>` / `<crate>::` references (converting `-`
     to `_` in crate names).
   - Watch for renamed dependencies (`foo = { package = "bar", ... }`),
     proc-macro crates used only in `#[derive(...)]` or attributes, crates
     invoked via `build.rs`, and feature-unified dependencies in workspaces.

6. **Dead `#[cfg(feature = "...")]` gates:**
   - Check feature names referenced in `#[cfg(feature = "...")]` against the
     `[features]` table of the crate's `Cargo.toml`. Undeclared features are
     silently false (recent `rustc` flags them via `unexpected_cfgs`).

## Mandatory false-positive checklist (Rust)

Before flagging a Rust symbol, file, or dependency as dead, verify it is NOT:

- Part of the **public API** of a published or reusable library crate (`[lib]`
  without `publish = false`, or explicitly documented public surface).
- Referenced through **macros or proc-macros** (`#[derive(Serialize, Deserialize)]`,
  `#[derive(Parser)]`, `sqlx::query!`, `#[tokio::main]`, declarative
  `macro_rules!` constructing identifiers).
- Exported across an **FFI, WASM, or IPC boundary** (`#[no_mangle]`,
  `extern "C"`, `#[wasm_bindgen]`, `#[tauri::command]`, PyO3 `#[pyfunction]`).
- Conditionally compiled under another target or feature (`#[cfg(windows)]`,
  `#[cfg(target_os = ...)]`, `#[cfg(feature = "...")]`, `#[cfg(test)]`).
- A **trait implementation method** or blank `Drop`/marker impl kept for its
  side effect or trait bound.
- Included via `include!`, `include_str!`, or generated/referenced by `build.rs`.
- A workspace dependency kept solely for **feature unification** or runtime
  initialization (e.g., allocator crates or `ctor`).

## Tier classification guide

- **Tier 1 (auto-clean + `cargo check --all-targets`):** unused private `use`
  imports, unused local `let` variables (not holding a RAII guard like a lock
  or `TempDir`!), provably unreachable statements inside a private function.
- **Tier 2 (apply if high confidence, verify per batch):** deleting orphan `.rs` files, removing/narrowing
  `pub` items, removing `#[allow(dead_code)]`, removing `Cargo.toml`
  dependencies, removing commented-out code blocks or dead `#[cfg]` branches.
- **Tier 3 (apply if high confidence, verify per batch):** deduplicating Rust logic, collapsing single-use
  traits/wrappers, consolidating duplicated workspace helpers.

**RAII guard warning:** never auto-delete an unused local variable in Rust
without checking its type. Values like `MutexGuard`, `TempDir`, tracing spans,
or drop guards are intentionally held solely for their `Drop` side effect.
Put any uncertain binding in "Ask first".
