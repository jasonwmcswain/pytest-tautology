from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pytest_tautology import __version__
from pytest_tautology.core.engine import AuditResult
from pytest_tautology.core.protocol import Finding
from pytest_tautology.reporters import (
    build_agent_json_payload,
    build_sarif_payload,
    format_terminal_report,
    write_agent_json,
    write_sarif,
)
from pytest_tautology.reporters.json_agent import (
    build_agent_json_payload as direct_build_agent_json,
)
from pytest_tautology.reporters.json_agent import (
    write_agent_json as direct_write_agent_json,
)
from pytest_tautology.reporters.sarif import (
    build_sarif_payload as direct_build_sarif,
)
from pytest_tautology.reporters.sarif import (
    write_sarif as direct_write_sarif,
)
from pytest_tautology.reporters.terminal import (
    format_terminal_report as direct_format_terminal,
)
from pytest_tautology.rules import RULE_METADATA


def _sample_findings() -> tuple[Finding, ...]:
    return (
        Finding(
            rule_id="TAU004",
            severity="error",
            file_path="tests/test_billing.py",
            line=14,
            test_name="test_charge",
            message="Mock echo: asserted direct mock return value.",
            remediation_hint="Assert real state transitions instead of mocked return values.",
        ),
        Finding(
            rule_id="TAU005",
            severity="warning",
            file_path="tests/test_billing.py",
            line=28,
            test_name="test_checkout_flow",
            message="Test defines 4 patches, exceeding max_mocks=3.",
            remediation_hint="Inject fakes or refactor collaborators to reduce patching.",
        ),
        Finding(
            rule_id="TAU008",
            severity="info",
            file_path="tests/test_billing.py",
            line=42,
            test_name="test_discount_matrix",
            message="Test body cyclomatic complexity is 6 (threshold 4).",
            remediation_hint="Replace branching in the test with @pytest.mark.parametrize.",
        ),
    )


def _sample_result() -> AuditResult:
    return AuditResult(
        files_scanned=2,
        tests_scanned=5,
        findings=_sample_findings(),
        integrity_score=74,
        file_scores={"tests/test_billing.py": 65, "tests/test_clean.py": 100},
    )


def _clean_result() -> AuditResult:
    return AuditResult(
        files_scanned=3,
        tests_scanned=10,
        findings=(),
        integrity_score=100,
        file_scores={
            "tests/test_a.py": 100,
            "tests/test_b.py": 100,
            "tests/test_c.py": 100,
        },
    )


def test_reporters_package_reexports() -> None:
    assert format_terminal_report is direct_format_terminal
    assert build_agent_json_payload is direct_build_agent_json
    assert write_agent_json is direct_write_agent_json
    assert build_sarif_payload is direct_build_sarif
    assert write_sarif is direct_write_sarif


def test_format_terminal_report_clean_suite() -> None:
    output = format_terminal_report(_clean_result())

    assert "100/100" in output
    assert "0 findings" in output
    assert (
        "Test Integrity Score: 100/100 (3 files, 10 tests, 0 errors, 0 warnings, 0 info)" in output
    )


def test_format_terminal_report_with_findings() -> None:
    output = format_terminal_report(_sample_result())

    assert (
        "tests/test_billing.py:14 [TAU004] (error) test_charge: "
        "Mock echo: asserted direct mock return value." in output
    )
    assert "Hint: Assert real state transitions instead of mocked return values." in output
    assert (
        "tests/test_billing.py:28 [TAU005] (warning) test_checkout_flow: "
        "Test defines 4 patches, exceeding max_mocks=3." in output
    )
    assert (
        "tests/test_billing.py:42 [TAU008] (info) test_discount_matrix: "
        "Test body cyclomatic complexity is 6 (threshold 4)." in output
    )
    assert "Test Integrity Score: 74/100 (2 files, 5 tests, 1 errors, 1 warnings, 1 info)" in output


def test_format_terminal_report_skips_empty_remediation_hint() -> None:
    result = AuditResult(
        files_scanned=1,
        tests_scanned=1,
        findings=(
            Finding(
                rule_id="TAU001",
                severity="error",
                file_path="tests/test_empty.py",
                line=3,
                test_name="test_nothing",
                message="No assertions.",
                remediation_hint="",
            ),
        ),
        integrity_score=60,
        file_scores={"tests/test_empty.py": 60},
    )

    output = format_terminal_report(result)

    assert "tests/test_empty.py:3 [TAU001] (error) test_nothing: No assertions." in output
    assert "Hint:" not in output


