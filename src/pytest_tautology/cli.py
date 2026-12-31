"""Standalone CLI (`tautology check`) for static AST test-integrity auditing."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from pytest_tautology import __version__
from pytest_tautology.config import find_pyproject, load_config
from pytest_tautology.core.engine import TautologyEngine
from pytest_tautology.git_diff import GitDiffError, resolve_git_diff
from pytest_tautology.reporters import (
    format_terminal_report,
    write_agent_json,
    write_sarif,
)

_SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "__pycache__",
        ".mypy_cache",
        ".ruff_cache",
        ".pytest_cache",
        "node_modules",
        ".tox",
        ".nox",
    }
)


def _is_test_filename(filename: str) -> bool:
    """Return True if `filename` matches pytest's default test file naming conventions."""
    return filename.endswith(".py") and (
        filename.startswith("test_") or filename.endswith("_test.py")
    )


def discover_test_files(paths: Sequence[Path]) -> list[Path]:
    """Discover `test_*.py` / `*_test.py` files in directories and accept explicit `.py` files."""
    discovered: list[Path] = []
    seen: set[Path] = set()

    for path in paths:
        if not path.exists():
            raise FileNotFoundError(f"Path does not exist: {path}")

        if path.is_file():
            if path.suffix == ".py":
                resolved = path.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    discovered.append(path)
            continue

        if path.is_dir():
            for dirpath, dirnames, filenames in os.walk(path):
                dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
                for filename in sorted(filenames):
                    if not _is_test_filename(filename):
                        continue
                    candidate = Path(dirpath) / filename
                    resolved = candidate.resolve()
                    if resolved not in seen:
                        seen.add(resolved)
                        discovered.append(candidate)

    return discovered


def _build_parser() -> argparse.ArgumentParser:
    """Construct the top-level `tautology` CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="tautology",
        description="Static AST auditing tool for detecting tautological and low-signal tests.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    subparsers = parser.add_subparsers(dest="command")
    check_parser = subparsers.add_parser(
        "check",
        help="Audit test files or directories for low-signal and tautological patterns.",
    )
    check_parser.add_argument(
        "paths",
        nargs="*",
        type=Path,
        metavar="PATH",
        help="Test files or directories to audit (defaults to current directory or git root).",
    )
    check_parser.add_argument(
        "--diff",
        action="store_true",
        default=None,
        help="Restrict audit to tests changed in the current git diff.",
    )
    check_parser.add_argument(
        "--base",
        default=None,
        metavar="REF",
        help="Git base ref for --diff (default: origin/main).",
    )
    check_parser.add_argument(
        "--fail-on",
        default=None,
        metavar="LEVEL",
        help="Minimum severity to exit non-zero: error, warning, info, or none.",
    )
    check_parser.add_argument(
        "--max-mocks",
        type=int,
        default=None,
        metavar="INT",
        help="Maximum patch/monkeypatch sites per test before TAU005 fires.",
    )
    check_parser.add_argument(
        "--select",
        default=None,
        metavar="RULES",
        help="Comma-separated rule IDs to enable (e.g. TAU001,TAU004).",
    )
    check_parser.add_argument(
        "--ignore",
        default=None,
        metavar="RULES",
        help="Comma-separated rule IDs to ignore.",
    )
    check_parser.add_argument(
        "--json",
        dest="json_path",
        default=None,
        metavar="PATH",
        help="Write token-optimized agent JSON report to PATH.",
    )
    check_parser.add_argument(
        "--sarif",
        dest="sarif_path",
        default=None,
        metavar="PATH",
        help="Write SARIF 2.1.0 report to PATH.",
    )
    check_parser.add_argument(
        "--config",
        dest="config_path",
        type=Path,
        default=None,
        metavar="PATH",
        help="Explicit path to a pyproject.toml configuration file.",
    )
    return parser


def _run_check(args: argparse.Namespace) -> int:
    """Execute the `tautology check` subcommand."""
    config_path: Path | None = args.config_path
    if config_path is not None and not config_path.is_file():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    explicit_paths: list[Path] = list(args.paths)
    start_dir = explicit_paths[0] if explicit_paths and explicit_paths[0].exists() else Path.cwd()

    overrides: dict[str, object] = {}
    for attr_name, config_key in (
        ("diff", "diff"),
        ("base", "base"),
        ("fail_on", "fail_on"),
        ("max_mocks", "max_mocks"),
        ("select", "select"),
        ("ignore", "ignore"),
        ("json_path", "json_path"),
        ("sarif_path", "sarif_path"),
    ):
        value = getattr(args, attr_name)
        if value is not None:
            overrides[config_key] = value

    discovered_config_path = config_path if config_path is not None else find_pyproject(start_dir)

    cfg = load_config(
        pyproject_path=discovered_config_path,
        start_dir=start_dir,
        overrides=overrides,
    )

    line_filter: dict[Path, set[int] | None] | None = None
    root: Path | None = config_path.parent.resolve() if config_path is not None else None

    if cfg.diff:
        diff_cwd = explicit_paths[0] if explicit_paths else Path.cwd()
        scope = resolve_git_diff(diff_cwd, cfg.base)
        line_filter = scope.changed_files
        target_roots = explicit_paths if explicit_paths else [scope.repo_root]
        if root is None:
            root = scope.repo_root
    else:
        target_roots = explicit_paths if explicit_paths else [Path.cwd()]
        if root is None and discovered_config_path is not None:
            root = discovered_config_path.parent.resolve()

    files = discover_test_files(target_roots)

    engine = TautologyEngine(cfg)
    result = engine.audit_files(files, line_filter=line_filter, root=root)

    print(format_terminal_report(result))

    if cfg.json_path is not None:
        write_agent_json(result, cfg.json_path)
    if cfg.sarif_path is not None:
        write_sarif(result, cfg.sarif_path, base_dir=root or Path.cwd())

    return 1 if engine.should_fail(result.findings) else 0


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the `tautology` standalone CLI."""
    parser = _build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else 1

    if args.command != "check":
        parser.print_usage(sys.stderr)
        return 2

    try:
        return _run_check(args)
    except (ValueError, GitDiffError, FileNotFoundError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


__all__ = [
    "discover_test_files",
    "main",
]
