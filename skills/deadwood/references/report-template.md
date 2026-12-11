# Report Template and Approval Gate

Use this exact structure in Stage 5. Omit empty subsections cleanly with `None.`
instead of padding. Keep every finding grounded in verified evidence (`file:line`
and concrete check performed).

```markdown
# deadwood report

- **Root:** `<repo-path>`
- **Scope:** `diff (<base-or-working-tree>)` | `full`
- **Stack:** Rust | TypeScript | Rust + TypeScript
- **Mode:** hybrid | read-only
- **Tools used:** `<comma-separated list>`
- **Tools unavailable (fallback used):** `<comma-separated list or none>`

## 1. Auto-cleaned (Tier 1)

| Location | Change | Verification |
|---|---|---|
| `src/foo.rs:3` | Removed unused private import `std::fmt::Debug` | `cargo check --all-targets` (exit 0) |

*(If read-only mode, outside Git, or no Tier 1 items: write one sentence stating why nothing was auto-cleaned.)*

## 2. Pending approval — Tier 2 (Safe removals with review)

| ID | Category | Confidence | Location | Evidence & false-positive check | Proposed action |
|---|---|---|---|---|---|
| `DW-01` | dead-file | high | `src/legacy.ts` | Zero imports across repo; not in `package.json` entrypoints or dynamic imports | Delete file |
| `DW-02` | unused-dep | medium | `Cargo.toml:14` | `regex` flagged by `cargo-machete`; no `regex::` or macro usage found | Remove dependency |

## 3. Pending approval — Tier 3 (Duplication & structural refactoring)

| ID | Category | Confidence | Locations | Evidence & coupling note | Proposed action |
|---|---|---|---|---|---|
| `DW-03` | duplication | high | `src/a.ts:20-48`, `src/b.ts:15-43` | 29-line Type 2 clone encoding the same invoice normalization rule (must change together) | Extract shared `normalizeInvoice` helper |
| `DW-04` | single-use-abstraction | medium | `src/store.rs:12-30` | `trait CacheStore` has 1 impl, no test mocks, and no public library consumers | Collapse trait into concrete struct |

## 4. Not flagged / deferred

- Skipped generated/build directories (`target/`, `node_modules/`, `dist/`).
- Kept intentionally: `<list any notable public API / macro / framework items checked and preserved, or "None.">`

## Approval gate

No Tier 2 or Tier 3 files have been modified.
Reply with the IDs to apply (for example `DW-01, DW-03`), `all-tier2`, `all`, or `none`.
```

## Severity and confidence calibration

- **`high` confidence:** confirmed by compiler/static tool AND manual reference
  check with no plausible dynamic caller.
- **`medium` confidence:** strong heuristic or semantic evidence, but human
  domain context is needed (e.g., public API intent, future feature flag,
  whether two similar blocks should stay decoupled).
- **`low` confidence:** do not include speculative guesses in Tier 2/3; either
  verify them first or drop them.
