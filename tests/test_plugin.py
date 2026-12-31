"""Integration tests for the pytest11 plugin hooks in pytest_tautology.plugin."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

pytest_plugins = ["pytester"]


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


def test_plugin_inactive_by_default(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        test_taut="""
        def test_tautological():
            assert True

        def test_assertion_free():
            value = 1 + 1
        """
    )

    result = pytester.runpytest()

    assert result.ret == pytest.ExitCode.OK
    stdout = result.stdout.str()
    assert "2 passed" in stdout
    assert "pytest-tautology static audit" not in stdout


def test_tautology_runs_audit_alongside_tests_and_fails_on_error(
    pytester: pytest.Pytester,
) -> None:
    pytester.makepyfile(
        test_sample="""
        def test_good():
            total = 2 + 2
            assert total == 4

        def test_bad():
            assert True
        """
    )

    result = pytester.runpytest("--tautology")

    assert result.ret == pytest.ExitCode.TESTS_FAILED
    stdout = result.stdout.str()
    assert "2 passed" in stdout
    assert "pytest-tautology" in stdout
    assert "TAU002" in stdout
    assert "Test Integrity Score:" in stdout


def test_tautology_passes_on_clean_suite(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        test_clean="""
        def test_addition():
            value = 2 + 3
            assert value == 5
        """
    )

    result = pytester.runpytest("--tautology")

    assert result.ret == pytest.ExitCode.OK
    stdout = result.stdout.str()
    assert "1 passed" in stdout
    assert "Test Integrity Score: 100/100" in stdout


def test_tautology_only_skips_execution_and_exits_zero_on_clean(
    pytester: pytest.Pytester,
) -> None:
    pytester.makepyfile(
        test_clean_bomb="""
        def test_must_not_execute():
            value = 2 + 2
            if value == 4:
                raise RuntimeError("must not run")
            assert value == 4
        """
    )

    result = pytester.runpytest("--tautology-only")

    assert result.ret == pytest.ExitCode.OK
    assert result.ret != pytest.ExitCode.NO_TESTS_COLLECTED
    combined = result.stdout.str() + result.stderr.str()
    assert "must not run" not in combined
    assert "Test Integrity Score: 100/100" in combined


def test_tautology_only_skips_execution_and_exits_one_on_failing(
    pytester: pytest.Pytester,
) -> None:
    pytester.makepyfile(
        test_bad_bomb="""
        def test_assertion_free_bomb():
            raise RuntimeError("must not run")
        """
    )

    result = pytester.runpytest("--tautology-only")

    assert result.ret == pytest.ExitCode.TESTS_FAILED
    combined = result.stdout.str() + result.stderr.str()
    assert "must not run" not in combined
    assert "TAU001" in combined


def test_tautology_ignore_marker_works_with_strict_markers(
    pytester: pytest.Pytester,
) -> None:
    pytester.makepyfile(
        test_marker="""
        import pytest

        @pytest.mark.tautology_ignore("TAU001")
        def test_suppressed_assertion_free():
            result = 1 + 2
        """
    )

    normal_result = pytester.runpytest("--strict-markers")
    assert normal_result.ret == pytest.ExitCode.OK

    audit_result = pytester.runpytest("--strict-markers", "--tautology-only")
    assert audit_result.ret == pytest.ExitCode.OK
    assert "No issues found" in audit_result.stdout.str()


def test_cli_flag_fail_on_none_and_warning(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        test_warning="""
        def test_vacuous_warning():
            result = {"ok": True}
            assert result is not None
        """
    )

    default_res = pytester.runpytest("--tautology-only", "test_warning.py")
    assert default_res.ret == pytest.ExitCode.OK
    assert "TAU003" in default_res.stdout.str()

    warn_res = pytester.runpytest(
        "--tautology-only", "--tautology-fail-on=warning", "test_warning.py"
    )
    assert warn_res.ret == pytest.ExitCode.TESTS_FAILED
    assert "TAU003" in warn_res.stdout.str()

    pytester.makepyfile(
        test_error="""
        def test_tautological_error():
            assert True
        """
    )

    error_default_res = pytester.runpytest("--tautology-only", "test_error.py")
    assert error_default_res.ret == pytest.ExitCode.TESTS_FAILED
    assert "TAU002" in error_default_res.stdout.str()

    none_res = pytester.runpytest("--tautology-only", "--tautology-fail-on=none", "test_error.py")
    assert none_res.ret == pytest.ExitCode.OK
    assert "TAU002" in none_res.stdout.str()


def test_cli_flags_max_mocks_select_ignore(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        test_rules="""
        def test_two_patches(monkeypatch):
            monkeypatch.setattr("os.name", "x")
            monkeypatch.setattr("os.sep", "/")
            value = 1 + 2
            assert value == 3

        def test_no_assert():
            value = 1 + 1

        def test_always_true():
            assert True
        """
    )

    # max-mocks=1 triggers TAU005 warning; fail-on=warning fails
    mocks_res = pytester.runpytest(
        "--tautology-only",
        "--tautology-select=TAU005",
        "--tautology-max-mocks=1",
        "--tautology-fail-on=warning",
    )
    assert mocks_res.ret == pytest.ExitCode.TESTS_FAILED
    mocks_out = mocks_res.stdout.str()
    assert "TAU005" in mocks_out
    assert "TAU001" not in mocks_out
    assert "TAU002" not in mocks_out

    # select=TAU001 only flags TAU001
    select_res = pytester.runpytest("--tautology-only", "--tautology-select=TAU001")
    assert select_res.ret == pytest.ExitCode.TESTS_FAILED
    select_out = select_res.stdout.str()
    assert "TAU001" in select_out
    assert "TAU002" not in select_out

    # ignore=TAU001,TAU002 clears all errors -> passes
    ignore_res = pytester.runpytest("--tautology-only", "--tautology-ignore=TAU001,TAU002")
    assert ignore_res.ret == pytest.ExitCode.OK
    ignore_out = ignore_res.stdout.str()
    assert "TAU001" not in ignore_out
    assert "TAU002" not in ignore_out


def test_pyproject_config_preserved_when_cli_flags_omitted(
    pytester: pytest.Pytester,
) -> None:
    (pytester.path / "pyproject.toml").write_text(
        '[tool.pytest-tautology]\nfail_on = "warning"\nmax_mocks = 1\n',
        encoding="utf-8",
    )
    pytester.makepyfile(
        test_cfg="""
        def test_two_patches(monkeypatch):
            monkeypatch.setattr("os.name", "x")
            monkeypatch.setattr("os.sep", "/")
            total = 2 + 2
            assert total == 4
        """
    )

    result = pytester.runpytest("--tautology-only")

    assert result.ret == pytest.ExitCode.TESTS_FAILED
    assert "TAU005" in result.stdout.str()


def test_json_and_sarif_report_flags(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        test_reports="""
        def test_taut():
            assert True
        """
    )

    json_file = pytester.path / "artifacts" / "report.json"
    sarif_file = pytester.path / "artifacts" / "report.sarif"

    result = pytester.runpytest(
        "--tautology-only",
        f"--tautology-json={json_file}",
        f"--tautology-sarif={sarif_file}",
    )

    assert result.ret == pytest.ExitCode.TESTS_FAILED
    assert json_file.is_file()
    assert sarif_file.is_file()

    json_payload = json.loads(json_file.read_text(encoding="utf-8"))
    assert set(json_payload.keys()) == {"integrity_score", "files_scanned", "findings"}
    assert json_payload["files_scanned"] == 1
    assert len(json_payload["findings"]) == 1
    assert json_payload["findings"][0]["rule_id"] == "TAU002"

    sarif_payload = json.loads(sarif_file.read_text(encoding="utf-8"))
    assert sarif_payload["version"] == "2.1.0"
    sarif_result = sarif_payload["runs"][0]["results"][0]
    assert sarif_result["ruleId"] == "TAU002"
    uri = sarif_result["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
    assert uri == "test_reports.py"
    assert not uri.startswith("/")


def test_tautology_diff_in_git_worktree(
    pytester: pytest.Pytester,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    main_repo = tmp_path / "repo"
    main_repo.mkdir()
    _init_git_repo(main_repo)

    (main_repo / "test_legacy.py").write_text(
        "def test_old_assertion_free():\n    x = 1 + 1\n",
        encoding="utf-8",
    )
    (main_repo / "test_feature.py").write_text(
        "def test_existing_clean():\n    value = 3 * 3\n    assert value == 9\n",
        encoding="utf-8",
    )
    _git(main_repo, "add", "test_legacy.py", "test_feature.py")
    _git(main_repo, "commit", "-m", "initial commit")

    worktree_dir = tmp_path / "wt-feature"
    _git(main_repo, "worktree", "add", "-b", "feat-diff", str(worktree_dir), "main")

    # Modify only test_feature.py in worktree with a new tautological test
    (worktree_dir / "test_feature.py").write_text(
        "def test_existing_clean():\n"
        "    value = 3 * 3\n"
        "    assert value == 9\n\n"
        "def test_new_tautology():\n"
        "    assert True\n",
        encoding="utf-8",
    )

    monkeypatch.chdir(worktree_dir)
    result = pytester.runpytest(
        "--tautology-only",
        "--tautology-diff",
        "--tautology-base=main",
        str(worktree_dir),
    )

    assert result.ret == pytest.ExitCode.TESTS_FAILED
    stdout = result.stdout.str()
    assert "TAU002" in stdout
    assert "test_new_tautology" in stdout
    assert "TAU001" not in stdout
    assert "test_old_assertion_free" not in stdout


def test_invalid_config_and_git_diff_errors_raise_usage_error(
    pytester: pytest.Pytester,
) -> None:
    pytester.makepyfile(
        test_ok="""
        def test_ok():
            assert 1 + 1 == 2
        """
    )

    bad_fail_on = pytester.runpytest("--tautology-only", "--tautology-fail-on=invalid")
    assert bad_fail_on.ret == pytest.ExitCode.USAGE_ERROR
    assert "configuration error" in bad_fail_on.stderr.str()

    bad_select = pytester.runpytest("--tautology-only", "--tautology-select=TAU999")
    assert bad_select.ret == pytest.ExitCode.USAGE_ERROR
    assert "configuration error" in bad_select.stderr.str()

    not_a_git_repo = pytester.runpytest("--tautology-only", "--tautology-diff")
    assert not_a_git_repo.ret == pytest.ExitCode.USAGE_ERROR
    assert "git diff error" in not_a_git_repo.stderr.str()


def test_unique_item_paths_skips_non_python_items(
    pytester: pytest.Pytester,
    tmp_path: Path,
) -> None:
    from types import SimpleNamespace

    from pytest_tautology.plugin import _unique_item_paths

    py_file = tmp_path / "test_real.py"
    txt_file = tmp_path / "guide.txt"
    md_file = tmp_path / "README.md"
    items: list[object] = [
        SimpleNamespace(path=txt_file),
        SimpleNamespace(path=py_file),
        SimpleNamespace(path=md_file),
        SimpleNamespace(path=None),
        SimpleNamespace(path=py_file),
    ]
    assert _unique_item_paths(items) == [py_file]  # type: ignore[arg-type]

    # Integration check: doctest .txt file collected alongside a .py test is not counted as scanned.
    pytester.makepyfile(
        test_py="""
        def test_ok():
            value = 2 + 2
            assert value == 4
        """
    )
    (pytester.path / "doctest_notes.txt").write_text(">>> 1 + 1\n2\n", encoding="utf-8")
    json_file = pytester.path / "audit.json"

    result = pytester.runpytest(
        "--tautology-only",
        "--doctest-glob=*.txt",
        f"--tautology-json={json_file}",
    )

    assert result.ret == pytest.ExitCode.OK
    payload = json.loads(json_file.read_text(encoding="utf-8"))
    assert payload["files_scanned"] == 1


@pytest.mark.parametrize(
    ("initial_status", "expected_status"),
    [
        (pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED),
        (pytest.ExitCode.NO_TESTS_COLLECTED, pytest.ExitCode.TESTS_FAILED),
        (pytest.ExitCode.INTERRUPTED, pytest.ExitCode.INTERRUPTED),
        (pytest.ExitCode.INTERNAL_ERROR, pytest.ExitCode.INTERNAL_ERROR),
        (pytest.ExitCode.USAGE_ERROR, pytest.ExitCode.USAGE_ERROR),
    ],
)
def test_sessionfinish_preserves_abnormal_exit_codes(
    tmp_path: Path,
    initial_status: pytest.ExitCode,
    expected_status: pytest.ExitCode,
) -> None:
    from types import SimpleNamespace

    from pytest_tautology.config import TautologyConfig
    from pytest_tautology.core.engine import AuditResult, TautologyEngine
    from pytest_tautology.core.protocol import Finding
    from pytest_tautology.plugin import _STATE_KEY, _PluginState, pytest_sessionfinish

    cfg = TautologyConfig(fail_on="error")
    finding = Finding(
        rule_id="TAU002",
        severity="error",
        file_path=str(tmp_path / "test_bad.py"),
        line=2,
        test_name="test_bad",
        message="Tautology.",
        remediation_hint="Fix it.",
    )
    state = _PluginState(
        config=cfg,
        engine=TautologyEngine(cfg),
        only=False,
        result=AuditResult(
            files_scanned=1,
            tests_scanned=1,
            findings=(finding,),
            integrity_score=60,
            file_scores={str(tmp_path / "test_bad.py"): 60},
        ),
    )
    stash = pytest.Stash()
    stash[_STATE_KEY] = state
    fake_session = SimpleNamespace(
        config=SimpleNamespace(stash=stash, rootpath=tmp_path),
        exitstatus=initial_status,
    )

    pytest_sessionfinish(fake_session, int(initial_status))  # type: ignore[arg-type]

    assert fake_session.exitstatus == expected_status
