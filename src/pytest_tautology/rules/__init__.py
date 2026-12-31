"""Built-in AST audit rules and rule metadata registry for pytest-tautology."""

from __future__ import annotations

from pytest_tautology.core.protocol import Severity, TautologyRule
from pytest_tautology.rules.assertions import (
    AssertionFreeRule,
    BroadExceptionRule,
    TautologicalAssertionRule,
    VacuousExistenceRule,
)
from pytest_tautology.rules.mocking import (
    MirroredLogicRule,
    MockEchoRule,
    PatchExplosionRule,
    SutSelfMockingRule,
)

RULE_METADATA: dict[str, tuple[str, Severity, str]] = {
    "TAU001": (
        "assertion-free-test",
        "error",
        "Test contains no assertions, pytest.raises/warns checks, or assertion helper calls.",
    ),
    "TAU002": (
        "tautological-assertion",
        "error",
        "Assertion expression is unconditionally true.",
    ),
    "TAU003": (
        "vacuous-existence-check",
        "warning",
        "Test only checks existence, type, or bare truthiness without verifying concrete values.",
    ),
    "TAU004": (
        "mock-echo",
        "error",
        "Test asserts that a direct mock or patched call returns its configured return value.",
    ),
    "TAU005": (
        "patch-explosion",
        "warning",
        "Test uses more patches or monkeypatches than the configured maximum.",
    ),
    "TAU006": (
        "sut-self-mocking",
        "error",
        "Test patches or mocks the exact function or method name under test.",
    ),
    "TAU007": (
        "broad-exception",
        "warning",
        "Broad exception handler swallows errors or pytest.raises(Exception) lacks verification.",
    ),
    "TAU008": (
        "mirrored-logic",
        "info",
        "Test body has high cyclomatic complexity, suggesting mirrored production logic.",
    ),
}


def get_builtin_rules() -> list[TautologyRule]:
    """Return instances of all registered built-in AST rules in canonical rule-ID order."""
    return [
        AssertionFreeRule(),
        TautologicalAssertionRule(),
        VacuousExistenceRule(),
        MockEchoRule(),
        PatchExplosionRule(),
        SutSelfMockingRule(),
        BroadExceptionRule(),
        MirroredLogicRule(),
    ]


__all__ = [
    "AssertionFreeRule",
    "BroadExceptionRule",
    "MirroredLogicRule",
    "MockEchoRule",
    "PatchExplosionRule",
    "RULE_METADATA",
    "SutSelfMockingRule",
    "TautologicalAssertionRule",
    "VacuousExistenceRule",
    "get_builtin_rules",
]
