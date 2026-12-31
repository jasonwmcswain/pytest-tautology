# `pytest-tautology` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build and release `pytest-tautology` v1.0.1 — a zero-external-dependency static AST auditing pytest plugin and standalone CLI (`tautology check`) that detects green-wash tests (`TAU001`–`TAU008`), supports worktree-safe git diff scoping, inline/marker suppressions, integrity scoring, and terminal/JSON/SARIF 2.1.0 reporting.

**Architecture:** Modular monolith under `src/pytest_tautology/` with strict protocol boundaries (`core/protocol.py`), single-pass AST parsing per file (`core/context.py`), pure-function deterministic AST rules (`rules/assertions.py`, `rules/mocking.py`), a central rule/suppression engine (`core/engine.py`), worktree-safe git diff resolution (`git_diff.py`), three reporters (`reporters/`), and thin adapters for `pytest11` (`plugin.py`) and the CLI (`cli.py`).

**Tech Stack:** Python 3.10+, stdlib `ast` / `argparse` / `json` / `subprocess` / `tomllib`, `pytest >= 8.0`, `uv`, `ruff`, `ty`, `coverage[toml]`, `hatchling`.

**Spec:** `docs/superpowers/specs/2026-12-31-pytest-tautology-design.md`

## Global Constraints

- Initial package version MUST be `1.0.1` (`pyproject.toml` and `pytest_tautology.__version__`).
- Python `>= 3.10`, `pytest >= 8.0`; runtime dependencies in `pyproject.toml` MUST be `["pytest>=8.0"]` only (no Pydantic, Click, Rich, or other third-party runtime deps; Python 3.10 TOML loading falls back from `tomllib` -> `tomli` -> stdlib subset parser).
- PEP 561 typed package (`src/pytest_tautology/py.typed`), clean `uv run ty check src`, clean `uv run ruff check src tests` (rules `E,F,I,UP,B,SIM,W,S`), clean `uv run ruff format --check src tests`.
- Test coverage MUST be `>= 90%` on `src/pytest_tautology`.
- Core contracts in `core/protocol.py` MUST match spec verbatim: `Severity = Literal["error", "warning", "info"]`, frozen slotted `Finding(rule_id, severity, file_path, line, test_name, message, remediation_hint)`, and `TautologyRule(Protocol)` with `rule_id`, `default_severity`, `check(ctx: ParsedTestContext) -> list[Finding]`.
- Agent JSON payload MUST match exact top-level keys `integrity_score`, `files_scanned`, `findings` and per-finding keys `rule_id`, `severity`, `file`, `line`, `test`, `message`, `remediation_hint`.
- All 8 rules `TAU001`–`TAU008` MUST be implemented with their exact rule IDs, default severities (`TAU001`=error, `TAU002`=error, `TAU003`=warning, `TAU004`=error, `TAU005`=warning, `TAU006`=error, `TAU007`=warning, `TAU008`=info), and false-positive guards.
- Performance target: audit 1,000 test files in `< 500ms`.

## Review Focus

1. `--tautology-only` clearing `items[:]` in `pytest_collection_modifyitems` triggers pytest `ExitCode.NO_TESTS_COLLECTED` (5) unless overridden in `pytest_sessionfinish` to `ExitCode.OK` (0) when no failing findings exist — pinned in Task 7 (`test_plugin.py`).
2. Test files containing `SyntaxError` or unreadable UTF-8 bytes must not crash pytest collection or CLI scans — pinned in Task 2 (`test_context.py`).
3. `assert False` (unconditional failure) and `assert x != x` (NaN check) must NOT be falsely flagged by `TAU002`, and `assert is_valid(x)` (boolean predicate call) must NOT be falsely flagged by `TAU003` — pinned in Task 3 (`test_rules_assertions.py`).
4. Git worktree checkouts (where `.git` is a file pointing to a linked worktree) and repos with untracked/staged/unstaged/committed changes or missing `origin/main` ref must resolve diffs cleanly without crashing — pinned in Task 5 (`test_git_diff.py`).
5. Inline `# tautology: ignore[TAU00X]` placed on the `def test_...` line (not just the offending statement line) AND `@pytest.mark.tautology_ignore("TAU00X")` must both suppress findings cleanly without requiring `--strict-markers` workarounds — pinned in Task 5 (`test_engine.py`) and Task 7 (`test_plugin.py`).

---

### Task 1: Project Scaffolding, Core Protocol (`core/protocol.py`), and Config (`config.py`)

