# Duplication and Structural Hygiene Reference

Always load this reference during a `deadwood` review.

## Duplication taxonomy

Evaluate clone candidates from `scan_dupes.py` and your own reading across four
levels:

1. **Type 1 — Exact clones:** identical blocks copied across files or functions.
2. **Type 2 — Renamed clones:** identical structure with renamed identifiers,
   types, or literals (caught by `scan_dupes.py`'s normalized token pass).
3. **Type 3 — Near-miss clones:** duplicated flows differing by one parameter,
   branch, or error message.
4. **Type 4 — Semantic re-implementation:** custom helpers that duplicate an
   existing project utility or standard library/framework primitive already in
   use in the repository.

## Rule of Three: duplication vs. harmful coupling

Never recommend merging two similar blocks blindly. Check **why** they look
similar before raising a Tier 3 finding:

- **Flag for consolidation** when blocks encode the same business rule, data
  format, parsing logic, validation invariant, or protocol contract that *must*
  change together to avoid bugs.
- **Do NOT merge** when two blocks belong to independent domain boundaries or
  lifecycle stages that only coincide today (incidental duplication), or when
  merging requires a tangled boolean-flag API (`doThing(x, { isAdmin, skipA,
  modeB })`) that is harder to read than the two small functions.
- **Test code nuance:** short setup repetition inside tests often improves test
  readability and locality. Flag test duplication only when large boilerplate
  harnesses or fixture builders are copy-pasted verbatim across many test files.

## Cross-language duplication (Rust ↔ TypeScript monorepos)

When both Rust and TypeScript exist in the same repository (for example Tauri
apps, WASM packages, or Rust API + TS frontend):

1. Review `cross-language-contract-candidate` findings from `scan_dupes.py`
   plus manually check boundary DTOs, enums, status codes, and validation limits
   mirrored across Rust (`#[derive(Serialize, Deserialize)]`) and TypeScript
   (`interface` / `type` / Zod schemas).
2. Report mismatches (missing fields, renamed variants, diverging defaults) and
   duplicated definitions as **Tier 3** findings.
3. Recommend a single source of truth appropriate to the project (e.g., shared
   schema, `ts-rs`, `specta`, `typeshare`, or OpenAPI codegen) rather than
   deleting either side; this choice always goes to "Ask first".

## Structural hygiene ("etc.")

Keep structural findings high-signal and concrete. Flag only clear instances of:

- **Single-use abstractions:**
  - Rust `trait` with a single implementation and no generic boundary, crate
    extensibility, or test-double usage.
  - Pass-through wrapper functions, classes, services, or React hooks that only
    forward arguments to one callee without adding validation, error mapping,
    or abstraction value.
  - Multi-hop re-export chains that obscure where a symbol actually lives.
- **Commented-out code:** blocks of disabled implementation code left behind in
  Git-tracked files (Git history already preserves deleted code).
- **Dead branches and retired flags:** constant conditions (`if false`,
  `if (false)`, unreachable `match` arms guarded by impossible states), feature
  flags permanently fixed to one branch.
- **AI-generated clutter ("slop"):**
  - Defensive fallback branches that cannot trigger given Rust/TS types (e.g.,
    redundant runtime checks on already-narrowed non-null types where no
    untrusted boundary exists).
  - Stale TODO/FIXME comments referring to symbols or files that no longer exist.
  - Wrapper helpers created for a single one-line call.
- **Complexity hotspots hiding dead/duplicated logic:** only flag overly long or
  deeply nested functions when simplifying them removes dead branches or
  repeated code paths. Do not act as a generic cyclomatic-complexity linter.
