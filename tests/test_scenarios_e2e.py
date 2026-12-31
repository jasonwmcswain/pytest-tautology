"""End-to-end scenario suite covering TAU001-TAU008 and 1,000-file performance benchmark."""

from __future__ import annotations

import json
import time
from pathlib import Path

from pytest_tautology.cli import main as cli_main
from pytest_tautology.config import TautologyConfig
from pytest_tautology.core.engine import TautologyEngine

_E2E_SUITE_SOURCE = """\
from unittest.mock import Mock, patch
import pytest


def compute_total(items):
    return sum(items)


def apply_discount(amount):
    return amount - 10


def assert_valid_order(order):
    assert order["id"] > 0


# --- TAU001: Assertion-Free Test ---
def test_tau001_no_assertions():
    total = compute_total([1, 2, 3])
    _ = total


def test_tau001_clean_with_helper():
    assert_valid_order({"id": 7})


@pytest.mark.skip(reason="not yet enabled")
def test_tau001_clean_skipped():
    compute_total([1, 2])


# --- TAU002: Tautological Assertion ---
def test_tau002_tautological():
    items = [1, 2, 3]
    assert True
    assert items == items
    assert len(items) >= 0


def test_tau002_clean_real_comparison():
    items = [10, 20, 12]
    assert compute_total(items) == 42


# --- TAU003: Vacuous Existence Check ---
def test_tau003_vacuous_only():
    result = {"status": "ok"}
    assert result is not None
    assert isinstance(result, dict)


@pytest.mark.smoke
def test_tau003_clean_smoke_marker():
    service = {"healthy": True}
    assert service is not None


def test_tau003_clean_with_value_assert():
    result = {"status": "ok"}
    assert result is not None
    assert result["status"] == "ok"


# --- TAU004: Mock Echo ---
def test_tau004_mock_echo():
    client = Mock(return_value=100)
    assert client() == 100


def test_tau004_clean_mock_transformed():
    client = Mock(return_value=100)
    assert apply_discount(client()) == 90


# --- TAU005: Patch Explosion ---
def test_tau005_patch_explosion(monkeypatch):
    monkeypatch.setattr("os.name", "a")
    monkeypatch.setattr("os.sep", "/")
    monkeypatch.setattr("os.extsep", ".")
    monkeypatch.setattr("os.linesep", "\\n")
    assert compute_total([1, 2]) == 3


def test_tau005_clean_three_patches(monkeypatch):
    monkeypatch.setattr("os.name", "a")
    monkeypatch.setattr("os.sep", "/")
    monkeypatch.setattr("os.extsep", ".")
    assert compute_total([1, 2]) == 3


# --- TAU006: SUT Self-Mocking ---
def test_calculate_tax():
    with patch("billing.calculate_tax") as mocked_tax:
        mocked_tax.return_value = 15
        result = apply_discount(mocked_tax(100))
        assert result == 5


def test_calculate_tax_clean_dependency():
    with patch("billing.fetch_tax_rate", return_value=0.15):
        total = compute_total([100, 15])
        assert total == 115


# --- TAU007: Swallowed / Broad Exception ---
def test_tau007_swallowed_and_broad():
    try:
        compute_total([1])
    except Exception:
        pass
    with pytest.raises(Exception):
        raise ValueError("boom")


def test_tau007_clean_specific_exception():
    with pytest.raises(ValueError):
        int("not-an-int")


def test_tau007_clean_broad_with_match():
    with pytest.raises(Exception, match="timeout"):
        raise RuntimeError("request timeout")


# --- TAU008: Mirrored Logic ---
def test_tau008_mirrored_logic():
    total = 0
    for idx in range(5):
        if idx % 2 == 0:
            total += idx
        elif idx == 3:
            total += 10
        else:
            total += 1
        if total > 5:
            total -= 1
    assert total > 0


@pytest.mark.parametrize("values,expected", [([1, 2], 3), ([4, 5], 9)])
def test_tau008_clean_parametrized_and_comprehension(values, expected):
    doubled = [v * 2 for v in values if v > 0]
    assert sum(doubled) == expected * 2


# --- Suppressions ---
def test_suppressed_inline():
    assert True  # tautology: ignore[TAU002]


@pytest.mark.tautology_ignore("TAU001")
def test_suppressed_marker():
    compute_total([1, 2, 3])
"""