def test_build_agent_json_payload_schema_and_values() -> None:
    payload: dict[str, Any] = build_agent_json_payload(_sample_result())

    assert set(payload.keys()) == {"integrity_score", "files_scanned", "findings"}
    assert payload["integrity_score"] == 74
    assert payload["files_scanned"] == 2
    assert isinstance(payload["findings"], list)
    assert len(payload["findings"]) == 3

    expected_keys = {
        "rule_id",
        "severity",
        "file",
        "line",
        "test",
        "message",
        "remediation_hint",
    }
    for entry in payload["findings"]:
        assert set(entry.keys()) == expected_keys

    first = payload["findings"][0]
    assert first == {
        "rule_id": "TAU004",
        "severity": "error",
        "file": "tests/test_billing.py",
        "line": 14,
        "test": "test_charge",
        "message": "Mock echo: asserted direct mock return value.",
        "remediation_hint": "Assert real state transitions instead of mocked return values.",
    }


def test_build_agent_json_payload_clean_suite() -> None:
    payload: dict[str, Any] = build_agent_json_payload(_clean_result())

    assert payload == {
        "integrity_score": 100,
        "files_scanned": 3,
        "findings": [],
    }


def test_write_agent_json_creates_parents_and_writes_utf8(tmp_path: Path) -> None:
    result = AuditResult(
        files_scanned=1,
        tests_scanned=1,
        findings=(
            Finding(
                rule_id="TAU002",
                severity="error",
                file_path="tests/test_unicode.py",
                line=7,
                test_name="test_tautology",
                message="Tautological assertion — always True.",
                remediation_hint="Assert against expected output → verify behavior.",
            ),
        ),
        integrity_score=60,
        file_scores={"tests/test_unicode.py": 60},
    )
    target = tmp_path / "nested" / "reports" / "tautology.json"

    written = write_agent_json(result, str(target))

    assert written == target
    assert target.is_file()
    raw = target.read_text(encoding="utf-8")
    parsed = json.loads(raw)
    assert parsed == build_agent_json_payload(result)
    assert "Tautological assertion — always True." in raw


def test_build_sarif_payload_schema_rules_and_results() -> None:
    payload: dict[str, Any] = build_sarif_payload(_sample_result())

    assert payload["$schema"] == "https://json.schemastore.org/sarif-2.1.0.json"
    assert payload["version"] == "2.1.0"
    assert isinstance(payload["runs"], list)
    assert len(payload["runs"]) == 1

    run = payload["runs"][0]
    driver = run["tool"]["driver"]
    assert driver["name"] == "pytest-tautology"
    assert driver["version"] == __version__
    assert driver["version"] == "1.0.1"
    assert driver["informationUri"] == "https://github.com/jasonwmcswain/pytest-tautology"

    rules = driver["rules"]
    rule_ids = [r["id"] for r in rules]
    assert rule_ids == list(RULE_METADATA.keys())
    assert len(rules) == 8

    rules_by_id = {r["id"]: r for r in rules}
    assert rules_by_id["TAU001"]["defaultConfiguration"]["level"] == "error"
    assert rules_by_id["TAU003"]["defaultConfiguration"]["level"] == "warning"
    assert rules_by_id["TAU008"]["defaultConfiguration"]["level"] == "note"
    for rule_id, (name, _severity, description) in RULE_METADATA.items():
        assert rules_by_id[rule_id]["name"] == name
        assert rules_by_id[rule_id]["shortDescription"]["text"] == description

    results = run["results"]
    assert len(results) == 3
    assert [r["level"] for r in results] == ["error", "warning", "note"]

    first = results[0]
    assert first["ruleId"] == "TAU004"
    assert first["level"] == "error"
    assert first["message"] == {"text": "Mock echo: asserted direct mock return value."}
    phys = first["locations"][0]["physicalLocation"]
    assert phys["artifactLocation"]["uri"] == "tests/test_billing.py"
    assert phys["region"]["startLine"] == 14
    assert first["properties"] == {
        "test": "test_charge",
        "remediation_hint": "Assert real state transitions instead of mocked return values.",
    }


