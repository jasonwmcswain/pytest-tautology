"""Tests for the rule engine, inline/marker suppressions, and diff scoping."""

from __future__ import annotations

from pathlib import Path

import pytest

from pytest_tautology.config import TautologyConfig
from pytest_tautology.core.context import ParsedTestContext
from pytest_tautology.core.engine import (
    AuditResult,
    TautologyEngine,
    parse_inline_suppressions,
)
from pytest_tautology.core.protocol import FailOnLevel, Finding, Severity


class _CustomRule:
    """Minimal custom rule implementing the TautologyRule protocol."""

    rule_id: str = "CUSTOM001"
    default_severity: Severity = "warning"

    def check(self, ctx: ParsedTestContext) -> list[Finding]:
        return [
            Finding(
                rule_id=self.rule_id,
                severity=self.default_severity,
                file_path=ctx.file_path,
                line=ctx.node.lineno,
                test_name=ctx.qualname,
                message=f"Custom finding on {ctx.qualname}",
                remediation_hint="Fix custom violation.",
            )
        ]


def _make_finding(
    *,
    rule_id: str = "TAU001",
    severity: Severity = "error",
    file_path: str = "tests/test_sample.py",
    line: int = 1,
    test_name: str = "test_sample",
) -> Finding:
    return Finding(
        rule_id=rule_id,
        severity=severity,
        file_path=file_path,
        line=line,
        test_name=test_name,
        message="sample finding",
        remediation_hint="fix it",
    )


class TestParseInlineSuppressions:
    def test_single_rule_suppression(self) -> None:
        lines = [
            "def test_example():",
            "    assert True  # tautology: ignore[TAU005]",
        ]
        assert parse_inline_suppressions(lines) == {2: {"TAU005"}}

    def test_multiple_comma_separated_rules(self) -> None:
        lines = [
            "def test_example():  # tautology: ignore[TAU001, TAU004]",
            "    pass",
        ]
        assert parse_inline_suppressions(lines) == {1: {"TAU001", "TAU004"}}

    def test_bare_ignore_returns_wildcard(self) -> None:
        lines = [
            "def test_example():  # tautology: ignore",
            "    pass",
        ]
        assert parse_inline_suppressions(lines) == {1: {"*"}}

    def test_case_insensitivity_of_ignore_and_rule_ids(self) -> None:
        lines = [
            "def test_a():  # TAUTOLOGY: IGNORE[tau001, Tau002]",
            "    assert True  # tautology: Ignore  # reason",
        ]
        assert parse_inline_suppressions(lines) == {
            1: {"TAU001", "TAU002"},
            2: {"*"},
        }

    def test_non_matching_comments_and_strings_are_ignored(self) -> None:
        lines = [
            "# regular comment",
            "# tautology: not_an_ignore",
            "# tautology: ignore_other[TAU001]",
            "# tautology: ignore[unclosed",
            'msg = "# tautology: ignore[TAU001]"',
            "assert msg == '# tautology: ignore'",
        ]
        assert parse_inline_suppressions(lines) == {}

    def test_coexists_with_noqa_comment(self) -> None:
        lines = [
            "assert True  # noqa: E501  # tautology: ignore[TAU002] -- intentional",
        ]
        assert parse_inline_suppressions(lines) == {1: {"TAU002"}}

    def test_wildcard_brackets_empty_tokens_and_token_error_fallback(self) -> None:
        assert parse_inline_suppressions([]) == {}
        assert parse_inline_suppressions(
            [
                "x = 1  # tautology: ignore[*]",
                "y = 2  # tautology: ignore[TAU001, , TAU002]",
            ]
        ) == {1: {"*"}, 2: {"TAU001", "TAU002"}}
        # Unclosed bracket triggers TokenError fallback and still parses directives.
        assert parse_inline_suppressions(
            [
                "x = (1 + 2  # tautology: ignore[TAU003]",
            ]
        ) == {1: {"TAU003"}}


