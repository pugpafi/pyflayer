# Contributing to pyflayer

Thanks for helping improve pyflayer.

## Development setup

pyflayer requires Python 3.14 or newer. From the repository root:

```bash
python -m pip install -e ".[dev]"
```

Before submitting a change, run:

```bash
python -m ruff check pyflayer tests examples
python -m pytest
python -m build
```

## Project conventions

pyflayer intentionally keeps mineflayer's public API, including camelCase names. Read
[CONVENTIONS.md](CONVENTIONS.md) before changing public behavior or porting upstream
code. Prefer small, focused changes and avoid adding dependencies unless they are
necessary.

Bug fixes should include a regression test when practical. Protocol or physics changes
should identify the affected Minecraft edition and version.

## Pull requests

- Explain the problem and why the change fixes it.
- Link the relevant upstream PrismarineJS implementation when porting behavior.
- Keep generated files, build output, credentials, and local configuration out of the
  commit.
- Confirm that linting, tests, and package building pass locally.

By contributing, you agree that your contribution is licensed under the repository's
MIT License.