def test_all_eight_rules_e2e_precision_and_clean_siblings(
    tmp_path: Path,
    capsys,
) -> None:
    suite_file = tmp_path / "test_comprehensive_suite.py"
    suite_file.write_text(_E2E_SUITE_SOURCE, encoding="utf-8")

    engine = TautologyEngine(TautologyConfig())
    result = engine.audit_files([suite_file], root=tmp_path)

    findings_by_test: dict[str, set[str]] = {}
    for finding in result.findings:
        findings_by_test.setdefault(finding.test_name, set()).add(finding.rule_id)

    expected_offenders: dict[str, set[str]] = {
        "test_tau001_no_assertions": {"TAU001"},
        "test_tau002_tautological": {"TAU002"},
        "test_tau003_vacuous_only": {"TAU003"},
        "test_tau004_mock_echo": {"TAU004"},
        "test_tau005_patch_explosion": {"TAU005"},
        "test_calculate_tax": {"TAU006"},
        "test_tau007_swallowed_and_broad": {"TAU007"},
        "test_tau008_mirrored_logic": {"TAU008"},
    }

    assert findings_by_test == expected_offenders

    all_triggered_rules = {f.rule_id for f in result.findings}
    assert all_triggered_rules == {f"TAU00{i}" for i in range(1, 9)}

    # Also verify full CLI pipeline writes valid JSON & SARIF reports
    json_out = tmp_path / "report.json"
    sarif_out = tmp_path / "report.sarif"
    rc = cli_main(
        [
            "check",
            str(tmp_path),
            "--json",
            str(json_out),
            "--sarif",
            str(sarif_out),
        ]
    )
    stdout = capsys.readouterr().out

    assert rc == 1
    assert "Test Integrity Score:" in stdout
    json_data = json.loads(json_out.read_text(encoding="utf-8"))
    assert {item["rule_id"] for item in json_data["findings"]} == all_triggered_rules
    sarif_data = json.loads(sarif_out.read_text(encoding="utf-8"))
    assert {item["ruleId"] for item in sarif_data["runs"][0]["results"]} == all_triggered_rules


def _is_tracing_active() -> bool:
    """Return True if Python line tracing or sys.monitoring coverage is active."""
    import sys

    if sys.gettrace() is not None:
        return True
    monitoring = getattr(sys, "monitoring", None)
    if monitoring is not None:
        return monitoring.get_tool(monitoring.COVERAGE_ID) is not None
    return False


def test_benchmark_1000_files_performance(tmp_path: Path) -> None:
    files: list[Path] = []
    for idx in range(1000):
        test_file = tmp_path / f"test_bench_{idx:04d}.py"
        test_file.write_text(
            f"def test_calc_{idx}():\n"
            f"    value = {idx} + 1\n"
            f"    assert value == {idx + 1}\n\n"
            f"def test_check_{idx}():\n"
            f"    items = [{idx}, {idx + 1}]\n"
            f"    assert sum(items) == {2 * idx + 1}\n",
            encoding="utf-8",
        )
        files.append(test_file)

    engine = TautologyEngine(TautologyConfig())

    start = time.perf_counter()
    result = engine.audit_files(files, root=tmp_path)
    elapsed_ms = (time.perf_counter() - start) * 1000.0

    assert result.files_scanned == 1000
    assert result.tests_scanned == 2000
    assert result.findings == ()
    assert result.integrity_score == 100

    budget_ms = 2000.0 if _is_tracing_active() else 1000.0
    assert elapsed_ms < budget_ms, (
        f"1,000-file audit took {elapsed_ms:.1f}ms (budget < {budget_ms:.0f}ms)"
    )
