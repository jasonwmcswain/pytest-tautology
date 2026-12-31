from __future__ import annotations

from pytest_tautology.core.protocol import Finding, Severity
from pytest_tautology.core.scoring import SEVERITY_PENALTY, calculate_scores


def _finding(
    file_path: str,
    test_name: str,
    severity: Severity,
    rule_id: str = "TAU001",
    line: int = 1,
) -> Finding:
    return Finding(
        rule_id=rule_id,
        severity=severity,
        file_path=file_path,
        line=line,
        test_name=test_name,
        message="msg",
        remediation_hint="hint",
    )


def test_severity_penalty_values() -> None:
    assert SEVERITY_PENALTY == {"error": 40, "warning": 15, "info": 5}


def test_empty_test_list_returns_100_and_empty_dict() -> None:
    suite_score, file_scores = calculate_scores([], [])
    assert suite_score == 100
    assert file_scores == {}


def test_clean_tests_return_100_for_suite_and_every_file() -> None:
    test_keys = [
        ("tests/test_a.py", "test_one"),
        ("tests/test_a.py", "test_two"),
        ("tests/test_b.py", "test_three"),
    ]
    suite_score, file_scores = calculate_scores(test_keys, [])
    assert suite_score == 100
    assert file_scores == {
        "tests/test_a.py": 100,
        "tests/test_b.py": 100,
    }


def test_single_test_with_one_error_and_clamping_at_zero() -> None:
    keys = [("tests/test_a.py", "test_one")]

    one_err = [_finding("tests/test_a.py", "test_one", "error")]
    suite_one, files_one = calculate_scores(keys, one_err)
    assert suite_one == 60
    assert files_one == {"tests/test_a.py": 60}

    three_errs = [
        _finding("tests/test_a.py", "test_one", "error", "TAU001", 1),
        _finding("tests/test_a.py", "test_one", "error", "TAU002", 2),
        _finding("tests/test_a.py", "test_one", "error", "TAU004", 3),
    ]
    suite_clamped, files_clamped = calculate_scores(keys, three_errs)
    assert suite_clamped == 0
    assert files_clamped == {"tests/test_a.py": 0}


def test_100_tests_with_one_info_finding_capped_at_99() -> None:
    keys = [("tests/test_large.py", f"test_{i}") for i in range(100)]
    findings = [_finding("tests/test_large.py", "test_0", "info", "TAU008")]

    suite_score, file_scores = calculate_scores(keys, findings)
    assert suite_score == 99
    assert file_scores == {"tests/test_large.py": 99}


def test_per_file_scores_computed_independently() -> None:
    keys = [
        ("tests/test_clean.py", "test_ok_1"),
        ("tests/test_clean.py", "test_ok_2"),
        ("tests/test_dirty.py", "test_bad_error"),
        ("tests/test_dirty.py", "test_bad_warn"),
    ]
    findings = [
        _finding("tests/test_dirty.py", "test_bad_error", "error", "TAU001"),
        _finding("tests/test_dirty.py", "test_bad_warn", "warning", "TAU005"),
    ]

    suite_score, file_scores = calculate_scores(keys, findings)
    # test_clean: (100 + 100) / 2 = 100
    # test_dirty: (60 + 85) / 2 = 72.5 -> round(72.5) == 72
    # suite: (100 + 100 + 60 + 85) / 4 = 86.25 -> round(86.25) == 86
    assert file_scores == {
        "tests/test_clean.py": 100,
        "tests/test_dirty.py": 72,
    }
    assert suite_score == 86