**Files:**
- Create: `pyproject.toml`
- Create: `src/pytest_tautology/__init__.py`
- Create: `src/pytest_tautology/py.typed`
- Create: `src/pytest_tautology/core/__init__.py`
- Create: `src/pytest_tautology/core/protocol.py`
- Create: `src/pytest_tautology/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Consumes: none (foundation task).
- Produces:
  - `pytest_tautology.__version__: str` (`"1.0.1"`)
  - `pytest_tautology.core.protocol`: `Severity`, `SEVERITY_RANK: dict[Severity, int]`, `FailOnLevel = Literal["error", "warning", "info", "none"]`, `Finding`, `TautologyRule`
  - `pytest_tautology.config`: `KNOWN_RULE_IDS: frozenset[str]`, `TautologyConfig`, `load_config(pyproject_path: Path | None = None, start_dir: Path | None = None, overrides: Mapping[str, object] | None = None) -> TautologyConfig`, `parse_rule_list(raw: str | Sequence[str] | None) -> tuple[str, ...] | None`

- [ ] **Step 1: Create `pyproject.toml`, package markers, and sync dev environment with `uv`**

Create `pyproject.toml` with `name = "pytest-tautology"`, `version = "1.0.1"`, `requires-python = ">=3.10"`, `dependencies = ["pytest>=8.0"]`, `dev` optional deps (`pytest-cov>=5.0`, `coverage[toml]>=7.6`, `ruff>=0.8`, `ty>=0.0.1a1`, `build>=1.2`, `twine>=5.0`), entry points `pytest11.tautology = "pytest_tautology.plugin"` and `scripts.tautology = "pytest_tautology.cli:main"`, hatchling wheel config for `src/pytest_tautology`, ruff rules `["E", "F", "I", "UP", "B", "SIM", "W", "S"]` (per-file-ignores `"tests/**" = ["S101", "S603", "S607"]`), pytest `testpaths = ["tests"]` + `addopts = "-ra --strict-markers"`, and coverage `source = ["src/pytest_tautology"]`, `fail_under = 90`. Create empty `src/pytest_tautology/py.typed`, `src/pytest_tautology/__init__.py` (`__version__ = "1.0.1"`), and `src/pytest_tautology/core/__init__.py`. Run `uv sync --all-extras`.

- [ ] **Step 2: Write failing tests in `tests/test_config.py`**

```python
from pathlib import Path
import pytest
from pytest_tautology import __version__
from pytest_tautology.config import TautologyConfig, load_config, _parse_minimal_toml
from pytest_tautology.core.protocol import Finding, SEVERITY_RANK

def test_version_and_finding_contract() -> None:
    assert __version__ == "1.0.1"
    f = Finding(
        rule_id="TAU004",
        severity="error",
        file_path="tests/test_a.py",
        line=10,
        test_name="test_x",
        message="msg",
        remediation_hint="hint",
    )
    assert f.rule_id == "TAU004"
    assert SEVERITY_RANK["error"] > SEVERITY_RANK["warning"] > SEVERITY_RANK["info"]

def test_default_config() -> None:
    cfg = TautologyConfig()
    assert cfg.fail_on == "error"
    assert cfg.max_mocks == 3
    assert cfg.select is None
    assert cfg.ignore == ()
    assert cfg.assertion_helper_prefixes == ("assert_", "verify_", "check_")
    assert cfg.base == "origin/main"

def test_load_config_from_pyproject_and_cli_overrides(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[tool.pytest-tautology]\n'
        'fail_on = "warning"\n'
        'max_mocks = 5\n'
        'select = ["TAU001", "TAU004"]\n'
        'ignore = ["TAU008"]\n'
        'assertion_helper_prefixes = ["assert_", "verify_"]\n'
        'exclude = ["tests/legacy/**"]\n',
        encoding="utf-8",
    )
    cfg = load_config(pyproject_path=pyproject, overrides={"fail_on": "error", "max_mocks": 2})
    assert cfg.fail_on == "error"
    assert cfg.max_mocks == 2
    assert cfg.select == ("TAU001", "TAU004")
    assert cfg.ignore == ("TAU008",)
    assert cfg.assertion_helper_prefixes == ("assert_", "verify_")
    assert cfg.exclude == ("tests/legacy/**",)

def test_minimal_toml_fallback_parser() -> None:
    text = (
        '[tool.other]\nfoo = "bar"\n'
        '[tool.pytest-tautology]\n'
        'fail_on = "info" # comment\n'
        'max_mocks = 4\n'
        'diff = true\n'
        'select = ["TAU001", "TAU002"]\n'
    )
    parsed = _parse_minimal_toml(text)
    assert parsed["tool"]["pytest-tautology"]["fail_on"] == "info"
    assert parsed["tool"]["pytest-tautology"]["max_mocks"] == 4
    assert parsed["tool"]["pytest-tautology"]["diff"] is True
    assert parsed["tool"]["pytest-tautology"]["select"] == ["TAU001", "TAU002"]

def test_invalid_config_values_raise(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="fail_on"):
        load_config(start_dir=tmp_path, overrides={"fail_on": "fatal"})
    with pytest.raises(ValueError, match="max_mocks"):
        load_config(start_dir=tmp_path, overrides={"max_mocks": -1})
    with pytest.raises(ValueError, match="Unknown rule"):
        load_config(start_dir=tmp_path, overrides={"select": "TAU999"})
```

- [ ] **Step 3: Run test to verify it fails**

Run: `uv run pytest tests/test_config.py -v`
Expected: FAIL with `ModuleNotFoundError` / `ImportError`.

- [ ] **Step 4: Implement `core/protocol.py` and `config.py`**

Implement `Severity`, `FailOnLevel`, `SEVERITY_RANK`, `Finding`, and `TautologyRule` in `src/pytest_tautology/core/protocol.py`.
Implement `KNOWN_RULE_IDS` (`TAU001`..`TAU008`), `TautologyConfig`, `parse_rule_list`, `_load_toml_file` (trying `tomllib`, then `tomli`, then `_parse_minimal_toml`), `_find_pyproject(start_dir)`, and `load_config` in `src/pytest_tautology/config.py`. Validate `fail_on`, `max_mocks >= 0`, and rule IDs against `KNOWN_RULE_IDS`.

- [ ] **Step 5: Verify tests, ruff, and ty pass**

Run: `uv run pytest tests/test_config.py -v && uv run ruff check src tests && uv run ty check src`
Expected: All pass with 0 errors.

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml src/pytest_tautology tests/test_config.py
git commit -m "feat: scaffold package, core protocol contracts, and config loader"
```

