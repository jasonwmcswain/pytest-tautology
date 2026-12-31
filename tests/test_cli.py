"""Unit and integration tests for the standalone CLI in pytest_tautology.cli."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from pytest_tautology import __version__
from pytest_tautology.cli import discover_test_files, main


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_git_repo(repo: Path) -> None:
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")


def test_discover_test_files_recursive_and_skips_ignored_dirs(tmp_path: Path) -> None:
    (tmp_path / "test_root.py").write_text("def test_a(): assert 1 == 1\n", encoding="utf-8")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "feature_test.py").write_text("def test_b(): assert 1 == 1\n", encoding="utf-8")
    (sub / "helper.py").write_text("def helper(): return 1\n", encoding="utf-8")

    for ignored_dir in (
        ".git",
        ".venv",
        "__pycache__",
        ".mypy_cache",
        ".ruff_cache",
        ".pytest_cache",
        "node_modules",
        ".tox",
        ".nox",
    ):
        d = tmp_path / ignored_dir
        d.mkdir()
        (d / "test_ignored.py").write_text("def test_skip(): assert True\n", encoding="utf-8")

    found = discover_test_files([tmp_path])
    resolved = {p.resolve() for p in found}

    assert resolved == {
        (tmp_path / "test_root.py").resolve(),
        (sub / "feature_test.py").resolve(),
    }


def test_discover_test_files_accepts_explicit_py_file(tmp_path: Path) -> None:
    custom = tmp_path / "custom_suite.py"
    custom.write_text("def test_custom(): assert 2 + 2 == 4\n", encoding="utf-8")

    found = discover_test_files([custom])
    assert [p.resolve() for p in found] == [custom.resolve()]


def test_discover_test_files_raises_on_missing_path(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        discover_test_files([tmp_path / "does_not_exist.py"])


def test_cli_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(["--version"])
    captured = capsys.readouterr()

    assert rc == 0
    assert __version__ in captured.out


def test_cli_check_clean_exits_zero(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "test_clean.py").write_text(
        "def test_ok():\n    total = 2 + 3\n    assert total == 5\n",
        encoding="utf-8",
    )

    rc = main(["check", str(tmp_path)])
    captured = capsys.readouterr()

    assert rc == 0
    assert "Test Integrity Score: 100/100" in captured.out


def test_cli_check_failing_exits_one(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "test_bad.py").write_text(
        "def test_taut():\n    assert True\n",
        encoding="utf-8",
    )

    rc = main(["check", str(tmp_path)])
    captured = capsys.readouterr()

    assert rc == 1
    assert "TAU002" in captured.out


def test_cli_check_invalid_args_and_config_exits_two(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "test_ok.py").write_text("def test_ok(): assert 1 + 1 == 2\n", encoding="utf-8")

    # Invalid fail-on value
    assert main(["check", str(tmp_path), "--fail-on", "bogus"]) == 2
    assert capsys.readouterr().err

    # Unknown rule ID
    assert main(["check", str(tmp_path), "--select", "TAU999"]) == 2
    assert capsys.readouterr().err

    # Missing target path
    assert main(["check", str(tmp_path / "missing.py")]) == 2
    assert capsys.readouterr().err

    # Missing --config path
    assert main(["check", str(tmp_path), "--config", str(tmp_path / "nope.toml")]) == 2
    assert capsys.readouterr().err

    # --diff outside a git repository
    assert main(["check", str(tmp_path), "--diff"]) == 2
    assert capsys.readouterr().err

    # Unknown CLI flag
    assert main(["check", "--not-a-real-flag"]) == 2
    assert capsys.readouterr().err

    # Missing subcommand
    assert main([]) == 2
    capsys.readouterr()


def test_cli_check_flags_and_config_overrides(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_file = tmp_path / "pyproject.toml"
    cfg_file.write_text(
        '[tool.pytest-tautology]\nfail_on = "warning"\nmax_mocks = 1\n',
        encoding="utf-8",
    )
    (tmp_path / "test_mocks.py").write_text(
        "def test_two_patches(monkeypatch):\n"
        '    monkeypatch.setattr("os.name", "x")\n'
        '    monkeypatch.setattr("os.sep", "/")\n'
        "    value = 2 + 2\n"
        "    assert value == 4\n",
        encoding="utf-8",
    )

    # Uses pyproject.toml fail_on=warning & max_mocks=1 -> fails on TAU005
    rc_cfg = main(["check", str(tmp_path), "--config", str(cfg_file)])
    out_cfg = capsys.readouterr().out
    assert rc_cfg == 1
    assert "TAU005" in out_cfg

    # Override --max-mocks 3 -> passes
    rc_override = main(["check", str(tmp_path), "--config", str(cfg_file), "--max-mocks", "3"])
    assert rc_override == 0
    capsys.readouterr()

    # Override --ignore TAU005 -> passes
    rc_ignore = main(["check", str(tmp_path), "--config", str(cfg_file), "--ignore", "TAU005"])
    assert rc_ignore == 0
    capsys.readouterr()

    # Override --select TAU001 -> passes (no TAU001 present)
    rc_select = main(["check", str(tmp_path), "--config", str(cfg_file), "--select", "TAU001"])
    assert rc_select == 0
    capsys.readouterr()

    # Override --fail-on none -> passes even though TAU005 fires
    rc_none = main(["check", str(tmp_path), "--config", str(cfg_file), "--fail-on", "none"])
    out_none = capsys.readouterr().out
    assert rc_none == 0
    assert "TAU005" in out_none


def test_cli_check_json_and_sarif_reports(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "test_suite.py").write_text(
        "def test_no_assert():\n    x = 1\n",
        encoding="utf-8",
    )
    json_path = tmp_path / "out" / "agent.json"
    sarif_path = tmp_path / "out" / "results.sarif"

    rc = main(
        [
            "check",
            str(tmp_path),
            "--json",
            str(json_path),
            "--sarif",
            str(sarif_path),
        ]
    )
    capsys.readouterr()

    assert rc == 1
    assert json_path.is_file()
    assert sarif_path.is_file()

    agent_data = json.loads(json_path.read_text(encoding="utf-8"))
    assert agent_data["files_scanned"] == 1
    assert agent_data["findings"][0]["rule_id"] == "TAU001"

    sarif_data = json.loads(sarif_path.read_text(encoding="utf-8"))
    assert sarif_data["version"] == "2.1.0"
    assert sarif_data["runs"][0]["results"][0]["ruleId"] == "TAU001"


def test_cli_check_diff_and_base_defaults_to_repo_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)

    tests_dir = repo / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_legacy.py").write_text(
        "def test_legacy_no_assert():\n    x = 42\n",
        encoding="utf-8",
    )
    (tests_dir / "test_feature.py").write_text(
        "def test_clean_baseline():\n    value = 4 + 4\n    assert value == 8\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "baseline")

    _git(repo, "checkout", "-b", "feat/add-taut")
    (tests_dir / "test_feature.py").write_text(
        "def test_clean_baseline():\n"
        "    value = 4 + 4\n"
        "    assert value == 8\n\n"
        "def test_added_tautology():\n"
        "    assert True\n",
        encoding="utf-8",
    )
    # Also modify a non-test file to ensure CLI diff mode does not audit non-test code
    (repo / "app.py").write_text("def test_helper_in_prod():\n    pass\n", encoding="utf-8")

    monkeypatch.chdir(repo)
    rc = main(["check", "--diff", "--base", "main"])
    captured = capsys.readouterr()

    assert rc == 1
    assert "TAU002" in captured.out
    assert "test_added_tautology" in captured.out
    assert "TAU001" not in captured.out
    assert "test_legacy_no_assert" not in captured.out
    assert "test_helper_in_prod" not in captured.out
