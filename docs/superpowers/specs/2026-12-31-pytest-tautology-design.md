# `pytest-tautology` Design Specification (v1.0.1)

**Date:** 2026-12-31  
**Status:** Approved  
**Initial Release Version:** `1.0.1`  
**License:** Apache-2.0

## 1. Intent & Why

AI coding agents and hurried contributors frequently generate "green-wash" tests: tests with no assertions, tautological assertions (`assert True`, `assert x == x`), vacuous existence checks (`assert result is not None`), mock echoes (`Mock(return_value=100)` asserted against `100`), SUT self-mocking (`test_calculate_tax` patching `calculate_tax`), swallowed exceptions, or re-implemented production logic. These tests turn CI green while masking regressions and inflating runtime.

`pytest-tautology` is a static AST auditing pytest plugin and standalone CLI (`tautology check`) that inspects test ASTs in milliseconds during pytest collection or pre-commit/CI—with zero runtime test-execution overhead and zero non-pytest runtime dependencies—returning concise terminal output, token-optimized JSON for self-healing agent loops, and SARIF 2.1.0 for GitHub Code Scanning.

## 2. Goals, Non-Goals, and Constraints

### Goals
- **Full v1.0.1 rule set:** Implement all 8 deterministic AST rules (`TAU001`–`TAU008`) with built-in false-positive guards.
- **Full reporter suite:** Terminal summary, agent-ready JSON (`--tautology-json`), and SARIF 2.1.0 (`--tautology-sarif`).
- **Dual entry points:** `pytest11` plugin (`--tautology`, `--tautology-only`, etc.) and standalone CLI (`tautology check`).
- **Worktree-safe git diff scoping:** `--tautology-diff` / `--diff` using `git rev-parse --show-toplevel` and `git merge-base`, supporting committed PR diffs, staged/unstaged changes, and untracked test files.
- **Suppressions:** Line-level `# tautology: ignore[TAU00X]` (plus comma-separated lists and bare `# tautology: ignore`) and function-level `@pytest.mark.tautology_ignore("TAU00X")`.
- **Scoring:** Deterministic per-file and suite-wide Test Integrity Score (0–100).
- **Performance & quality:** Audit 1,000 test files in `< 500ms`; `< 2%` false-positive rate on real-world OSS test suites; `>= 90%` plugin code coverage; clean `ruff`, `ty`, and `twine check --strict`.

### Non-Goals
- Cross-file interprocedural taint tracking (strictly single-file / intra-function AST for speed and determinism).
- Runtime `sys.settrace` or monkeypatching test execution.
- Third-party runtime dependencies (such as Pydantic, Click, or Rich).

### Global Constraints
- **Python:** `>= 3.10` (tested on 3.10, 3.11, 3.12, 3.13).
- **Pytest:** `>= 8.0` (compatible with pytest 8 & 9+).
- **Runtime dependencies:** `pytest>=8.0` only (TOML loading uses stdlib `tomllib` on 3.11+, optional `tomli` if installed on 3.10, and a stdlib fallback parser for `[tool.pytest-tautology]` so standalone usage works even without `tomli`).
- **Tooling:** `uv`, `ruff` (lint + format + Bandit `S` rules), `ty`, `pytest`, `coverage[toml]`.
- **Typing:** PEP 561 (`py.typed`), clean `ty check src`.
- **Coverage floor:** `>= 90%` on `src/pytest_tautology`.

## 3. Architecture & Approaches

### Approaches Considered
1. **Runtime instrumentation (`sys.settrace` / mock wrappers):** High runtime overhead, cannot run statically in `--tautology-only` or pre-commit without executing tests. Rejected.
2. **External linter plugin (Ruff/Flake8 plugin):** Cannot hook into pytest collection, markers (`@pytest.mark.smoke`, `@pytest.mark.tautology_ignore`), or pytest terminal summary natively. Rejected.
3. **Modular monolith static AST engine (`ast` stdlib) with protocol-bounded rules and thin pytest/CLI adapters (Selected):** Single-pass `ast.parse` per file shared across all rules via `ParsedTestContext`, zero external runtime deps, sub-500ms for 1,000 files, clean separation between core engine, rules, git diffing, reporters, pytest hooks, and CLI.

