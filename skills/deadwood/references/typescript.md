# TypeScript Dead Code and Hygiene Reference

Load this reference when `tsconfig.json` or `package.json` is present in the
target repository.

## What to inspect

1. **Static tool signals (`knip`, `fallow`, `tsc`):**
   - `scan_ts.py` automatically runs locally installed `knip`, `fallow`, and
     `tsc --noEmit` (never downloading packages via `npx`).
   - From `tsc --noEmit`, focus on unused/unreachable diagnostics: `TS6133`
     (declared but never read), `TS6192` (all imports unused), `TS6196` (unused
     type/declaration), `TS6198`/`TS6199` (all destructured elements unused),
     and `TS7027` (unreachable code).
   - Manual fallback if Python is unavailable: run `./node_modules/.bin/knip`,
     `./node_modules/.bin/fallow dead-code`, or `./node_modules/.bin/tsc --noEmit`.

2. **Reachability and orphan files:**
   - When `knip` and `fallow` are absent, verify unreferenced `.ts`/`.tsx` files
     against all real entrypoints before flagging:
     - `package.json` fields: `main`, `module`, `types`, `exports`, `bin`,
       `scripts`, `browser`.
     - Bundler/HTML entries: `index.html`, `vite.config.*`, `webpack.config.*`,
       `tsup.config.*`, `rollup.config.*`, `esbuild.*`.
     - Framework convention files: Next.js (`app/**/page.tsx`, `layout.tsx`,
       `route.ts`, `middleware.ts`, `pages/**`), SvelteKit (`+page.*`,
       `+server.*`, `+layout.*`), Astro (`src/pages/**`), Nuxt, Remix.
     - Test and story globs: `*.test.*`, `*.spec.*`, `*.stories.*`, Playwright
       e2e specs, Vitest/Jest setup files.

3. **Unused exports, types, enums, and barrel bloat:**
   - Check exported functions, classes, types, interfaces, and enums that have
     zero importers outside their defining module (and are not part of a
     published package's `exports` surface).
   - Inspect barrel files (`index.ts` / `index.tsx`) that re-export dead symbols
     or create indirection chains where nothing consumes the re-export.
   - Check `export` on internal helpers that should be module-private.

4. **Unused `package.json` dependencies:**
   - Verify unused `dependencies` and `devDependencies` against:
     - `package.json` `"scripts"` (CLI binaries like `tsx`, `vitest`, `biome`,
       `eslint`, `tailwindcss`, `rimraf`, `concurrently`).
     - Config-loaded plugins (ESLint, PostCSS, Tailwind, Babel, Vite, Prettier,
       Playwright, Commitlint).
     - Peer dependencies required by another framework package.
     - Ambient type packages (`@types/*`) loaded implicitly via `tsconfig.json`
       (`types` / `typeRoots`).

5. **Suppressed warnings:**
   - Audit `@ts-ignore`, `@ts-nocheck`, `@ts-expect-error`, and
     `eslint-disable` directives targeting `no-unused-vars`,
     `@typescript-eslint/no-unused-vars`, `no-unreachable`, or unscoped
     file-wide `eslint-disable`.

## Mandatory false-positive checklist (TypeScript)

Before flagging a TypeScript file, export, type, or dependency as dead, verify
it is NOT:

- Part of a **published library's public surface** (`package.json` `exports`,
  `main`, `module`, `types`, or documented SDK entrypoints).
- Loaded via **dynamic import or string-based loader** (`import(\`./${name}\`)`,
  `import.meta.glob(...)`, `require.context(...)`, lazy route maps).
- A **framework convention / magic file** (Next.js App Router, Remix, Astro,
  SvelteKit, Nuxt, Cloudflare Workers, Vercel `api/`).
- A **side-effect import** (`import "./polyfills"`, `import "reflect-metadata"`,
  CSS/style imports, custom element registration).
- An **ambient declaration** (`*.d.ts`, `declare global`, `declare module`,
  Vite/env type augmentations).
- Referenced through **decorators, DI containers, or reflection** (NestJS,
  Angular, TypeORM, `tsyringe`, Zod/OpenAPI schema registries).
- Referenced by **non-TS files** (HTML `<script>`, Tauri/Electron preload
  config, `package.json` scripts, CI YAML, docs generators).

## Tier classification guide

- **Tier 1 (auto-clean + `tsc --noEmit` / project tests):** unused private
  `import` specifiers (never side-effect `import "pkg"`!), unused local
  `const`/`let` bindings with pure initializers (no side effects!), provably
  unreachable statements after `return`/`throw` inside a private function.
- **Tier 2 (apply if high confidence, verify per batch):** deleting orphan files, removing/un-exporting
  `export` symbols or types, removing `package.json` dependencies, removing
  `@ts-ignore`/`eslint-disable`, removing commented-out code blocks.
- **Tier 3 (apply if high confidence, verify per batch):** deduplicating TS logic/components/hooks,
  collapsing single-use wrappers, consolidating duplicate DTOs or Rust ↔ TS
  contracts.

**Side-effect warning:** never auto-remove a side-effect import (`import "./init"`)
or a variable whose initializer performs work (`const unused = startServer()`).
Put any initializer with potential side effects in "Ask first".