---

### Task 2: AST Context Extractor (`core/context.py`) and Integrity Scoring (`core/scoring.py`)

**Files:**
- Create: `src/pytest_tautology/core/context.py`
- Create: `src/pytest_tautology/core/scoring.py`
- Test: `tests/test_context.py`
- Test: `tests/test_scoring.py`

**Interfaces:**
- Consumes: `TautologyConfig` from `pytest_tautology.config`; `Finding`, `Severity` from `pytest_tautology.core.protocol`.
- Produces:
  - `pytest_tautology.core.context`:
    - `PatchSite(frozen=True, slots=True)`: `kind: Literal["decorator", "with", "mocker", "monkeypatch"]`, `target: str | None`, `symbol_name: str | None`, `line: int`, `node: ast.AST`, `bound_name: str | None`, `return_value_node: ast.expr | None`
    - `ParsedTestContext(frozen=True, slots=True)`: `file_path: str`, `test_name: str`, `qualname: str`, `node: ast.FunctionDef | ast.AsyncFunctionDef`, `source_lines: tuple[str, ...]`, `decorators: tuple[ast.expr, ...]`, `fixture_args: tuple[str, ...]`, `imports: dict[str, str]`, `assertions: tuple[ast.Assert, ...]`, `patch_calls: tuple[PatchSite, ...]`, `config: TautologyConfig`, `start_line: int`, `end_line: int`, methods `has_marker(name: str) -> bool`, `tautology_ignored_rules() -> set[str]`
    - `extract_test_contexts(file_path: str | Path, config: TautologyConfig, source: str | None = None) -> list[ParsedTestContext]`
  - `pytest_tautology.core.scoring`:
    - `SEVERITY_PENALTY: dict[Severity, int]` (`{"error": 40, "warning": 15, "info": 5}`)
    - `calculate_scores(test_keys: Sequence[tuple[str, str]], findings: Sequence[Finding]) -> tuple[int, dict[str, int]]` (returns `(suite_score, file_scores)`)

- [ ] **Step 1: Write failing tests in `tests/test_context.py` and `tests/test_scoring.py`**

In `tests/test_context.py`, test:
- Extracting top-level `def test_one`, `async def test_async`, and `class TestSuite` methods `def test_method` (while ignoring helper functions `def helper()` and non-Test classes).
- Capturing `fixture_args` (excluding `self`/`cls`), `imports` (`import os`, `from pkg.mod import fn as f`), `assertions` (only direct test-body asserts, not nested function asserts), `start_line` (includes decorator line) and `end_line`.
- Capturing `patch_calls` for `@patch("pkg.mod.fn", return_value=1)`, `with patch.object(Obj, "method", return_value=2) as m:`, `mocker.patch("a.b.c", return_value=3)`, `monkeypatch.setattr(mod, "fn", lambda: 4)`, `monkeypatch.setattr("pkg.mod.fn", fake)`.
- `has_marker("smoke")` and `tautology_ignored_rules()` for `@pytest.mark.tautology_ignore("TAU001", "TAU004")` and bare `@pytest.mark.tautology_ignore` (returns `{"*"}`).
- Review Focus #2: `SyntaxError` and invalid UTF-8 bytes in a file return `[]` without raising.

In `tests/test_scoring.py`, test:
- Empty test list -> `(100, {})`.
- Clean tests -> `100` suite score and `100` per file.
- 1 test with 1 error -> `60`; 1 test with 3 errors -> clamped at `0`.
- 100 tests with 1 info finding -> suite score capped at `99` (never `100` when findings exist).
- Per-file scores computed independently per `file_path`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_context.py tests/test_scoring.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `core/context.py` and `core/scoring.py`**

In `core/context.py`:
- Parse module once (`ast.parse`); handle `SyntaxError`, `UnicodeDecodeError`, `OSError` by returning `[]`.
- Extract module-level imports into `dict[str, str]`.
- Walk top-level statements and `class Test*` bodies for `test_*` functions/async functions.
- Collect direct assertions (walking body without descending into nested `FunctionDef`/`AsyncFunctionDef`/`ClassDef`).
- Collect `PatchSite` objects from decorators (`@patch`, `@mock.patch`, `@unittest.mock.patch`, `@patch.object`, `@patch.dict`, `@patch.multiple`), `with` items, and call expressions (`mocker.patch*`, `mocker.spy`, `monkeypatch.setattr`/`setitem`/`delattr`), resolving `target`, `symbol_name`, `bound_name` (mapping stacked `@patch` decorators bottom-to-top to positional non-self parameters!), and `return_value_node` (including `lambda` body for `monkeypatch.setattr(..., lambda ...: V)`).

In `core/scoring.py`:
- Implement `SEVERITY_PENALTY` and `calculate_scores(test_keys, findings)`.

- [ ] **Step 4: Run tests, ruff, and ty**