### Package Layout
```text
src/pytest_tautology/
├── __init__.py         # Package metadata (__version__ = "1.0.1") and public exports
├── py.typed            # PEP 561 typing marker
├── plugin.py           # pytest11 entry point & hook lifecycle
├── cli.py              # Standalone CLI (`tautology check`)
├── config.py           # Frozen dataclass config + pyproject.toml loader
├── git_diff.py         # Worktree-safe git diff & hunk line-range resolver
├── core/
│   ├── __init__.py
│   ├── context.py      # ParsedTestContext & single-pass AST extractor
│   ├── protocol.py     # Severity, Finding, TautologyRule Protocol
│   ├── engine.py       # Rule registry, file/node runner, suppression parser
│   └── scoring.py      # Per-file and suite-wide Test Integrity Score (0–100)
├── rules/
│   ├── __init__.py     # Built-in rule registration (TAU001–TAU008)
│   ├── assertions.py   # TAU001, TAU002, TAU003, TAU007
│   └── mocking.py      # TAU004, TAU005, TAU006, TAU008
└── reporters/
    ├── __init__.py
    ├── terminal.py     # Concise pytest/CLI terminal summary
    ├── json_agent.py   # Token-optimized JSON payload for coding agents
    └── sarif.py        # SARIF 2.1.0 for GitHub Code Scanning / CI gates
```

## 4. Core Contracts & Detailed Design

### 4.1 Protocol (`core/protocol.py`)
```python
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    from pytest_tautology.core.context import ParsedTestContext

Severity = Literal["error", "warning", "info"]

@dataclass(frozen=True, slots=True)
class Finding:
    rule_id: str
    severity: Severity
    file_path: str
    line: int
    test_name: str
    message: str
    remediation_hint: str

class TautologyRule(Protocol):
    rule_id: str
    default_severity: Severity
    def check(self, ctx: "ParsedTestContext") -> list[Finding]: ...
```

### 4.2 Configuration (`config.py`)
- Frozen dataclass `TautologyConfig(slots=True)` with fields:
  - `fail_on: Literal["error", "warning", "info", "none"] = "error"`
  - `max_mocks: int = 3`
  - `select: tuple[str, ...] | None = None`
  - `ignore: tuple[str, ...] = ()`
  - `assertion_helper_prefixes: tuple[str, ...] = ("assert_", "verify_", "check_")`
  - `exclude: tuple[str, ...] = ()`
  - `diff: bool = False`
  - `base: str = "origin/main"`
  - `json_path: str | None = None`
  - `sarif_path: str | None = None`
- Loads `[tool.pytest-tautology]` from `pyproject.toml` (walking up from target/cwd if not explicitly given), then applies CLI overrides.

### 4.3 AST Context (`core/context.py`)
- Parses each file once via `ast.parse(source, filename=str(path))`.
- Extracts top-level `def test_*` / `async def test_*` and methods `def test_*` / `async def test_*` on `class Test*`.
- Records `decorators`, `fixture_args` (excluding `self`/`cls`), `imports` (module-level alias -> qualified name), `assertions` (direct test-body `ast.Assert` nodes), `patch_calls` (`PatchSite` records for `@patch`, `with patch`, `mocker.patch`, `mocker.spy`, `monkeypatch.setattr`/`setitem`/`delattr`), `start_line` (earliest decorator or def line), `end_line`.
- Gracefully skips files with `SyntaxError` or `OSError` (never crashes collection).

