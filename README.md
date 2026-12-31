# `pytest-tautology`

[![CI](https://github.com/jasonwmcswain/pytest-tautology/actions/workflows/ci.yml/badge.svg)](https://github.com/jasonwmcswain/pytest-tautology/actions/workflows/ci.yml)
[![Publish to PyPI](https://github.com/jasonwmcswain/pytest-tautology/actions/workflows/publish.yml/badge.svg)](https://github.com/jasonwmcswain/pytest-tautology/actions/workflows/publish.yml)
[![PyPI version](https://img.shields.io/pypi/v/pytest-tautology)](https://pypi.org/project/pytest-tautology/)
[![Python Versions](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12%20%7C%203.13-blue)](https://pypi.org/project/pytest-tautology/)
[![Pytest Compatibility](https://img.shields.io/badge/pytest-%3E%3D8.0%20%288%20%26%209%2B%29-blue)](https://docs.pytest.org/)
[![License](https://img.shields.io/badge/license-Apache--2.0-green)](https://github.com/jasonwmcswain/pytest-tautology/blob/main/LICENSE)

<!-- METRICS-BADGES:START -->
[![Coverage](https://img.shields.io/badge/coverage-96.9%25-brightgreen)](https://github.com/jasonwmcswain/pytest-tautology/actions/workflows/ci.yml)
[![Pass Rate](https://img.shields.io/badge/pass%20rate-100%25-brightgreen)](https://github.com/jasonwmcswain/pytest-tautology/actions/workflows/ci.yml)
[![Tests](https://img.shields.io/badge/tests-348%20passed-brightgreen)](https://github.com/jasonwmcswain/pytest-tautology/actions/workflows/ci.yml)
<!-- METRICS-BADGES:END -->
[![Type Check](https://img.shields.io/badge/type%20check-ty-blue)](https://github.com/jasonwmcswain/pytest-tautology/actions/workflows/ci.yml)
[![Code Style & Security](https://img.shields.io/badge/ruff-lint%20%2B%20bandit-261230?logo=ruff)](https://github.com/jasonwmcswain/pytest-tautology/actions/workflows/ci.yml)
[![Typing](https://img.shields.io/badge/typing-PEP%20561-blue)](https://github.com/jasonwmcswain/pytest-tautology/blob/main/src/pytest_tautology/py.typed)
[![Runtime Dependencies](https://img.shields.io/badge/runtime%20deps-pytest%20only-brightgreen)](https://github.com/jasonwmcswain/pytest-tautology/blob/main/pyproject.toml)
[![CI Reporting](https://img.shields.io/badge/SARIF-2.1.0-blue)](https://sarifweb.azurewebsites.net/)
[![CLI](https://img.shields.io/badge/standalone%20cli-tautology%20check-blue)](#standalone-cli)

**Static AST auditing `pytest` plugin and standalone CLI (`tautology check`) to detect tautological, assertion-free, mock-echo, and low-signal tests.**

`pytest-tautology` parses test files once using Python's standard-library `ast` module and audits them in milliseconds—with **zero runtime test-execution overhead** and **zero non-pytest runtime dependencies**. It outputs concise terminal diagnostics, token-optimized JSON for self-healing coding-agent loops, and SARIF 2.1.0 for GitHub Code Scanning.

---

## Why `pytest-tautology`?

AI coding agents and rushed PRs routinely produce "green-wash" tests that pass CI while verifying almost nothing:

- **Assertion-free tests (`TAU001`)** — functions that call code for coverage without asserting any behavior or exception.
- **Tautological assertions (`TAU002`)** — `assert True`, `assert x == x`, `assert len(items) >= 0`, or `assert cond or True`.
- **Vacuous existence checks (`TAU003`)** — tests whose only assertions are `assert result is not None`, `isinstance(...)`, or bare truthiness.
- **Mock echoes (`TAU004`)** — configuring `Mock(return_value=100)` or `patch(..., return_value=100)` and asserting the mock returned `100`.
- **Patch explosion (`TAU005`)** — tests wired up with excessive patches or monkeypatches that test mock plumbing instead of real behavior.
- **SUT self-mocking (`TAU006`)** — `test_calculate_tax` patching `calculate_tax` itself.
- **Swallowed or broad exceptions (`TAU007`)** — `try ... except Exception: pass` or unverified `pytest.raises(Exception)`.
- **Mirrored production logic (`TAU008`)** — high cyclomatic complexity in test bodies suggesting re-implemented business logic.

---

## Installation

```bash
pip install pytest-tautology
```

Or with [`uv`](https://docs.astral.sh/uv/):

```bash
uv add --dev pytest-tautology
```

Requires **Python 3.10+** and **`pytest>=8.0`** (tested on Python 3.10, 3.11, 3.12, 3.13 and pytest 8 & 9+).

---

## Quick Start

### As a `pytest` plugin

Run static auditing alongside your test suite:

```bash
pytest --tautology
```

Run static auditing **only** without executing any tests (ideal for fast CI gates and pre-commit):

```bash
pytest --tautology-only
```

Audit only tests modified in your current branch / working tree:

```bash
pytest --tautology-only --tautology-diff --tautology-base origin/main
```

### As a standalone CLI

```bash
tautology check tests/
```

Audit only changed tests against `origin/main` and write an agent-ready JSON report:

```bash
tautology check --diff --base origin/main --json .tautology.json
```

---

## AST Detection Rules (`TAU001`–`TAU008`)

| Rule | Name | Default Severity | What It Detects | Built-In False-Positive Guards |
| :--- | :--- | :---: | :--- | :--- |
| **`TAU001`** | `assertion-free-test` | `error` | Tests with zero `assert`, `pytest.raises`, `pytest.warns`, `pytest.fail`, `pytest.deprecated_call`, `pytest.skip`, `pytest.xfail`, `*.assert_*`, `self.assert*`, or configured assertion helpers. | Recognizes `assert_*` / `verify_*` / `check_*` (configurable via `assertion_helper_prefixes`), `mock.assert_called*`, `unittest`-style `self.assert*`, and skips `@pytest.mark.skip` / `@pytest.mark.xfail`. |
| **`TAU002`** | `tautological-assertion` | `error` | Unconditionally true assertions: `assert True` (truthy constants), `assert not False`, `assert 1 == 1`, `assert x == x` / `x is x` / `x <= x` / `x >= x`, `assert len(x) >= 0` / `0 <= len(x)` / `len(x) > -1`, `assert ... or True`, and tautological links in chained comparisons. | Never flags `assert False` (intentional failure sentinel); avoids flagging side-effecting function/method calls in self-comparisons (`f() == f()`). |
| **`TAU003`** | `vacuous-existence-check` | `warning` | Tests with `>= 1` `assert`, zero `pytest.raises` / `pytest.warns` / assertion helpers, where **every** assertion is solely `x is not None` (`None is not x`), `isinstance(x, ...)`, `hasattr(x, ...)`, `callable(x)`, or bare name/attribute/subscript truthiness. | Silenced if any concrete value/state assertion or `pytest.raises`/`warns` is present; automatically skipped on `@pytest.mark.smoke` tests. |
| **`TAU004`** | `mock-echo` | `error` | Direct calls to a configured `Mock`/`MagicMock`/`AsyncMock`, `patch(..., return_value=V)`, `mocker.patch(..., return_value=V)`, or `monkeypatch.setattr(..., lambda ...: V)` asserted equal (`==` / `is`) to `V`. | Does not flag when the mock is passed into a real SUT call that transforms or orchestrates it, when `side_effect` is used, or when verifying call arguments (`assert_called_with`). |
| **`TAU005`** | `patch-explosion` | `warning` | Tests containing more patch/monkeypatch sites (`@patch`, `with patch`, `mocker.patch`/`spy`, `monkeypatch.setattr`/`setitem`/`delattr`) than `max_mocks` (default: `3`). | Configurable threshold via `--tautology-max-mocks` / `--max-mocks` or `pyproject.toml`. |
| **`TAU006`** | `sut-self-mocking` | `error` | Patching or monkeypatching the exact symbol under test (e.g., `test_calculate_tax` patching `"billing.calculate_tax"` or `patch.object(TaxService, "calculate_tax")`). | Exact subject-name match (`test_name.removeprefix("test_") == target_symbol`); patching collaborator dependencies does not trigger. |
| **`TAU007`** | `broad-exception` | `warning` | `try ... except [Exception\|BaseException\|bare]:` handlers with no `assert`, `raise`, `pytest.fail`, or assertion helper; or `pytest.raises(Exception)` / `BaseException` without `match=` and without inspecting `as exc_info`. | Allows `pytest.raises(SpecificError)` without `match=`, handlers that re-raise or assert, and `pytest.raises(Exception, match=...)` or `as exc_info` inspection. |
| **`TAU008`** | `mirrored-logic` | `info` | Test bodies with McCabe cyclomatic complexity `> 4` (branching, loops, handlers, conditional expressions, refutable/guarded `match` cases, and compound boolean conditions inside control flow, including branching inside nested helpers). | Excludes `with` context managers, comprehensions, branchless nested functions/stubs, irrefutable wildcard `case _:`, and `@pytest.mark.parametrize` decorators. |

---

## Pytest CLI Flags

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--tautology` | `False` | Run static AST audit alongside normal test execution. |
| `--tautology-only` | `False` | Run static AST audit without executing tests; exits `0` when clean (avoids pytest's exit code `5`) and `1` when findings meet `--tautology-fail-on`. |
| `--tautology-diff` | `False` | Restrict audit to tests changed in the current git diff (also activates auditing). |
| `--tautology-base REF` | `origin/main` | Base git ref for `--tautology-diff`. |
| `--tautology-fail-on LEVEL` | `error` | Minimum severity to fail the session: `error`, `warning`, `info`, or `none`. |
| `--tautology-max-mocks INT` | `3` | Maximum patch/monkeypatch sites per test before `TAU005` fires. |
| `--tautology-select RULES` | all rules | Comma-separated rule IDs to enable (e.g., `TAU001,TAU004`). |
| `--tautology-ignore RULES` | none | Comma-separated rule IDs to ignore (e.g., `TAU008`). |
| `--tautology-json PATH` | none | Write token-optimized agent JSON report to `PATH`. |
| `--tautology-sarif PATH` | none | Write SARIF 2.1.0 report to `PATH`. |

---

## Standalone CLI

The `tautology` console script audits test files or directories without invoking pytest collection:

```bash
tautology check [PATH ...] [OPTIONS]
```

| Option | Default | Description |
| :--- | :--- | :--- |
| `PATH ...` | current dir (or git root with `--diff`) | Explicit `.py` files or directories (discovers `test_*.py` and `*_test.py`). |
| `--diff` | `False` | Restrict audit to tests changed in the current git diff. |
| `--base REF` | `origin/main` | Base git ref for `--diff`. |
| `--fail-on LEVEL` | `error` | Minimum severity to exit non-zero: `error`, `warning`, `info`, or `none`. |
| `--max-mocks INT` | `3` | Maximum patch/monkeypatch sites per test before `TAU005` fires. |
| `--select RULES` | all rules | Comma-separated rule IDs to enable. |
| `--ignore RULES` | none | Comma-separated rule IDs to ignore. |
| `--json PATH` | none | Write token-optimized agent JSON report to `PATH`. |
| `--sarif PATH` | none | Write SARIF 2.1.0 report to `PATH`. |
| `--config PATH` | auto-discovered | Explicit path to a `pyproject.toml` configuration file. |

Exit codes: `0` (clean / below `--fail-on`), `1` (findings met `--fail-on`), `2` (usage, config, path, or git error).

---

## `pyproject.toml` Configuration

`pytest-tautology` automatically walks upward to locate `pyproject.toml` and loads `[tool.pytest-tautology]`. Both `snake_case` and `kebab-case` keys are accepted; CLI flags override file settings.

```toml
[tool.pytest-tautology]
fail_on = "error"                                   # "error" | "warning" | "info" | "none"
max_mocks = 3                                       # TAU005 patch/monkeypatch threshold
select = ["TAU001", "TAU002", "TAU004", "TAU006"]   # optional subset of rules
ignore = ["TAU008"]                                 # rules to suppress globally
assertion_helper_prefixes = ["assert_", "verify_", "check_"]
exclude = ["tests/legacy/**", "**/test_generated_*.py"]
diff = false
base = "origin/main"
json_path = "reports/tautology.json"
sarif_path = "reports/tautology.sarif"
```

---

## Inline & Marker Suppressions

Suppress false positives at the line level or function level without disabling rules globally.

### Inline comments

Place `# tautology: ignore` on either the **finding's line** or the test's **`def` line**:

```python
def test_smoke_boot():  # tautology: ignore[TAU001]
    boot_application()


def test_legacy_adapter():
    assert adapter is not None  # tautology: ignore[TAU003]


def test_multiple_rules():  # tautology: ignore[TAU005, TAU008]
    ...


def test_ignore_all():  # tautology: ignore
    ...
```

### Pytest marker

`pytest-tautology` registers the `tautology_ignore` marker automatically (compatible with `--strict-markers`):

```python
import pytest


@pytest.mark.tautology_ignore("TAU005")
def test_orchestrator_wiring():
    ...


@pytest.mark.tautology_ignore("TAU001", "TAU008")
def test_custom_harness():
    ...


@pytest.mark.tautology_ignore
def test_unrestricted():
    ...
```

---

## Worktree-Safe Git Diff Scoping

Use `--tautology-diff` (pytest) or `--diff` (CLI) to audit only tests touched in your PR or local changes—without getting blocked by legacy test debt.

- Resolves repository root safely inside **git worktrees** via `git rev-parse --show-toplevel` and `git merge-base`.
- Covers **committed PR changes** (`merge-base..HEAD`), **staged & unstaged working-tree edits**, and **untracked test files**.
- Maps changed diff hunks to overlapping test function line ranges (`start_line` through `end_line`), including decorators.

```bash
# Audit only newly added or modified tests against origin/main
pytest --tautology-only --tautology-diff --tautology-base origin/main
```

---

## Agent-Ready JSON & SARIF 2.1.0 Reporting

### Agent-Ready JSON (`--tautology-json` / `--json`)

Designed to feed directly into self-healing AI coding-agent loops with compact, actionable remediation hints:

```json
{
  "integrity_score": 60,
  "files_scanned": 1,
  "findings": [
    {
      "rule_id": "TAU004",
      "severity": "error",
      "file": "tests/test_billing.py",
      "line": 12,
      "test": "test_fetch_rate",
      "message": "Assertion compares direct mock call 'client.get_rate()' against its configured return value (42).",
      "remediation_hint": "Pass the mock into the system under test and assert on transformed output or interaction arguments instead of echoing the mock's return_value."
    }
  ]
}
```

### SARIF 2.1.0 (`--tautology-sarif` / `--sarif`)

Generates standard SARIF v2.1.0 (`https://json.schemastore.org/sarif-2.1.0.json`) ready for GitHub Code Scanning:

```yaml
- name: Audit test integrity
  run: tautology check tests/ --sarif tautology.sarif --fail-on error

- name: Upload SARIF to GitHub Code Scanning
  if: always()
  uses: github/codeql-action/upload-sarif@v3
  with:
    sarif_file: tautology.sarif
```

---

## Test Integrity Score (0–100)

Every audit computes a deterministic per-file and suite-wide **Test Integrity Score**:

- Each test starts at **`100`** points.
- Deductions per finding: **`-40`** per `error`, **`-15`** per `warning`, **`-5`** per `info` (clamped to `[0, 100]`).
- Per-file score is the rounded mean of its tests; suite score is the rounded mean of all scanned tests.
- Suite score is **`100`** when there are zero findings (or zero tests), and capped at **`99`** whenever at least one finding exists.

Example terminal summary:

```text
pytest-tautology static audit
tests/test_billing.py:12 [TAU004] (error) test_fetch_rate: Assertion compares direct mock call 'client.get_rate()' against its configured return value (42).
  Hint: Pass the mock into the system under test and assert on transformed output or interaction arguments instead of echoing the mock's return_value.
Test Integrity Score: 60/100 (1 files, 1 tests, 1 errors, 0 warnings, 0 info)
```

---

## Development & Verification

```bash
uv sync --all-extras
uv run ruff check src tests
uv run ruff format --check src tests
uv run ty check src
uv run coverage run --source=src/pytest_tautology -m pytest -v
uv run coverage report --show-missing --fail-under=90
uv build && uvx twine check --strict dist/*
```

---

## License

Licensed under the [Apache License 2.0](https://github.com/jasonwmcswain/pytest-tautology/blob/main/LICENSE).
