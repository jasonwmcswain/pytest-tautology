# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.1] - 2026-12-31

### Added

- **Single-pass AST context & rule engine** (`core/context.py`, `core/protocol.py`, `core/engine.py`) parsing each test file once via Python's stdlib `ast` module with zero non-pytest runtime dependencies, graceful handling of syntax/IO errors, and sub-500ms auditing across 1,000 test files.
- **Full built-in AST detection rule set (`TAU001`–`TAU008`)** (`rules/assertions.py`, `rules/mocking.py`, `rules/__init__.py`) with false-positive guards:
  - `TAU001` (`error`): Assertion-free tests
  - `TAU002` (`error`): Tautological assertions (`assert True`, `assert x == x`, `assert len(x) >= 0`, `... or True`, chained comparisons)
  - `TAU003` (`warning`): Vacuous existence/type/truthiness checks (auto-skipped on `@pytest.mark.smoke`)
  - `TAU004` (`error`): Mock echo assertions across `Mock`/`MagicMock`/`AsyncMock`, `patch`, `mocker.patch`, and `monkeypatch.setattr`
  - `TAU005` (`warning`): Patch explosion exceeding configurable `max_mocks` threshold (default `3`)
  - `TAU006` (`error`): SUT self-mocking when patching the exact function or method name under test
  - `TAU007` (`warning`): Swallowed broad exception handlers and unverified `pytest.raises(Exception)` / `BaseException`
  - `TAU008` (`info`): Mirrored logic via test-body McCabe cyclomatic complexity (`> 4`)
- **Inline & marker suppressions** supporting `# tautology: ignore[TAU00X]`, comma-separated rule lists, bare `# tautology: ignore` on finding or `def` lines, and `@pytest.mark.tautology_ignore(...)`.
- **Deterministic Test Integrity Score (0–100)** (`core/scoring.py`) computing per-test, per-file, and suite-wide scores.
- **Worktree-safe git diff scoping** (`git_diff.py`) using `git rev-parse --show-toplevel` and `git merge-base` across committed PR diffs, staged/unstaged changes, and untracked test files.
- **`pytest11` plugin integration** (`plugin.py`) registering `--tautology`, `--tautology-only`, `--tautology-diff`, `--tautology-base`, `--tautology-fail-on`, `--tautology-max-mocks`, `--tautology-select`, `--tautology-ignore`, `--tautology-json`, `--tautology-sarif`, and the `tautology_ignore` marker.
- **Standalone CLI** (`cli.py`) exposing `tautology check` with path discovery, diff scoping, config overrides, and multi-format reporting.
- **Multi-format reporters** (`reporters/terminal.py`, `reporters/json_agent.py`, `reporters/sarif.py`) for concise terminal summaries, token-optimized agent JSON, and SARIF 2.1.0 for GitHub Code Scanning.
- **`pyproject.toml` configuration loader** (`config.py`) supporting `[tool.pytest-tautology]` via stdlib `tomllib` (Python 3.11+), optional `tomli`, and a stdlib fallback parser on Python 3.10.
- **PEP 561 typing marker** (`py.typed`) and **GitHub Actions CI/PyPI Trusted Publishing workflows** (`.github/workflows/ci.yml`, `.github/workflows/publish.yml`).