### 4.4 Rules (`TAU001`–`TAU008`)
- **TAU001 (Assertion-Free Test, `error`):** Flags tests with zero `ast.Assert`, `pytest.raises`, `pytest.warns`, `pytest.fail`, `pytest.deprecated_call`, `pytest.skip`, `pytest.xfail`, `*.assert_*`, `self.assert*`, or helper calls matching `config.assertion_helper_prefixes`. Also ignores tests decorated with `@pytest.mark.skip` or `@pytest.mark.xfail`.
- **TAU002 (Tautological Assertion, `error`):** Flags `assert True` (truthy `ast.Constant` literals, never `assert False`), `assert not False`, `assert 1 == 1` / identical constant comparisons, `assert x == x` / `assert x is x` / `assert x <= x` / `assert x >= x` (identical `ast.dump` on both sides of `Eq`/`Is`/`LtE`/`GtE`), `assert len(x) >= 0` / `assert 0 <= len(x)` / `assert len(x) > -1`, and `assert ... or True`. Handles chained comparisons pairwise.
- **TAU003 (Vacuous Existence Check, `warning`):** Fires when a test has `>= 1` `ast.Assert`, zero `pytest.raises`/`pytest.warns`/assertion-helper calls, and every `ast.Assert` is solely `x is not None` (or `None is not x`), `isinstance(x, ...)`, `hasattr(x, ...)`, `callable(x)`, or bare `ast.Name`/`ast.Attribute`/`ast.Subscript` truthiness. Skipped when decorated with `@pytest.mark.smoke`.
- **TAU004 (Mock Echo, `error`):** Tracks `Mock`/`MagicMock`/`AsyncMock` `return_value=V`, `m.return_value = V`, `patch(..., return_value=V)`, `mocker.patch(..., return_value=V)`, and `monkeypatch.setattr(..., lambda ...: V)` bindings within the test function. Flags when a direct call to the mock or directly patched symbol is asserted equal (`==` / `is`) to `V` without non-mocked transformation or state verification.
- **TAU005 (Patch Explosion, `warning`):** Counts all patch/monkeypatch sites (`@patch`, `with patch`, `mocker.patch`/`spy`, `monkeypatch.setattr`/`setitem`/`delattr`) in a test; flags when `count > config.max_mocks` (default `3`).
- **TAU006 (SUT Self-Mocking, `error`):** Extracts target symbol name from `patch("pkg.mod.func")`, `patch.object(Obj, "func")`, `mocker.patch(...)`, `monkeypatch.setattr(...)`. Flags when target symbol matches exact test subject name (`test_name.removeprefix("test_") == target_symbol`).
- **TAU007 (Swallowed / Broad Exception, `warning`):** Flags `try: ... except [Exception|BaseException|bare]:` blocks whose handler body contains no `assert`, `raise`, `pytest.fail`, or assertion helper call; and flags `pytest.raises(Exception)` / `pytest.raises(BaseException)` without `match=` and without inspecting the `as exc_info` target. Allows `pytest.raises(SpecificError)` without `match=`.
- **TAU008 (Mirrored Logic, `info`):** Computes test-body McCabe cyclomatic complexity (base 1; `+1` per `If`, `For`, `AsyncFor`, `While`, `ExceptHandler`, `IfExp`, refutable/guarded `match_case`, and extra `BoolOp` operands inside control-flow test conditions — traversing into nested `FunctionDef`/`AsyncFunctionDef` bodies without penalizing branchless helper definitions; excludes `with` blocks, comprehensions, irrefutable wildcard `case _:`, and `@pytest.mark.parametrize` decorators). Flags when `complexity > 4`.

### 4.5 Suppressions & Scoring
- **Inline comments:** `# tautology: ignore[TAU005]`, `# tautology: ignore[TAU001, TAU004]`, or bare `# tautology: ignore` on either the finding's line or the test's `def` line.
- **Markers:** `@pytest.mark.tautology_ignore("TAU005")`, `@pytest.mark.tautology_ignore("TAU001", "TAU004")`, or bare `@pytest.mark.tautology_ignore`.
- **Scoring (`core/scoring.py`):** Per-test score starts at `100`, deducts `40` per `error`, `15` per `warning`, `5` per `info`, clamped to `[0, 100]`. File score is rounded mean of its tests; suite score is rounded mean of all scanned tests (capped at `99` whenever any finding exists; `100` when 0 findings or 0 tests).

### 4.6 Pytest Integration & CLI
- **Pytest flags:** `--tautology`, `--tautology-only`, `--tautology-diff`, `--tautology-base`, `--tautology-fail-on`, `--tautology-max-mocks`, `--tautology-select`, `--tautology-ignore`, `--tautology-json`, `--tautology-sarif`.
- **`--tautology-only`:** Audits collected items, clears `items[:]` so no tests execute, writes configured reports, and sets `session.exitstatus = ExitCode.TESTS_FAILED (1)` if findings meet `--tautology-fail-on`, else `ExitCode.OK (0)` (preventing pytest's `NO_TESTS_COLLECTED` exit code `5`).
- **Standalone CLI:** `tautology check [PATHS...] [--diff] [--base REF] [--fail-on LEVEL] [--max-mocks INT] [--select RULES] [--ignore RULES] [--json PATH] [--sarif PATH] [--config PATH]`.

### 4.7 Reporters
- **Terminal:** Summary banner, per-finding line (`file:line [RULE] (severity) test_name: message` + indented `Hint: ...`), and `Test Integrity Score: XX/100 (N files, M tests, E errors, W warnings, I info)`.
- **Agent JSON:** Exact top-level keys `integrity_score`, `files_scanned`, `findings` (each with `rule_id`, `severity`, `file`, `line`, `test`, `message`, `remediation_hint`).
- **SARIF 2.1.0:** Standard `$schema`, `version: "2.1.0"`, `runs[0]` with `tool.driver.rules` and `results`.
