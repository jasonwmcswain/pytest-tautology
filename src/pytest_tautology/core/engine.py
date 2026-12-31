"""Rule execution engine, inline/marker suppressions, and diff line scoping."""

from __future__ import annotations

import fnmatch
import io
import re
import tokenize
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from pytest_tautology.config import TautologyConfig
from pytest_tautology.core.context import ParsedTestContext, extract_test_contexts
from pytest_tautology.core.protocol import SEVERITY_RANK, Finding, TautologyRule
from pytest_tautology.core.scoring import calculate_scores
from pytest_tautology.rules import get_builtin_rules

_INLINE_SUPPRESSION_RE = re.compile(
    r"#\s*tautology\s*:\s*ignore\b(?:\s*\[\s*([^\]]*)\s*\]|(?!\s*\[))",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class AuditResult:
    """Aggregated static audit outcome across scanned test files."""

    files_scanned: int
    tests_scanned: int
    findings: tuple[Finding, ...]
    integrity_score: int
    file_scores: dict[str, int]


def _parse_comment_suppressions(comment_text: str) -> set[str]:
    """Extract suppressed rule IDs (or `{'*'}`) from a Python comment string."""
    rules: set[str] = set()
    for match in _INLINE_SUPPRESSION_RE.finditer(comment_text):
        raw_rules = match.group(1)
        if raw_rules is None:
            return {"*"}
        for token in raw_rules.split(","):
            cleaned = token.strip().upper()
            if not cleaned:
                continue
            if cleaned == "*":
                return {"*"}
            rules.add(cleaned)
    return rules


def _merge_suppression(
    suppressions: dict[int, set[str]],
    lineno: int,
    rules: set[str],
) -> None:
    """Merge extracted suppression rules into `suppressions[lineno]`."""
    if not rules:
        return
    if "*" in rules:
        suppressions[lineno] = {"*"}
        return
    existing = suppressions.get(lineno)
    if existing is None:
        suppressions[lineno] = set(rules)
    elif "*" not in existing:
        existing.update(rules)


def parse_inline_suppressions(source_lines: Sequence[str]) -> dict[int, set[str]]:
    """Parse 1-indexed `# tautology: ignore[...]` directives from Python source lines."""
    if not source_lines:
        return {}

    source_text = "\n".join(source_lines)
    if "tautology" not in source_text.lower():
        return {}

    suppressions: dict[int, set[str]] = {}

    try:
        tokens = tokenize.generate_tokens(io.StringIO(source_text).readline)
        for token in tokens:
            if token.type == tokenize.COMMENT:
                rules = _parse_comment_suppressions(token.string)
                _merge_suppression(suppressions, token.start[0], rules)
        return suppressions
    except (tokenize.TokenError, IndentationError):
        suppressions.clear()

    for lineno, line in enumerate(source_lines, start=1):
        rules = _parse_comment_suppressions(line)
        _merge_suppression(suppressions, lineno, rules)

    return suppressions


def _expand_double_star_variants(pattern: str) -> set[str]:
    """Generate glob variants allowing `**/` to match zero directory segments."""
    variants: set[str] = {pattern}
    queue: list[str] = [pattern]
    while queue:
        current = queue.pop()
        if "**/" in current:
            collapsed = current.replace("**/", "", 1)
            if collapsed and collapsed not in variants:
                variants.add(collapsed)
                queue.append(collapsed)
    return variants


def _matches_glob(posix_path: str, pattern: str, *, allow_suffix_match: bool) -> bool:
    """Match a POSIX path string against a glob pattern supporting `**`."""
    normalized_pattern = pattern.replace("\\", "/").strip()
    if normalized_pattern.startswith("./"):
        normalized_pattern = normalized_pattern[2:]
    if not normalized_pattern:
        return False

    normalized_path = posix_path[2:] if posix_path.startswith("./") else posix_path
    basename = PurePosixPath(normalized_path).name

    for variant in _expand_double_star_variants(normalized_pattern):
        if fnmatch.fnmatch(normalized_path, variant):
            return True
        if "/" not in variant and fnmatch.fnmatch(basename, variant):
            return True
        if (
            allow_suffix_match
            and not variant.startswith("/")
            and fnmatch.fnmatch(normalized_path, f"*/{variant}")
        ):
            return True

    return False


def _is_suppressed(rule_id: str, *suppression_sets: set[str]) -> bool:
    """Return True if `rule_id` is suppressed by any provided rule set."""
    normalized = rule_id.upper()
    return any("*" in rules or normalized in rules for rules in suppression_sets)


def _overlaps_changed_lines(ctx: ParsedTestContext, changed_lines: set[int] | None) -> bool:
    """Return True if `changed_lines` is None (whole file) or overlaps `[start_line, end_line]`."""
    if changed_lines is None:
        return True
    return any(ctx.start_line <= line <= ctx.end_line for line in changed_lines)


class TautologyEngine:
    """Runs active AST audit rules over test files with suppressions and diff scoping."""

    def __init__(
        self,
        config: TautologyConfig,
        rules: Sequence[TautologyRule] | None = None,
    ) -> None:
        self.config = config
        self._rules: list[TautologyRule] = list(rules) if rules is not None else get_builtin_rules()

    def active_rules(self) -> list[TautologyRule]:
        """Return enabled rules after applying `select` and `ignore` (`ignore` wins)."""
        selected = (
            {rule_id.upper() for rule_id in self.config.select}
            if self.config.select is not None
            else None
        )
        ignored = {rule_id.upper() for rule_id in self.config.ignore}

        active: list[TautologyRule] = []
        for rule in self._rules:
            rule_id = rule.rule_id.upper()
            if selected is not None and rule_id not in selected:
                continue
            if rule_id in ignored:
                continue
            active.append(rule)
        return active

    def is_excluded(self, path: Path, root: Path | None = None) -> bool:
        """Return True if `path` matches any configured `exclude` glob pattern."""
        if not self.config.exclude:
            return False

        allow_suffix_match = False
        if root is not None:
            try:
                candidate = path.resolve().relative_to(root.resolve()).as_posix()
            except ValueError:
                candidate = path.as_posix()
        elif path.is_absolute():
            try:
                candidate = path.resolve().relative_to(Path.cwd().resolve()).as_posix()
            except ValueError:
                candidate = path.as_posix()
                allow_suffix_match = True
        else:
            candidate = path.as_posix()

        return any(
            _matches_glob(candidate, pattern, allow_suffix_match=allow_suffix_match)
            for pattern in self.config.exclude
        )

    def audit_files(
        self,
        paths: Sequence[Path],
        line_filter: Mapping[Path, set[int] | None] | None = None,
        root: Path | None = None,
    ) -> AuditResult:
        """Audit test files and compute findings and Test Integrity Scores."""
        normalized_filter: dict[Path, set[int] | None] | None = (
            {key.resolve(): lines for key, lines in line_filter.items()}
            if line_filter is not None
            else None
        )
        rules = self.active_rules()

        files_scanned = 0
        test_keys: list[tuple[str, str]] = []
        all_findings: list[Finding] = []
        seen_paths: set[Path] = set()

        for path in paths:
            resolved = path.resolve()
            if resolved in seen_paths:
                continue
            seen_paths.add(resolved)

            if self.is_excluded(path, root=root):
                continue

            changed_lines: set[int] | None = None
            if normalized_filter is not None:
                if resolved not in normalized_filter:
                    continue
                changed_lines = normalized_filter[resolved]

            if not path.is_file():
                continue

            files_scanned += 1
            contexts = extract_test_contexts(path, self.config)
            if not contexts:
                continue

            inline_suppressions = parse_inline_suppressions(contexts[0].source_lines)

            for ctx in contexts:
                if not _overlaps_changed_lines(ctx, changed_lines):
                    continue

                test_keys.append((ctx.file_path, ctx.qualname))
                marker_suppressed = ctx.tautology_ignored_rules()
                def_line_suppressed = inline_suppressions.get(ctx.node.lineno, set())

                if "*" in marker_suppressed or "*" in def_line_suppressed:
                    continue

                for rule in rules:
                    for finding in rule.check(ctx):
                        finding_line_suppressed = inline_suppressions.get(finding.line, set())
                        if _is_suppressed(
                            finding.rule_id,
                            marker_suppressed,
                            def_line_suppressed,
                            finding_line_suppressed,
                        ):
                            continue
                        all_findings.append(finding)

        integrity_score, file_scores = calculate_scores(test_keys, all_findings)
        return AuditResult(
            files_scanned=files_scanned,
            tests_scanned=len(test_keys),
            findings=tuple(all_findings),
            integrity_score=integrity_score,
            file_scores=file_scores,
        )

    def should_fail(self, findings: Sequence[Finding]) -> bool:
        """Return True if any finding meets or exceeds `config.fail_on`."""
        if self.config.fail_on == "none":
            return False
        threshold = SEVERITY_RANK[self.config.fail_on]
        return any(SEVERITY_RANK[finding.severity] >= threshold for finding in findings)


__all__ = [
    "AuditResult",
    "TautologyEngine",
    "parse_inline_suppressions",
]