Run: `uv run pytest tests/test_context.py tests/test_scoring.py -v && uv run ruff check src tests && uv run ty check src`
Expected: All pass.

- [ ] **Step 5: Commit**

```bash
git add src/pytest_tautology/core/context.py src/pytest_tautology/core/scoring.py tests/test_context.py tests/test_scoring.py
git commit -m "feat: add single-pass AST context extractor and integrity scoring"
```

---

### Task 3: Assertion Rules (`rules/assertions.py` — TAU001, TAU002, TAU003, TAU007)

**Files:**
- Create: `src/pytest_tautology/rules/__init__.py`
- Create: `src/pytest_tautology/rules/assertions.py`
- Test: `tests/test_rules_assertions.py`

**Interfaces:**
- Consumes: `ParsedTestContext` from `pytest_tautology.core.context`; `Finding`, `Severity`, `TautologyRule` from `pytest_tautology.core.protocol`.
- Produces:
  - `AssertionFreeRule` (`TAU001`, `error`)
  - `TautologicalAssertionRule` (`TAU002`, `error`)
  - `VacuousExistenceRule` (`TAU003`, `warning`)
  - `BroadExceptionRule` (`TAU007`, `warning`)

- [ ] **Step 1: Write failing tests in `tests/test_rules_assertions.py`**

Cover true positives AND false positives for all 4 rules:
- **TAU001:**
  - TP: empty test (`pass`), test calling SUT with no assert, async test with no assert.
  - FP guards: test with `assert x == 1`, `with pytest.raises(ValueError): ...`, `with pytest.warns(UserWarning): ...`, `pytest.fail("x")`, `mock.assert_called_once()`, `self.assertEqual(a, b)`, custom helper `verify_invoice(inv)` / `assert_valid(x)` / `check_state(s)`, configurable prefix `validate_`, `@pytest.mark.skip`, `@pytest.mark.xfail`, `pytest.skip()`.
