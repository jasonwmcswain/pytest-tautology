"""Pytest plugin entry point and hook lifecycle for pytest-tautology."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from pytest_tautology.config import TautologyConfig, load_config
from pytest_tautology.core.engine import AuditResult, TautologyEngine
from pytest_tautology.git_diff import GitDiffError, resolve_git_diff
from pytest_tautology.reporters import (
    format_terminal_report,
    write_agent_json,
    write_sarif,
)

if TYPE_CHECKING:
    from _pytest.terminal import TerminalReporter


@dataclass(slots=True)
class _PluginState:
    """Per-session pytest-tautology state stored in `config.stash`."""

    config: TautologyConfig
    engine: TautologyEngine
    only: bool
    result: AuditResult | None = None


_STATE_KEY: pytest.StashKey[_PluginState] = pytest.StashKey[_PluginState]()


def _is_enabled(config: pytest.Config) -> bool:
    """Return True if any activating `--tautology*` flag was supplied."""
    return bool(
        config.getoption("--tautology")
        or config.getoption("--tautology-only")
        or config.getoption("--tautology-diff")
    )


def _collect_overrides(config: pytest.Config) -> dict[str, object]:
    """Collect non-None CLI options so omitted flags preserve pyproject.toml values."""
    overrides: dict[str, object] = {}
    option_map = (
        ("--tautology-diff", "diff"),
        ("--tautology-base", "base"),
        ("--tautology-fail-on", "fail_on"),
        ("--tautology-max-mocks", "max_mocks"),
        ("--tautology-select", "select"),
        ("--tautology-ignore", "ignore"),
        ("--tautology-json", "json_path"),
        ("--tautology-sarif", "sarif_path"),
    )
    for opt_name, config_key in option_map:
        value = config.getoption(opt_name)
        if value is not None:
            overrides[config_key] = value
    return overrides


def _unique_item_paths(items: list[pytest.Item]) -> list[Path]:
    """Return unique `.py` file paths from collected pytest items, preserving collection order."""
    paths: list[Path] = []
    seen: set[Path] = set()
    for item in items:
        item_path = getattr(item, "path", None)
        if item_path is None:
            continue
        path = Path(item_path)
        if path.suffix != ".py":
            continue
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            paths.append(path)
    return paths


def pytest_addoption(parser: pytest.Parser) -> None:
    """Register all pytest-tautology CLI flags under the `tautology` option group."""
    group = parser.getgroup("tautology", "Static AST test-integrity auditing")
    group.addoption(
        "--tautology",
        action="store_true",
        default=False,
        help="Run pytest-tautology static AST audit alongside test execution.",
    )
    group.addoption(
        "--tautology-only",
        action="store_true",
        default=False,
        help="Run pytest-tautology static AST audit without executing tests.",
    )
    group.addoption(
        "--tautology-diff",
        action="store_true",
        default=None,
        help="Restrict audit to tests changed in the current git diff.",
    )
    group.addoption(
        "--tautology-base",
        action="store",
        default=None,
        metavar="REF",
        help="Git base ref for --tautology-diff (default: origin/main).",
    )
    group.addoption(
        "--tautology-fail-on",
        action="store",
        default=None,
        metavar="LEVEL",
        help="Minimum severity to fail the session: error, warning, info, or none.",
    )
    group.addoption(
        "--tautology-max-mocks",
        action="store",
        type=int,
        default=None,
        metavar="INT",
        help="Maximum patch/monkeypatch sites per test before TAU005 fires.",
    )
    group.addoption(
        "--tautology-select",
        action="store",
        default=None,
        metavar="RULES",
        help="Comma-separated rule IDs to enable (e.g. TAU001,TAU004).",
    )
    group.addoption(
        "--tautology-ignore",
        action="store",
        default=None,
        metavar="RULES",
        help="Comma-separated rule IDs to ignore.",
    )
    group.addoption(
        "--tautology-json",
        action="store",
        default=None,
        metavar="PATH",
        help="Write token-optimized agent JSON report to PATH.",
    )
    group.addoption(
        "--tautology-sarif",
        action="store",
        default=None,
        metavar="PATH",
        help="Write SARIF 2.1.0 report to PATH.",
    )


def pytest_configure(config: pytest.Config) -> None:
    """Register `tautology_ignore` marker and load configuration when the plugin is active."""
    config.addinivalue_line(
        "markers",
        "tautology_ignore(*rules): suppress specified pytest-tautology rule IDs "
        "(or all rules when omitted) for a test.",
    )

    if not _is_enabled(config):
        return

    overrides = _collect_overrides(config)
    try:
        tautology_cfg = load_config(start_dir=config.rootpath, overrides=overrides)
    except (ValueError, OSError) as exc:
        raise pytest.UsageError(f"pytest-tautology configuration error: {exc}") from exc

    config.stash[_STATE_KEY] = _PluginState(
        config=tautology_cfg,
        engine=TautologyEngine(tautology_cfg),
        only=bool(config.getoption("--tautology-only")),
    )


def pytest_collection_modifyitems(
    session: pytest.Session,
    config: pytest.Config,
    items: list[pytest.Item],
) -> None:
    """Audit collected test files and clear `items` when `--tautology-only` is active."""
    del session
    state = config.stash.get(_STATE_KEY, None)
    if state is None:
        return

    target_paths = _unique_item_paths(items)
    line_filter: dict[Path, set[int] | None] | None = None

    if state.config.diff:
        try:
            scope = resolve_git_diff(config.rootpath, state.config.base)
        except GitDiffError as exc:
            raise pytest.UsageError(f"pytest-tautology git diff error: {exc}") from exc
        line_filter = scope.changed_files
        target_paths = [path for path in target_paths if path.resolve() in scope.changed_files]

    state.result = state.engine.audit_files(
        target_paths,
        line_filter=line_filter,
        root=config.rootpath,
    )

    if state.only:
        items.clear()


def pytest_terminal_summary(
    terminalreporter: TerminalReporter,
    exitstatus: int,
    config: pytest.Config,
) -> None:
    """Display the pytest-tautology audit summary in pytest's terminal output."""
    del exitstatus
    state = config.stash.get(_STATE_KEY, None)
    if state is None or state.result is None:
        return

    terminalreporter.section("pytest-tautology")
    for line in format_terminal_report(state.result).splitlines():
        terminalreporter.write_line(line)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Write configured JSON/SARIF reports and enforce exit status thresholds."""
    del exitstatus
    state = session.config.stash.get(_STATE_KEY, None)
    if state is None or state.result is None:
        return

    if state.config.json_path is not None:
        write_agent_json(state.result, state.config.json_path)
    if state.config.sarif_path is not None:
        write_sarif(
            state.result,
            state.config.sarif_path,
            base_dir=session.config.rootpath,
        )

    if state.engine.should_fail(state.result.findings):
        if session.exitstatus in (pytest.ExitCode.OK, pytest.ExitCode.NO_TESTS_COLLECTED):
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
    elif state.only and session.exitstatus == pytest.ExitCode.NO_TESTS_COLLECTED:
        session.exitstatus = pytest.ExitCode.OK


__all__ = [
    "pytest_addoption",
    "pytest_collection_modifyitems",
    "pytest_configure",
    "pytest_sessionfinish",
    "pytest_terminal_summary",
]
