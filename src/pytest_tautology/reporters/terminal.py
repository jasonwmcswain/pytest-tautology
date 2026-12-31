"""Concise terminal summary formatter for pytest and CLI audit output."""

from __future__ import annotations

from pytest_tautology.core.engine import AuditResult


def format_terminal_report(result: AuditResult) -> str:
    """Format an `AuditResult` as a concise human-readable terminal report."""
    errors = sum(1 for finding in result.findings if finding.severity == "error")
    warnings = sum(1 for finding in result.findings if finding.severity == "warning")
    infos = sum(1 for finding in result.findings if finding.severity == "info")

    lines: list[str] = ["pytest-tautology static audit"]

    if not result.findings:
        lines.append("No issues found (0 findings).")
    else:
        for finding in result.findings:
            lines.append(
                f"{finding.file_path}:{finding.line} [{finding.rule_id}] "
                f"({finding.severity}) {finding.test_name}: {finding.message}"
            )
            if finding.remediation_hint:
                lines.append(f"  Hint: {finding.remediation_hint}")

    lines.append(
        f"Test Integrity Score: {result.integrity_score}/100 "
        f"({result.files_scanned} files, {result.tests_scanned} tests, "
        f"{errors} errors, {warnings} warnings, {infos} info)"
    )
    return "\n".join(lines)


__all__ = ["format_terminal_report"]