def test_build_sarif_payload_custom_rules_and_uri_normalization() -> None:
    result = AuditResult(
        files_scanned=1,
        tests_scanned=2,
        findings=(
            Finding(
                rule_id="CUSTOM001",
                severity="info",
                file_path=r"tests\unit\test_win.py",
                line=0,
                test_name="test_custom_a",
                message="Custom finding A.",
                remediation_hint="Fix A.",
            ),
            Finding(
                rule_id="CUSTOM001",
                severity="info",
                file_path=r"tests\unit\test_win.py",
                line=12,
                test_name="test_custom_b",
                message="Custom finding B.",
                remediation_hint="Fix B.",
            ),
        ),
        integrity_score=95,
        file_scores={r"tests\unit\test_win.py": 95},
    )

    payload: dict[str, Any] = build_sarif_payload(result)
    run = payload["runs"][0]
    rule_ids = [r["id"] for r in run["tool"]["driver"]["rules"]]

    assert rule_ids.count("CUSTOM001") == 1
    assert len(rule_ids) == len(RULE_METADATA) + 1

    custom_rule = next(r for r in run["tool"]["driver"]["rules"] if r["id"] == "CUSTOM001")
    assert custom_rule["defaultConfiguration"]["level"] == "note"

    first_phys = run["results"][0]["locations"][0]["physicalLocation"]
    assert first_phys["artifactLocation"]["uri"] == "tests/unit/test_win.py"
    assert first_phys["region"]["startLine"] == 1

    second_phys = run["results"][1]["locations"][0]["physicalLocation"]
    assert second_phys["region"]["startLine"] == 12


def test_build_sarif_payload_clean_suite_still_declares_builtin_rules() -> None:
    payload: dict[str, Any] = build_sarif_payload(_clean_result())
    run = payload["runs"][0]

    assert len(run["tool"]["driver"]["rules"]) == 8
    assert run["results"] == []


def test_write_sarif_creates_parents_and_writes_utf8(tmp_path: Path) -> None:
    target = tmp_path / "artifacts" / "scan" / "results.sarif"

    written = write_sarif(_sample_result(), target)

    assert written == target
    assert target.is_file()
    parsed = json.loads(target.read_text(encoding="utf-8"))
    assert parsed == build_sarif_payload(_sample_result())


def test_sarif_relativizes_absolute_paths_against_base_dir(tmp_path: Path) -> None:
    repo_root = tmp_path / "repo"
    inside_file = repo_root / "tests" / "unit" / "test_inside.py"
    inside_file.parent.mkdir(parents=True)
    inside_file.write_text("def test_x():\n    assert True\n", encoding="utf-8")

    outside_file = tmp_path / "other" / "test_outside.py"
    outside_file.parent.mkdir(parents=True)
    outside_file.write_text("def test_y():\n    assert True\n", encoding="utf-8")

    result = AuditResult(
        files_scanned=3,
        tests_scanned=3,
        findings=(
            Finding(
                rule_id="TAU002",
                severity="error",
                file_path=str(inside_file),
                line=2,
                test_name="test_x",
                message="Inside finding.",
                remediation_hint="Fix x.",
            ),
            Finding(
                rule_id="TAU002",
                severity="error",
                file_path=str(outside_file),
                line=2,
                test_name="test_y",
                message="Outside finding.",
                remediation_hint="Fix y.",
            ),
            Finding(
                rule_id="TAU002",
                severity="error",
                file_path="tests/test_rel.py",
                line=5,
                test_name="test_rel",
                message="Relative finding.",
                remediation_hint="Fix rel.",
            ),
        ),
        integrity_score=60,
        file_scores={
            str(inside_file): 60,
            str(outside_file): 60,
            "tests/test_rel.py": 60,
        },
    )

    payload: dict[str, Any] = build_sarif_payload(result, base_dir=repo_root)
    uris = [
        entry["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
        for entry in payload["runs"][0]["results"]
    ]

    assert uris == [
        "tests/unit/test_inside.py",
        str(outside_file).replace("\\", "/"),
        "tests/test_rel.py",
    ]
    assert not uris[0].startswith("/")

    sarif_file = tmp_path / "out" / "rel.sarif"
    write_sarif(result, sarif_file, base_dir=repo_root)
    written_payload = json.loads(sarif_file.read_text(encoding="utf-8"))
    assert written_payload == payload
