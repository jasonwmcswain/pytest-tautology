"""Core data contracts and rule protocol for pytest-tautology."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    from pytest_tautology.core.context import ParsedTestContext  # ty: ignore[import-not-found]

Severity = Literal["error", "warning", "info"]
FailOnLevel = Literal["error", "warning", "info", "none"]

SEVERITY_RANK: dict[Severity, int] = {
    "info": 1,
    "warning": 2,
    "error": 3,
}


@dataclass(frozen=True, slots=True)
class Finding:
    """A single static audit finding reported for a test."""

    rule_id: str
    severity: Severity
    file_path: str
    line: int
    test_name: str
    message: str
    remediation_hint: str


class TautologyRule(Protocol):
    """Protocol implemented by all deterministic AST audit rules."""

    rule_id: str
    default_severity: Severity

    def check(self, ctx: ParsedTestContext) -> list[Finding]:
        """Inspect a parsed test file context and return any findings."""
        ...


__all__ = [
    "FailOnLevel",
    "Finding",
    "SEVERITY_RANK",
    "Severity",
    "TautologyRule",
]