class TestSuppressionsInEngine:
    def test_inline_suppression_on_finding_line(self, tmp_path: Path) -> None:
        test_file = tmp_path / "test_inline_finding.py"
        test_file.write_text(
            "def test_suppressed_line():\n"
            "    assert True  # tautology: ignore[TAU002]\n"
            "\n"
            "def test_unsuppressed_line():\n"
            "    assert True\n",
            encoding="utf-8",
        )
        engine = TautologyEngine(TautologyConfig(select=("TAU002",)))
        result = engine.audit_files([test_file])

        assert isinstance(result, AuditResult)
        assert result.files_scanned == 1
        assert result.tests_scanned == 2
        assert len(result.findings) == 1
        assert result.findings[0].test_name == "test_unsuppressed_line"
        assert result.findings[0].rule_id == "TAU002"

    def test_inline_suppression_on_def_line(self, tmp_path: Path) -> None:
        test_file = tmp_path / "test_inline_def.py"
        test_file.write_text(
            "def test_suppressed_def():  # tautology: ignore[TAU002]\n"
            "    assert True\n"
            "\n"
            "def test_suppressed_bare():  # tautology: ignore\n"
            "    assert True\n"
            "\n"
            "def test_wrong_rule_id():  # tautology: ignore[TAU005]\n"
            "    assert True\n",
            encoding="utf-8",
        )
        engine = TautologyEngine(TautologyConfig(select=("TAU002",)))
        result = engine.audit_files([test_file])

        assert [f.test_name for f in result.findings] == ["test_wrong_rule_id"]

    def test_marker_suppression_specific_and_bare(self, tmp_path: Path) -> None:
        test_file = tmp_path / "test_markers.py"
        test_file.write_text(
            "import pytest\n"
            "\n"
            "@pytest.mark.tautology_ignore('TAU001')\n"
            "def test_marker_specific():\n"
            "    x = 1 + 1\n"
            "\n"
            "@pytest.mark.tautology_ignore\n"
            "def test_marker_bare():\n"
            "    assert True\n"
            "\n"
            "@pytest.mark.tautology_ignore('TAU001')\n"
            "def test_marker_other_rule_still_fires():\n"
            "    assert True\n",
            encoding="utf-8",
        )
        engine = TautologyEngine(TautologyConfig(select=("TAU001", "TAU002")))
        result = engine.audit_files([test_file])

        assert [(f.test_name, f.rule_id) for f in result.findings] == [
            ("test_marker_other_rule_still_fires", "TAU002"),
        ]


class TestRuleFilteringAndExclusion:
    def test_select_and_ignore_filtering_ignore_wins(self) -> None:
        default_engine = TautologyEngine(TautologyConfig())
        assert [r.rule_id for r in default_engine.active_rules()] == [
            "TAU001",
            "TAU002",
            "TAU003",
            "TAU004",
            "TAU005",
            "TAU006",
            "TAU007",
            "TAU008",
        ]

        selected_engine = TautologyEngine(TautologyConfig(select=("TAU001", "TAU002", "TAU005")))
        assert [r.rule_id for r in selected_engine.active_rules()] == [
            "TAU001",
            "TAU002",
            "TAU005",
        ]

        conflict_engine = TautologyEngine(
            TautologyConfig(select=("TAU001", "TAU002"), ignore=("TAU002",))
        )
        assert [r.rule_id for r in conflict_engine.active_rules()] == ["TAU001"]

    def test_exclude_glob_filtering(self, tmp_path: Path) -> None:
        legacy_dir = tmp_path / "tests" / "legacy" / "nested"
        active_dir = tmp_path / "tests" / "unit"
        legacy_dir.mkdir(parents=True)
        active_dir.mkdir(parents=True)

        legacy_file = legacy_dir / "test_old.py"
        legacy_file.write_text("def test_old():\n    assert True\n", encoding="utf-8")

        active_file = active_dir / "test_active.py"
        active_file.write_text("def test_active():\n    assert True\n", encoding="utf-8")

        engine = TautologyEngine(TautologyConfig(select=("TAU002",), exclude=("tests/legacy/**",)))

        assert engine.is_excluded(legacy_file, root=tmp_path) is True
        assert engine.is_excluded(active_file, root=tmp_path) is False
        assert engine.is_excluded(Path("tests/legacy/test_top.py")) is True
        assert engine.is_excluded(Path("tests/unit/test_top.py")) is False

        result = engine.audit_files([legacy_file, active_file], root=tmp_path)
        assert result.files_scanned == 1
        assert result.tests_scanned == 1
        assert [f.test_name for f in result.findings] == ["test_active"]


