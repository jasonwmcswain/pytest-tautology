"""Per-file and suite-wide Test Integrity Score calculation."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

from pytest_tautology.core.protocol import Finding, Severity

SEVERITY_PENALTY: dict[Severity, int] = {
    "error": 40,
    "warning": 15,
    "info": 5,
}


def calculate_scores(
    test_keys: Sequence[tuple[str, str]],
    findings: Sequence[Finding],
) -> tuple[int, dict[str, int]]:
    """Compute `(suite_score, file_scores)` on a 0-100 scale.

    Each test starts at 100 and loses `SEVERITY_PENALTY[severity]` per finding,
    clamped to `[0, 100]`. Per-file scores and the suite score are rounded means
    of their test scores, capped at 99 whenever any finding exists for that scope.
    """
    if not test_keys:
        return 100, {}

    penalties_by_test: dict[tuple[str, str], int] = defaultdict(int)
    files_with_findings: set[str] = set()
    for finding in findings:
        penalties_by_test[(finding.file_path, finding.test_name)] += SEVERITY_PENALTY[
            finding.severity
        ]
        files_with_findings.add(finding.file_path)

    scores_by_file: dict[str, list[int]] = defaultdict(list)
    all_test_scores: list[int] = []
    for file_path, test_name in test_keys:
        penalty = penalties_by_test.get((file_path, test_name), 0)
        test_score = max(0, 100 - penalty)
        scores_by_file[file_path].append(test_score)
        all_test_scores.append(test_score)

    file_scores: dict[str, int] = {}
    for file_path, scores in scores_by_file.items():
        avg = round(sum(scores) / len(scores))
        if file_path in files_with_findings:
            avg = min(99, avg)
        file_scores[file_path] = avg

    suite_score = round(sum(all_test_scores) / len(all_test_scores))
    if findings:
        suite_score = min(99, suite_score)

    return suite_score, file_scores


__all__ = [
    "SEVERITY_PENALTY",
    "calculate_scores",
]
