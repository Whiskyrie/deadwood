# Security

## Reporting a vulnerability

Report it privately through [GitHub's private vulnerability reporting](https://github.com/Whiskyrie/deadwood/security/advisories/new). Do not open a public issue. You should get a first answer within a week.

Only the latest state on `main` is supported.

## Scope and stated limits

`deadwood`'s helper scripts are strictly read-only and never download packages from the network. However, because `deadwood` is an agent skill rather than a sandbox or harness hook, these are stated limits of the design ([docs/design.md](docs/design.md)), not vulnerabilities:

- An agent can ignore `SKILL.md` and modify Tier 2 or Tier 3 items without waiting for human approval.
- Static tools invoked by the scripts (`cargo check`, `tsc`, `knip`, `fallow`, `jscpd`) execute project build scripts or local binaries present in the target repository (for example, Rust `build.rs` or proc-macros). Do not run `deadwood` against untrusted repositories without sandboxing.
- Static heuristics cannot guarantee zero false positives on dynamically loaded or externally consumed code.

Command injection, unintended file writes by the read-only scripts, or unexpected network downloads inside `skills/deadwood/scripts/` are worth reporting.