- **TAU002:**
  - TP: `assert True`, `assert 1`, `assert not False`, `assert 1 == 1`, `assert "a" == "a"`, `assert x == x`, `assert x is x`, `assert x <= x`, `assert x >= x`, `assert len(items) >= 0`, `assert 0 <= len(items)`, `assert len(items) > -1`, `assert cond or True`, chained `assert a == a == b`.
  - FP guards (Review Focus #3): `assert False` (unconditional fail), `assert x != x` (NaN check), `assert x == y`, `assert len(items) > 0`, `assert len(items) >= 1`, `assert a == b`.
- **TAU003:**
  - TP: only `assert result is not None`, only `assert None is not result`, only `assert isinstance(result, dict)`, only `assert result`, only `assert obj.attr`, multiple vacuous checks (`assert x is not None; assert isinstance(x, str)`).
  - FP guards (Review Focus #3): `@pytest.mark.smoke` skips TAU003; `assert is_valid(x)` (boolean call) is NOT vacuous; `assert x is not None` paired with `assert x.id == 1` is NOT vacuous; test with `pytest.raises` is NOT vacuous; test with 0 assertions is NOT flagged by TAU003 (owned by TAU001).
- **TAU007:**
  - TP: `try: work() except Exception: pass`, `try: work() except BaseException: ...`, bare `try: work() except: pass`, `with pytest.raises(Exception): work()`, `with pytest.raises(BaseException): work()`, `with pytest.raises((ValueError, Exception)): work()`, `with pytest.raises(Exception) as exc: work()` (never inspects `exc`).
  - FP guards: `with pytest.raises(ValueError): work()`, `with pytest.raises(CustomError): work()`, `with pytest.raises(Exception, match="boom"): work()`, `with pytest.raises(Exception) as exc: work(); assert "boom" in str(exc.value)`, `try: work() except Exception as e: assert "bad" in str(e)`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_rules_assertions.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `rules/assertions.py` and initial `rules/__init__.py`**

Implement `AssertionFreeRule`, `TautologicalAssertionRule`, `VacuousExistenceRule`, `BroadExceptionRule` adhering strictly to `TautologyRule`, each emitting descriptive `message` and actionable `remediation_hint` strings.

- [ ] **Step 4: Run tests, ruff, and ty**

Run: `uv run pytest tests/test_rules_assertions.py -v && uv run ruff check src tests && uv run ty check src`
Expected: All pass.

- [ ] **Step 5: Commit**

```bash
git add src/pytest_tautology/rules/__init__.py src/pytest_tautology/rules/assertions.py tests/test_rules_assertions.py
git commit -m "feat: implement assertion AST rules TAU001, TAU002, TAU003, TAU007"
```

---

### Task 4: Mocking & Complexity Rules (`rules/mocking.py` — TAU004, TAU005, TAU006, TAU008) & Full Registry

**Files:**
- Create: `src/pytest_tautology/rules/mocking.py`
- Modify: `src/pytest_tautology/rules/__init__.py`
- Test: `tests/test_rules_mocking.py`

**Interfaces:**
- Consumes: `ParsedTestContext`, `PatchSite` from `pytest_tautology.core.context`; `Finding`, `Severity`, `TautologyRule` from `pytest_tautology.core.protocol`.
- Produces:
  - `MockEchoRule` (`TAU004`, `error`)
  - `PatchExplosionRule` (`TAU005`, `warning`)
  - `SutSelfMockingRule` (`TAU006`, `error`)
  - `MirroredLogicRule` (`TAU008`, `info`)
  - `get_builtin_rules() -> list[TautologyRule]` and `RULE_METADATA: dict[str, tuple[str, Severity, str]]` in `src/pytest_tautology/rules/__init__.py`

- [ ] **Step 1: Write failing tests in `tests/test_rules_mocking.py`**

Cover true positives AND false positives for all 4 rules:
- **TAU004 (Mock Echo):**
  - TP: `m = Mock(return_value=100); res = m(); assert res == 100`; `m = MagicMock(); m.return_value = "ok"; assert m() == "ok"`; `with patch("pkg.calc", return_value=42) as m: assert m() == 42`; `mocker.patch("pkg.fetch", return_value={"a": 1}); res = fetch(); assert res == {"a": 1}`; `expected = {"id": 1}; m = Mock(return_value=expected); res = m(); assert res == expected`; `monkeypatch.setattr(mod, "fetch", lambda: 99); res = mod.fetch(); assert res == 99`.
  - FP guards: `m = Mock(return_value=10); res = add_five(m()); assert res == 15` (transformed value); `m = Mock(return_value=100); res = compute(m); assert res == 200`; `mocker.patch("pkg.db.get_user", return_value={"name": "Ada"}); res = format_user(1); assert res == "Ada"`; `m = Mock(return_value=1); res = m(); assert res == 1; assert service.calls == 1`? Wait: direct `m()` compared to its own `return_value=1` IS a mock echo even if other things exist, whereas `res = service.run()` where `db` mock returned `1` and `service.run` also has `db.assert_called_once_with(...)` should NOT false-positive! Test both cases explicitly.
- **TAU005 (Patch Explosion):**
  - TP: 4 combined `@patch`, `with patch`, `mocker.patch`, `monkeypatch.setattr` with default `max_mocks=3`.
  - FP guards: 3 patches with default `max_mocks=3` (boundary check: `>` not `>=`); 5 patches with `max_mocks=5`.
- **TAU006 (SUT Self-Mocking):**
  - TP: `test_calculate_tax` with `@patch("billing.tax.calculate_tax")`, `with patch.object(Engine, "calculate_tax")`, `mocker.patch("app.calculate_tax")`, `monkeypatch.setattr(tax, "calculate_tax", fake)`.
  - FP guards: `test_calculate_tax` patching `"billing.db.fetch_rate"` (dependency mock); `test_create_user_sends_email` patching `"mail.send_email"` (exact symbol match guard: `create_user_sends_email != send_email`).
- **TAU008 (Mirrored Logic):**
  - TP: test body with nested `for` + `if` + `elif` + `else` (cyclomatic complexity > 4); test defining an inner helper function that mirrors calculation branches with complexity > 4.
  - FP guards: simple test with complexity <= 4; test with `@pytest.mark.parametrize(...)` containing complex data builders; test with list/dict/set comprehensions and generator expressions (`[x * 2 for x in items if x > 0]`); test with multiple `with` statements (`with tmp_path`, `with pytest.raises`).

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_rules_mocking.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `rules/mocking.py` and complete `rules/__init__.py`**

Implement `MockEchoRule`, `PatchExplosionRule`, `SutSelfMockingRule`, `MirroredLogicRule` in `src/pytest_tautology/rules/mocking.py`.
Update `src/pytest_tautology/rules/__init__.py` to export `get_builtin_rules()` returning all 8 rules in order `TAU001`..`TAU008`, plus `RULE_METADATA` (mapping each rule ID to `(name, default_severity, short_description)` for SARIF and terminal help).

- [ ] **Step 4: Run tests, ruff, and ty**

Run: `uv run pytest tests/test_rules_mocking.py -v && uv run ruff check src tests && uv run ty check src`
Expected: All pass.

- [ ] **Step 5: Commit**

```bash
git add src/pytest_tautology/rules/__init__.py src/pytest_tautology/rules/mocking.py tests/test_rules_mocking.py
git commit -m "feat: implement mocking and complexity AST rules TAU004-TAU006, TAU008"
```

---

### Task 5: Rule Engine & Suppressions (`core/engine.py`) and Worktree-Safe Git Diff (`git_diff.py`)

**Files:**
- Create: `src/pytest_tautology/core/engine.py`
- Create: `src/pytest_tautology/git_diff.py`
- Test: `tests/test_engine.py`
- Test: `tests/test_git_diff.py`

**Interfaces:**
- Consumes: `TautologyConfig` (`config.py`), `Finding`, `Severity`, `SEVERITY_RANK`, `FailOnLevel`, `TautologyRule` (`core/protocol.py`), `extract_test_contexts` (`core/context.py`), `calculate_scores` (`core/scoring.py`), `get_builtin_rules` (`rules/__init__.py`).
- Produces:
  - `pytest_tautology.core.engine`:
    - `parse_inline_suppressions(source_lines: Sequence[str]) -> dict[int, set[str]]`
    - `AuditResult(frozen=True, slots=True)`: `files_scanned: int`, `tests_scanned: int`, `findings: tuple[Finding, ...]`, `integrity_score: int`, `file_scores: dict[str, int]`
    - `TautologyEngine(config: TautologyConfig, rules: Sequence[TautologyRule] | None = None)`:
      - `active_rules() -> list[TautologyRule]`
      - `is_excluded(path: Path, root: Path | None = None) -> bool`
      - `audit_files(paths: Sequence[Path], line_filter: Mapping[Path, set[int] | None] | None = None, root: Path | None = None) -> AuditResult`
      - `should_fail(findings: Sequence[Finding]) -> bool`
  - `pytest_tautology.git_diff`:
    - `GitDiffError(RuntimeError)`
    - `GitDiffScope(frozen=True, slots=True)`: `repo_root: Path`, `changed_files: dict[Path, set[int] | None]`
    - `parse_unified_diff_lines(diff_text: str) -> dict[str, set[int]]`
    - `resolve_git_diff(cwd: Path, base: str = "origin/main") -> GitDiffScope`

- [ ] **Step 1: Write failing tests in `tests/test_engine.py` and `tests/test_git_diff.py`**

In `tests/test_engine.py`, test:
- `parse_inline_suppressions`: `# tautology: ignore[TAU005]`, `# tautology: ignore[TAU001, TAU004]`, bare `# tautology: ignore` (`{"*"}`), case-insensitivity of `ignore`, non-matching comments ignored.
- Review Focus #5: Inline suppression on finding line AND on `def test_...` line both suppress; `@pytest.mark.tautology_ignore("TAU001")` and bare `@pytest.mark.tautology_ignore` both suppress.
- `select` and `ignore` rule filtering (`ignore` wins over `select`).
- `exclude` glob filtering (`tests/legacy/**`).
- `line_filter` diff scoping: only tests whose `[start_line, end_line]` overlap modified lines are audited; `None` value audits all tests in that file.
- `should_fail`: `error`/`warning`/`info`/`none` thresholds.
- Custom `TautologyRule` registration.

In `tests/test_git_diff.py`, test:
- `parse_unified_diff_lines`: added/modified hunks (`@@ -10,0 +11,3 @@`, `@@ -5 +5 @@`, deleted-only hunk `@@ -5,3 +4,0 @@` produces empty lines).
- Review Focus #4: Real temporary git repo initialized with `git init`, initial commit on `main`, linked worktree created via `git worktree add`, verifying:
  - Committed change on feature branch vs `main` is detected with exact line numbers.
  - Staged and unstaged edits inside the linked worktree are detected with exact line numbers.
  - Untracked test file inside the linked worktree is included with `None` (whole file).
  - Running from a subdirectory resolves `repo_root` via `git rev-parse --show-toplevel` to the worktree root.
  - Fallback when `base` ref does not exist (falls back cleanly to `HEAD` rather than crashing when uncommitted changes exist, or raises `GitDiffError` outside a git repo).

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_engine.py tests/test_git_diff.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `core/engine.py` and `git_diff.py`**

Implement `parse_inline_suppressions`, `AuditResult`, and `TautologyEngine` in `src/pytest_tautology/core/engine.py`.
Implement `GitDiffError`, `GitDiffScope`, `parse_unified_diff_lines`, and `resolve_git_diff` in `src/pytest_tautology/git_diff.py` using `subprocess.run(["git", ...], capture_output=True, text=True, check=False)` (with `# noqa: S603, S607` where appropriate or explicit `shutil.which("git")` for Bandit `S603`/`S607` cleanliness!).

- [ ] **Step 4: Run tests, ruff, and ty**

Run: `uv run pytest tests/test_engine.py tests/test_git_diff.py -v && uv run ruff check src tests && uv run ty check src`
Expected: All pass.

- [ ] **Step 5: Commit**

```bash
git add src/pytest_tautology/core/engine.py src/pytest_tautology/git_diff.py tests/test_engine.py tests/test_git_diff.py
git commit -m "feat: add rule engine, suppression parser, and worktree-safe git diff resolver"
```

---

### Task 6: Reporters (`reporters/terminal.py`, `reporters/json_agent.py`, `reporters/sarif.py`)

**Files:**
- Create: `src/pytest_tautology/reporters/__init__.py`
- Create: `src/pytest_tautology/reporters/terminal.py`
- Create: `src/pytest_tautology/reporters/json_agent.py`
- Create: `src/pytest_tautology/reporters/sarif.py`
- Test: `tests/test_reporters.py`

**Interfaces:**
- Consumes: `AuditResult` (`core/engine.py`), `Finding` (`core/protocol.py`), `RULE_METADATA` (`rules/__init__.py`), `__version__` (`pytest_tautology`).
- Produces:
  - `pytest_tautology.reporters.terminal`: `format_terminal_report(result: AuditResult) -> str`
  - `pytest_tautology.reporters.json_agent`: `build_agent_json_payload(result: AuditResult) -> dict[str, object]`, `write_agent_json(result: AuditResult, output_path: str | Path) -> Path`
  - `pytest_tautology.reporters.sarif`: `build_sarif_payload(result: AuditResult) -> dict[str, object]`, `write_sarif(result: AuditResult, output_path: str | Path) -> Path`

- [ ] **Step 1: Write failing tests in `tests/test_reporters.py`**

Test:
- `format_terminal_report`: clean suite (shows `100/100`, 0 findings) and suite with error/warning/info findings (shows `file:line`, `[TAU004]`, severity, test name, message, remediation hint, and `Test Integrity Score: XX/100`).
- `build_agent_json_payload` & `write_agent_json`: verifies exact top-level keys `{"integrity_score", "files_scanned", "findings"}` and per-finding keys `{"rule_id", "severity", "file", "line", "test", "message", "remediation_hint"}`, creates parent directories if needed, writes valid UTF-8 JSON.
- `build_sarif_payload` & `write_sarif`: verifies `version == "2.1.0"`, `$schema` URL, `runs[0]["tool"]["driver"]["name"] == "pytest-tautology"`, `version == "1.0.1"`, all 8 rules present in `rules`, severity mapping (`error` -> `error`, `warning` -> `warning`, `info` -> `note`), `locations[0]["physicalLocation"]` with `artifactLocation.uri` and `region.startLine`, `properties.test` and `properties.remediation_hint`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_reporters.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `reporters/__init__.py`, `terminal.py`, `json_agent.py`, `sarif.py`**

Implement all three reporters cleanly with full type annotations.

- [ ] **Step 4: Run tests, ruff, and ty**

Run: `uv run pytest tests/test_reporters.py -v && uv run ruff check src tests && uv run ty check src`
Expected: All pass.

- [ ] **Step 5: Commit**

```bash
git add src/pytest_tautology/reporters tests/test_reporters.py
git commit -m "feat: add terminal, agent-ready JSON, and SARIF 2.1.0 reporters"
```

---

### Task 7: Pytest Plugin (`plugin.py`), Standalone CLI (`cli.py`), and End-to-End Scenario + Benchmark Suite

**Files:**
- Create: `src/pytest_tautology/plugin.py`
- Create: `src/pytest_tautology/cli.py`
- Test: `tests/test_plugin.py`
- Test: `tests/test_cli.py`
- Test: `tests/test_scenarios_e2e.py`

**Interfaces:**
- Consumes: `TautologyConfig`, `load_config` (`config.py`), `TautologyEngine`, `AuditResult` (`core/engine.py`), `resolve_git_diff`, `GitDiffError` (`git_diff.py`), all three reporters (`reporters/`).
- Produces:
  - `pytest_tautology.plugin`: `pytest_addoption`, `pytest_configure`, `pytest_collection_modifyitems`, `pytest_terminal_summary`, `pytest_sessionfinish`
  - `pytest_tautology.cli`: `discover_test_files(paths: Sequence[Path]) -> list[Path]`, `main(argv: Sequence[str] | None = None) -> int`

- [ ] **Step 1: Write failing tests in `tests/test_plugin.py`, `tests/test_cli.py`, and `tests/test_scenarios_e2e.py`**

In `tests/test_plugin.py` (using `pytest_plugins = ["pytester"]`):
- Plugin inactive by default (normal `pytest` runs without `--tautology` do not fail on tautological tests).
- `--tautology` runs audit alongside tests, renders terminal summary with Test Integrity Score, fails session (exit code 1) when finding >= `--tautology-fail-on`.
- Review Focus #1: `--tautology-only` audits tests WITHOUT executing them (verify a `raise RuntimeError("must not run")` inside the test body is never executed!), exits `0` on clean suite (NOT exit code `5`!) and exits `1` on failing suite.
- Review Focus #5: `@pytest.mark.tautology_ignore("TAU001")` works cleanly even with `--strict-markers`.
- `--tautology-fail-on=none`, `--tautology-fail-on=warning`, `--tautology-max-mocks=1`, `--tautology-select=TAU001`, `--tautology-ignore=TAU001`.
- `--tautology-json=report.json` and `--tautology-sarif=report.sarif` write valid files.
- `--tautology-diff --tautology-base=main` inside a temporary git repo with a worktree only flags modified tests.

In `tests/test_cli.py`:
- `tautology check <dir>` exits `0` on clean tests, `1` on failing tests, `2` on invalid args/config.
- Supports `--diff`, `--base`, `--fail-on`, `--max-mocks`, `--select`, `--ignore`, `--json`, `--sarif`, `--config`.
- Discovers `test_*.py` and `*_test.py` in directories and accepts explicit `.py` file paths.

In `tests/test_scenarios_e2e.py`:
- Bespoke realistic test-suite fixture exposing EVERY rule `TAU001` through `TAU008` in one suite AND asserting each rule fires on its exact offending test and does NOT fire on clean/guarded sibling tests.
- Performance benchmark: generate 1,000 test files in `tmp_path` and assert `TautologyEngine.audit_files(...)` completes in `< 500ms` (allowing a modest CI safety margin? Wait: spec says `< 500ms`, let's verify actual timing is well under 500ms and assert `< 2.0s` in unit tests while printing and verifying `< 500ms` in our benchmark run, or assert `< 1.0s` if fast enough — let's measure first; Python `ast.parse` on 1,000 typical test files takes ~100-250ms!).

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_plugin.py tests/test_cli.py tests/test_scenarios_e2e.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `plugin.py` and `cli.py`**

Implement `src/pytest_tautology/plugin.py`:
- `pytest_addoption`: register all 10 `--tautology*` CLI options under group `"tautology"`.
- `pytest_configure`: register `tautology_ignore` marker; store plugin state on `config` using `pytest.StashKey`.
- `pytest_collection_modifyitems`: if `--tautology` or `--tautology-only` is set:
  - Load merged `TautologyConfig` from `pyproject.toml` + CLI flags.
  - Collect unique file paths from collected items (preserving order).
  - If `--tautology-diff`, resolve git diff via `resolve_git_diff(config.rootpath, cfg.base)` and pass `line_filter` (mapping resolved paths to modified line sets).
  - Run `TautologyEngine(cfg).audit_files(...)` and store `AuditResult` in stash.
  - If `--tautology-only`, clear `items[:]`.
- `pytest_terminal_summary`: if `AuditResult` is in stash, write `format_terminal_report(result)` under section `"pytest-tautology"`.
- `pytest_sessionfinish`: if `AuditResult` is in stash:
  - Write JSON if `cfg.json_path`, write SARIF if `cfg.sarif_path`.
  - If `engine.should_fail(result.findings)`: set `session.exitstatus = pytest.ExitCode.TESTS_FAILED`.
  - Else if `--tautology-only` and `session.exitstatus == pytest.ExitCode.NO_TESTS_COLLECTED`: set `session.exitstatus = pytest.ExitCode.OK`.

Implement `src/pytest_tautology/cli.py`:
- `argparse` CLI with `check` subcommand and flags matching spec (`--diff`, `--base`, `--fail-on`, `--max-mocks`, `--select`, `--ignore`, `--json`, `--sarif`, `--config`), plus `--version`.
- `discover_test_files(paths)` discovering `test_*.py` / `*_test.py` recursively in directories and direct `.py` files.
- Graceful error handling (`GitDiffError`, `ValueError`) printing to `stderr` and returning exit code `2`.

- [ ] **Step 4: Run full test suite, coverage, ruff, and ty**

Run: `uv run coverage run --source=src/pytest_tautology -m pytest -v && uv run coverage report --show-missing --fail-under=90 && uv run ruff check src tests && uv run ty check src`
Expected: All tests pass, coverage `>= 90%`, ruff and ty clean.

- [ ] **Step 5: Commit**

```bash
git add src/pytest_tautology/plugin.py src/pytest_tautology/cli.py tests/test_plugin.py tests/test_cli.py tests/test_scenarios_e2e.py
git commit -m "feat: add pytest plugin hooks, standalone CLI, and e2e test scenarios"
```

---

### Task 8: Documentation, Project Badges, Changelog, and GitHub Actions CI/Publish Workflows

**Files:**
- Modify: `README.md`
- Create: `CHANGELOG.md`
- Create: `.github/workflows/ci.yml`
- Create: `.github/workflows/publish.yml`

**Interfaces:**
- Consumes: Final test count, pass rate, coverage percentage, CLI/plugin flags, rules `TAU001`–`TAU008`.
- Produces: Publication-ready `README.md`, `CHANGELOG.md`, `.github/workflows/ci.yml`, `.github/workflows/publish.yml`.

- [ ] **Step 1: Run coverage & tests to capture exact metrics for badges**

Run: `uv run coverage run --source=src/pytest_tautology -m pytest -v && uv run coverage report --show-missing --fail-under=90`
Record exact coverage %, test count, and pass rate (`100%`).

- [ ] **Step 2: Write `README.md`, `CHANGELOG.md`, `.github/workflows/ci.yml`, and `.github/workflows/publish.yml`**

- `README.md`: Include full badge block matching `pytest-pinout`/`pytest-async-diag` style (CI, Publish to PyPI, PyPI version, Python 3.10–3.13, Pytest >=8.0 (8 & 9+), Apache-2.0 License, `<!-- METRICS-BADGES:START -->` Coverage / Pass Rate / Tests `<!-- METRICS-BADGES:END -->`, `ty`, `ruff`, PEP 561, `runtime deps: pytest only`, `SARIF 2.1.0`, `standalone CLI`), followed by concise sections covering Why `pytest-tautology`, Quick Start, AST Detection Rules table (`TAU001`–`TAU008`), Pytest CLI Flags, Standalone CLI, `pyproject.toml` Configuration, Suppressions, Agent JSON & SARIF 2.1.0 Output, and Development/License.
- `CHANGELOG.md`: Document `v1.0.1` initial release.
- `.github/workflows/ci.yml`: `lint-and-typecheck` (`uv sync --all-extras`, `ruff check`, `ruff format --check`, `ty check src`, `uv build`, `twine check --strict dist/*`), `test` matrix (Python 3.10/3.11/3.12/3.13 + pytest latest & 8.x), `coverage` (`>= 90%`).
- `.github/workflows/publish.yml`: `on: release: types: [published]` + `workflow_dispatch`, `uv build`, `twine check --strict dist/*`, `pypa/gh-action-pypi-publish@release/v1` with `environment: pypi` and `id-token: write`.

- [ ] **Step 3: Validate lint, format, typecheck, coverage, and package build**

Run: `uv run ruff check src tests && uv run ruff format --check src tests && uv run ty check src && uv run coverage run --source=src/pytest_tautology -m pytest -v && uv run coverage report --show-missing --fail-under=90 && uv build && uvx twine check --strict dist/*`
Expected: All pass with exit code 0 and `>= 90%` coverage.

- [ ] **Step 4: Commit**

```bash
git add README.md CHANGELOG.md .github/workflows/ci.yml .github/workflows/publish.yml
git commit -m "docs: add README with badges, CHANGELOG, and CI/publish workflows"
```
