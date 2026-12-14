# Report Template

Use this exact structure in Stage 5. Omit empty subsections cleanly with `None.`
instead of padding. Keep every finding grounded in verified evidence (`file:line`
and concrete check performed).

```markdown
# deadwood report

- **Root:** `<repo-path>`
- **Scope:** `diff (<base-or-working-tree>)` | `full`
- **Stack:** Rust | TypeScript | Rust + TypeScript
- **Mode:** refactor | read-only
- **Tools used:** `<comma-separated list>`
- **Tools unavailable (fallback used):** `<comma-separated list or none>`
- **Net change:** `-<removed> / +<added> lines` (`git diff --shortstat <baseline>`)
- **Not counted as bloat:** `<prompt/template/fixture files left untouched, or none>`

## 1. Applied (verified)

| Batch | IDs | Change | Lines | Verification |
|---|---|---|---|---|
| 1 | `DW-01`, `DW-02` | Removed unused imports and orphan `src/legacy.ts` | -64 / +0 | `tsc --noEmit` (exit 0), `npm test` (exit 0) |
| 2 | `DW-03` | Extracted `normalizeInvoice` from `src/a.ts:20-48` and `src/b.ts:15-43` | -31 / +16 | `tsc --noEmit` (exit 0), `npm test` (exit 0) |

## 2. Reverted

| Batch | IDs | Failure |
|---|---|---|
| 3 | `DW-04` | `cargo test` failed: `cache::tests::mock_store` uses `trait CacheStore` |

*(Write `None.` if every batch passed.)*

## 3. Ask first

| ID | Category | Confidence | Location | Why it needs you | Proposed action | Est. lines |
|---|---|---|---|---|---|---|
| `DW-05` | unused-pub | medium | `src/lib.rs:40` | Lib crate may have external consumers | Remove `pub fn legacy_parse` | -22 |

## 4. Kept on purpose

- Skipped generated/build directories (`target/`, `node_modules/`, `dist/`).
- `<public API / macro / framework items checked and preserved, or "None.">`

Reply with the IDs to apply (for example `DW-05`), `all`, or `none`.
```

## Severity and confidence calibration

- **`high` confidence:** confirmed by compiler/static tool AND manual reference
  check with no plausible dynamic caller.
- **`medium` confidence:** strong heuristic or semantic evidence, but human
  domain context is needed (e.g., public API intent, future feature flag,
  whether two similar blocks should stay decoupled).
- **`low` confidence:** do not include speculative guesses in Tier 2/3; either
  verify them first or drop them.