class TestLineFilterScoping:
    def test_line_filter_audits_only_overlapping_tests(self, tmp_path: Path) -> None:
        file_a = tmp_path / "test_a.py"
        file_a.write_text(
            "def test_first():\n"  # line 1
            "    assert True\n"  # line 2
            "\n"  # line 3
            "def test_second():\n"  # line 4
            "    assert True\n",  # line 5
            encoding="utf-8",
        )
        file_b = tmp_path / "test_b.py"
        file_b.write_text(
            "def test_whole_file_one():\n"
            "    assert True\n"
            "\n"
            "def test_whole_file_two():\n"
            "    assert True\n",
            encoding="utf-8",
        )
        file_c = tmp_path / "test_c.py"
        file_c.write_text(
            "def test_unmodified():\n    assert True\n",
            encoding="utf-8",
        )

        engine = TautologyEngine(TautologyConfig(select=("TAU002",)))
        result = engine.audit_files(
            [file_a, file_b, file_c],
            line_filter={
                file_a: {5},
                file_b: None,
            },
        )

        assert result.files_scanned == 2
        assert result.tests_scanned == 3
        assert [f.test_name for f in result.findings] == [
            "test_second",
            "test_whole_file_one",
            "test_whole_file_two",
        ]


class TestShouldFail:
    @pytest.mark.parametrize(
        ("fail_on", "severities", "expected"),
        [
            ("error", ("error",), True),
            ("error", ("warning", "info"), False),
            ("warning", ("error",), True),
            ("warning", ("warning",), True),
            ("warning", ("info",), False),
            ("info", ("info",), True),
            ("info", (), False),
            ("none", ("error", "warning", "info"), False),
        ],
    )
    def test_should_fail_thresholds(
        self,
        fail_on: FailOnLevel,
        severities: tuple[Severity, ...],
        expected: bool,
    ) -> None:
        engine = TautologyEngine(TautologyConfig(fail_on=fail_on))
        findings = [_make_finding(severity=sev) for sev in severities]
        assert engine.should_fail(findings) is expected


class TestCustomRuleAndScoring:
    def test_custom_rule_registration_and_class_qualname_scoring(self, tmp_path: Path) -> None:
        test_file = tmp_path / "test_custom.py"
        test_file.write_text(
            "class TestSuite:\n    def test_method(self):\n        assert 1 + 1 == 2\n",
            encoding="utf-8",
        )

        engine = TautologyEngine(TautologyConfig(), rules=[_CustomRule()])
        result = engine.audit_files([test_file])

        assert result.files_scanned == 1
        assert result.tests_scanned == 1
        assert len(result.findings) == 1
        assert result.findings[0].rule_id == "CUSTOM001"
        assert result.findings[0].test_name == "TestSuite.test_method"
        # Single warning finding deducts 15 from 100 -> 85.
        assert result.integrity_score == 85
        assert result.file_scores == {str(test_file): 85}

    def test_exclude_variants_and_resilient_file_handling(self, tmp_path: Path) -> None:
        gen_file = tmp_path / "sub" / "test_foo_generated.py"
        gen_file.parent.mkdir(parents=True)
        gen_file.write_text("def test_gen():\n    assert True\n", encoding="utf-8")

        empty_file = tmp_path / "test_empty.py"
        empty_file.write_text("# no tests here\n", encoding="utf-8")

        missing_file = tmp_path / "does_not_exist.py"

        engine = TautologyEngine(
            TautologyConfig(exclude=("**/conftest.py", "*_generated.py", "tests/legacy/**"))
        )
        assert engine.is_excluded(Path("conftest.py")) is True
        assert engine.is_excluded(Path("tests/conftest.py")) is True
        assert engine.is_excluded(gen_file) is True
        assert engine.is_excluded(tmp_path / "tests" / "legacy" / "test_old.py") is True

        result = engine.audit_files([gen_file, empty_file, empty_file, missing_file])
        assert result.files_scanned == 1
        assert result.tests_scanned == 0
        assert result.findings == ()
        assert result.integrity_score == 100
