# Contributing

Thanks for helping. Open an issue before a large change, so we can agree on it first.

## Test and validate

```sh
python3 -m unittest discover -s tests -v
```

CI runs the same test suite on every push and pull request.

## Conventions

- Keep `skills/deadwood/` self-contained: every reference and script linked from `SKILL.md` must live inside `skills/deadwood/` and use relative paths.
- Keep `skills/deadwood/SKILL.md` concise; put language-specific details and checklists in `skills/deadwood/references/`.
- Scripts in `skills/deadwood/scripts/` must stay **read-only**, use only the Python 3 standard library, and never download packages from the network.
- Update [docs/design.md](docs/design.md) and [README.md](README.md) in the same pull request whenever behaviour or stated limits change.

## Pull requests

Pull requests are squash-merged. Keep titles in the `type: summary` form (`feat:`, `fix:`, `test:`, `docs:`).
