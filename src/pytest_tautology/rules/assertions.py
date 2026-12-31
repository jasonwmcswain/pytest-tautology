"""Assertion-focused AST audit rules: TAU001, TAU002, TAU003, and TAU007."""

from __future__ import annotations

import ast
from collections.abc import Iterator, Mapping, Sequence
from typing import TypeVar

from pytest_tautology.core.context import ParsedTestContext
from pytest_tautology.core.protocol import Finding, Severity

_ComparableT = TypeVar("_ComparableT", float, str, bytes)

_PYTEST_VERIFICATION_CALLS: frozenset[str] = frozenset(
    {
        "pytest.raises",
        "pytest.warns",
        "pytest.fail",
        "pytest.deprecated_call",
    }
)

_PYTEST_FLOW_CONTROL_CALLS: frozenset[str] = frozenset(
    {
        "pytest.skip",
        "pytest.xfail",
    }
)

_VACUOUS_CALL_NAMES: frozenset[str] = frozenset(
    {
        "isinstance",
        "hasattr",
        "callable",
    }
)

_BROAD_EXCEPTION_NAMES: frozenset[str] = frozenset(
    {
        "Exception",
        "BaseException",
        "builtins.Exception",
        "builtins.BaseException",
    }
)


def _dotted_name(expr: ast.expr) -> str | None:
    """Extract a dotted attribute chain such as `pytest.raises` or `builtins.Exception`."""
    parts: list[str] = []
    current: ast.expr = expr
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        parts.append(current.id)
        parts.reverse()
        return ".".join(parts)
    return None


def _resolve_dotted_name(dotted: str, imports: Mapping[str, str]) -> str:
    """Expand the leading identifier of a dotted name using read-only module imports."""
    head, sep, tail = dotted.partition(".")
    resolved = imports.get(head)
    if resolved is None:
        return dotted
    return f"{resolved}.{tail}" if sep else resolved


def _iter_body_nodes(body: Sequence[ast.stmt]) -> Iterator[ast.AST]:
    """Yield AST nodes in execution-aware DFS order without descending into nested defs/classes."""

    def _walk(node: ast.AST) -> Iterator[ast.AST]:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        yield node

        if isinstance(node, ast.Assign):
            yield from _walk(node.value)
            for target in node.targets:
                yield from _walk(target)
            return

        if isinstance(node, ast.AnnAssign):
            yield from _walk(node.annotation)
            if node.value is not None:
                yield from _walk(node.value)
            yield from _walk(node.target)
            return

        if isinstance(node, ast.AugAssign):
            yield from _walk(node.value)
            yield from _walk(node.target)
            return

        if isinstance(node, ast.NamedExpr):
            yield from _walk(node.value)
            yield from _walk(node.target)
            return

        if isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                yield from _walk(item.context_expr)
                if item.optional_vars is not None:
                    yield from _walk(item.optional_vars)
            for stmt in node.body:
                yield from _walk(stmt)
            return

        for child in ast.iter_child_nodes(node):
            yield from _walk(child)

    for stmt in body:
        yield from _walk(stmt)


def _get_kwarg(call: ast.Call, name: str) -> ast.expr | None:
    """Return the keyword argument expression matching `name`, or None."""
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def _is_none_constant(expr: ast.expr) -> bool:
    """Return True if `expr` is the literal `None`."""
    return isinstance(expr, ast.Constant) and expr.value is None


def _is_pytest_call(call: ast.Call, imports: Mapping[str, str], names: frozenset[str]) -> bool:
    """Return True if `call` invokes one of the qualified pytest callables in `names`."""
    dotted = _dotted_name(call.func)
    if dotted is None:
        return False
    resolved = _resolve_dotted_name(dotted, imports)
    return dotted in names or resolved in names


def _is_assertion_call(
    call: ast.Call,
    imports: Mapping[str, str],
    helper_prefixes: tuple[str, ...],
    *,
    include_flow_control: bool = False,
) -> bool:
    """Return True if `call` represents a pytest, unittest, mock, or custom assertion call."""
    if _is_pytest_call(call, imports, _PYTEST_VERIFICATION_CALLS):
        return True
    if include_flow_control and _is_pytest_call(call, imports, _PYTEST_FLOW_CONTROL_CALLS):
        return True

    prefixes = tuple(prefix for prefix in helper_prefixes if prefix)

    if isinstance(call.func, ast.Attribute):
        attr = call.func.attr
        if (
            isinstance(call.func.value, ast.Name)
            and call.func.value.id == "self"
            and (attr.startswith("assert") or attr == "fail")
        ):
            return True
        if attr.startswith("assert_"):
            return True
        return bool(prefixes and attr.startswith(prefixes))

    if isinstance(call.func, ast.Name):
        return bool(prefixes and call.func.id.startswith(prefixes))

    return False


def _has_non_assert_verification(
    ctx: ParsedTestContext,
    *,
    include_flow_control: bool = False,
) -> bool:
    """Return True if the test body contains any non-`assert` verification call."""
    prefixes = ctx.config.assertion_helper_prefixes
    return any(
        isinstance(node, ast.Call)
        and _is_assertion_call(
            node,
            ctx.imports,
            prefixes,
            include_flow_control=include_flow_control,
        )
        for node in _iter_body_nodes(ctx.node.body)
    )


def _extract_numeric_constant(expr: ast.expr) -> int | float | None:
    """Extract a numeric literal (supporting unary `+`/`-`), excluding booleans."""
    if (
        isinstance(expr, ast.Constant)
        and isinstance(expr.value, (int, float))
        and not isinstance(expr.value, bool)
    ):
        return expr.value
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, (ast.UAdd, ast.USub)):
        inner = _extract_numeric_constant(expr.operand)
        if inner is not None:
            return inner if isinstance(expr.op, ast.UAdd) else -inner
    return None


def _extract_scalar_constant(expr: ast.expr) -> tuple[bool, object]:
    """Extract a scalar literal value (including unary `+`/`-` numbers)."""
    if isinstance(expr, ast.Constant) and isinstance(
        expr.value, (int, float, str, bytes, bool, type(None))
    ):
        return True, expr.value
    num = _extract_numeric_constant(expr)
    if num is not None:
        return True, num
    return False, None


def _is_len_call(expr: ast.expr) -> bool:
    """Return True if `expr` is a direct `len(x)` call."""
    return (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Name)
        and expr.func.id == "len"
        and len(expr.args) == 1
        and not expr.keywords
    )


def _eval_ordered(left: _ComparableT, op: ast.cmpop, right: _ComparableT) -> bool:
    """Evaluate an ordering operator on two values of a compatible ordered type."""
    if isinstance(op, ast.Lt):
        return left < right
    if isinstance(op, ast.LtE):
        return left <= right
    if isinstance(op, ast.Gt):
        return left > right
    if isinstance(op, ast.GtE):
        return left >= right
    return False


def _eval_constant_compare(left_val: object, op: ast.cmpop, right_val: object) -> bool:
    """Evaluate a scalar constant comparison safely, returning True only if unconditionally true."""
    if isinstance(op, ast.Eq):
        return bool(left_val == right_val)
    if isinstance(op, ast.NotEq):
        return bool(left_val != right_val)

    if isinstance(left_val, (int, float)) and isinstance(right_val, (int, float)):
        return _eval_ordered(left_val, op, right_val)
    if isinstance(left_val, str) and isinstance(right_val, str):
        return _eval_ordered(left_val, op, right_val)
    if isinstance(left_val, bytes) and isinstance(right_val, bytes):
        return _eval_ordered(left_val, op, right_val)
    return False


def _contains_call_or_effect(expr: ast.expr) -> bool:
    """Return True if `expr` contains a call or effectful node that may vary per evaluation."""
    return any(
        isinstance(node, (ast.Call, ast.Await, ast.Yield, ast.YieldFrom, ast.NamedExpr))
        for node in ast.walk(expr)
    )


_LEN_NON_NEGATIVE_REASON = "checks that len(...) is non-negative, which is always True"


def _compare_pair_tautology_reason(
    left: ast.expr,
    op: ast.cmpop,
    right: ast.expr,
) -> str | None:
    """Return an explanation if a single `(left, op, right)` comparison is tautological."""
    if (
        isinstance(op, (ast.Eq, ast.Is, ast.LtE, ast.GtE))
        and type(left) is type(right)
        and not _contains_call_or_effect(left)
        and ast.dump(left) == ast.dump(right)
    ):
        return "compares an expression to itself"

    left_is_const, left_val = _extract_scalar_constant(left)
    right_is_const, right_val = _extract_scalar_constant(right)
    if left_is_const and right_is_const and _eval_constant_compare(left_val, op, right_val):
        return "compares constant literals that always evaluate to True"

    if _is_len_call(left):
        bound = _extract_numeric_constant(right)
        if bound is not None and (
            (isinstance(op, ast.GtE) and bound <= 0) or (isinstance(op, ast.Gt) and bound < 0)
        ):
            return _LEN_NON_NEGATIVE_REASON

    if _is_len_call(right):
        bound = _extract_numeric_constant(left)
        if bound is not None and (
            (isinstance(op, ast.LtE) and bound <= 0) or (isinstance(op, ast.Lt) and bound < 0)
        ):
            return _LEN_NON_NEGATIVE_REASON

    return None


def _is_always_falsy(expr: ast.expr) -> bool:
    """Return True if `expr` is a literal or negated tautology that always evaluates to False."""
    if isinstance(expr, ast.Constant):
        return not bool(expr.value)
    if isinstance(expr, (ast.List, ast.Tuple, ast.Set)):
        return len(expr.elts) == 0
    if isinstance(expr, ast.Dict):
        return len(expr.keys) == 0
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
        return _always_true_reason(expr.operand) is not None
    return False


def _always_true_reason(expr: ast.expr) -> str | None:
    """Return an explanation if `expr` unconditionally evaluates to a truthy value."""
    if isinstance(expr, ast.Constant):
        if bool(expr.value):
            return "asserts a truthy constant literal"
        return None

    if isinstance(expr, ast.UnaryOp):
        if isinstance(expr.op, ast.Not) and _is_always_falsy(expr.operand):
            return "negates a falsy constant expression"
        num = _extract_numeric_constant(expr)
        if num is not None and bool(num):
            return "asserts a non-zero numeric literal"
        return None

    if isinstance(expr, (ast.List, ast.Tuple, ast.Set)):
        if expr.elts and not any(isinstance(elt, ast.Starred) for elt in expr.elts):
            return "asserts a non-empty literal container, which is always truthy"
        return None

    if isinstance(expr, ast.Dict):
        if any(key is not None for key in expr.keys):
            return "asserts a non-empty literal dictionary, which is always truthy"
        return None

    if isinstance(expr, ast.BoolOp):
        if isinstance(expr.op, ast.Or):
            for value in expr.values:
                if _always_true_reason(value) is not None:
                    return "contains an `or` branch that is always truthy"
            return None
        if isinstance(expr.op, ast.And):
            if all(_always_true_reason(value) is not None for value in expr.values):
                return "combines only always-truthy expressions"
            return None

    if isinstance(expr, ast.Compare):
        operands = [expr.left, *expr.comparators]
        pair_reasons = [
            _compare_pair_tautology_reason(operands[idx], op, operands[idx + 1])
            for idx, op in enumerate(expr.ops)
        ]
        if pair_reasons and all(reason is not None for reason in pair_reasons):
            return pair_reasons[0]

    return None


def _assertion_tautology_reason(expr: ast.expr) -> str | None:
    """Return a tautology explanation for an `assert` expression, including chained compares."""
    if isinstance(expr, ast.Compare):
        operands = [expr.left, *expr.comparators]
        pair_reasons = [
            _compare_pair_tautology_reason(operands[idx], op, operands[idx + 1])
            for idx, op in enumerate(expr.ops)
        ]
        exempt_len_bound = len(expr.ops) > 1 and any(reason is None for reason in pair_reasons)
        for reason in pair_reasons:
            if reason is None:
                continue
            if exempt_len_bound and reason == _LEN_NON_NEGATIVE_REASON:
                continue
            return reason
        return None
    return _always_true_reason(expr)


def _is_vacuous_assert_expr(expr: ast.expr) -> bool:
    """Return True if an `assert` test only checks existence, type, or bare truthiness."""
    if isinstance(expr, (ast.Name, ast.Attribute, ast.Subscript)):
        return True

    if (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Name)
        and expr.func.id in _VACUOUS_CALL_NAMES
    ):
        return True

    if (
        isinstance(expr, ast.Compare)
        and len(expr.ops) == 1
        and isinstance(expr.ops[0], ast.IsNot)
        and (_is_none_constant(expr.left) or _is_none_constant(expr.comparators[0]))
    ):
        return True

    if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.And):
        return bool(expr.values) and all(_is_vacuous_assert_expr(val) for val in expr.values)

    return False


def _is_broad_exception_expr(expr: ast.expr, imports: Mapping[str, str]) -> bool:
    """Return True if `expr` represents `Exception`, `BaseException`, or a tuple containing one."""
    if isinstance(expr, ast.Tuple):
        return any(_is_broad_exception_expr(elt, imports) for elt in expr.elts)

    dotted = _dotted_name(expr)
    if dotted is None:
        return False
    resolved = _resolve_dotted_name(dotted, imports)
    return dotted in _BROAD_EXCEPTION_NAMES or resolved in _BROAD_EXCEPTION_NAMES


def _handler_has_verification(
    body: Sequence[ast.stmt],
    imports: Mapping[str, str],
    helper_prefixes: tuple[str, ...],
) -> bool:
    """Return True if an `except` handler body verifies or re-raises the caught exception."""
    for node in _iter_body_nodes(body):
        if isinstance(node, (ast.Assert, ast.Raise)):
            return True
        if isinstance(node, ast.Call) and _is_assertion_call(node, imports, helper_prefixes):
            return True
    return False


def _is_pytest_raises_call(call: ast.Call, imports: Mapping[str, str]) -> bool:
    """Return True if `call` invokes `pytest.raises` (directly or via import alias)."""
    return _is_pytest_call(call, imports, frozenset({"pytest.raises"}))


def _is_binding_read_before_rebind(
    binding_node: ast.Name,
    name_events: Sequence[ast.Name],
    event_index_by_id: Mapping[int, int],
) -> bool:
    """Return True if `binding_node.id` is loaded later before being stored again."""
    start_idx = event_index_by_id.get(id(binding_node))
    if start_idx is None:
        return False

    target_name = binding_node.id
    for event in name_events[start_idx + 1 :]:
        if event.id != target_name:
            continue
        if isinstance(event.ctx, ast.Load):
            return True
        if isinstance(event.ctx, ast.Store):
            return False
    return False


class AssertionFreeRule:
    """TAU001: Detect test functions that contain no assertions or verification calls."""

    rule_id: str = "TAU001"
    default_severity: Severity = "error"

    def check(self, ctx: ParsedTestContext) -> list[Finding]:
        """Flag tests lacking assertions, pytest.raises/warns, or assertion helper calls."""
        if ctx.has_marker("skip") or ctx.has_marker("xfail"):
            return []
        if ctx.assertions:
            return []
        if _has_non_assert_verification(ctx, include_flow_control=True):
            return []

        return [
            Finding(
                rule_id=self.rule_id,
                severity=self.default_severity,
                file_path=ctx.file_path,
                line=ctx.node.lineno,
                test_name=ctx.qualname,
                message=(
                    f"Test '{ctx.qualname}' contains no assertions, pytest.raises/warns checks, "
                    "or assertion helper calls."
                ),
                remediation_hint=(
                    "Add an explicit assertion verifying expected output or side effects "
                    "(e.g., `assert result == expected` or `with pytest.raises(SpecificError):`)."
                ),
            )
        ]


class TautologicalAssertionRule:
    """TAU002: Detect assertions that are unconditionally true."""

    rule_id: str = "TAU002"
    default_severity: Severity = "error"

    def check(self, ctx: ParsedTestContext) -> list[Finding]:
        """Inspect each direct `assert` in the test for tautological expressions."""
        findings: list[Finding] = []
        for assert_node in ctx.assertions:
            reason = _assertion_tautology_reason(assert_node.test)
            if reason is None:
                continue
            expr_src = ast.unparse(assert_node.test)
            findings.append(
                Finding(
                    rule_id=self.rule_id,
                    severity=self.default_severity,
                    file_path=ctx.file_path,
                    line=assert_node.lineno,
                    test_name=ctx.qualname,
                    message=f"Tautological assertion `assert {expr_src}` {reason}.",
                    remediation_hint=(
                        "Replace the always-true expression with a comparison against an "
                        "independently expected value or state."
                    ),
                )
            )
        return findings


class VacuousExistenceRule:
    """TAU003: Detect tests whose assertions only check existence, type, or bare truthiness."""

    rule_id: str = "TAU003"
    default_severity: Severity = "warning"

    def check(self, ctx: ParsedTestContext) -> list[Finding]:
        """Flag tests where every assertion is purely vacuous and no other checks exist."""
        if not ctx.assertions:
            return []
        if ctx.has_marker("smoke"):
            return []
        if not all(_is_vacuous_assert_expr(assert_node.test) for assert_node in ctx.assertions):
            return []
        if _has_non_assert_verification(ctx):
            return []

        return [
            Finding(
                rule_id=self.rule_id,
                severity=self.default_severity,
                file_path=ctx.file_path,
                line=ctx.assertions[0].lineno,
                test_name=ctx.qualname,
                message=(
                    f"Test '{ctx.qualname}' only performs vacuous existence, type, or "
                    "truthiness checks without verifying concrete values or behavior."
                ),
                remediation_hint=(
                    "Assert specific return values, attributes, or state transitions "
                    "(or decorate intentional smoke tests with `@pytest.mark.smoke`)."
                ),
            )
        ]


class BroadExceptionRule:
    """TAU007: Detect swallowed broad exceptions and unvalidated broad `pytest.raises` blocks."""

    rule_id: str = "TAU007"
    default_severity: Severity = "warning"

    def check(self, ctx: ParsedTestContext) -> list[Finding]:
        """Flag swallowed `except` blocks and uninspected `pytest.raises(Exception)` calls."""
        if "pytest.raises" not in ctx.imports.values() and ctx.end_line <= len(ctx.source_lines):
            body_lines = ctx.source_lines[ctx.node.lineno - 1 : ctx.end_line]
            if not any("except" in line or "raises" in line for line in body_lines):
                return []

        name_events: list[ast.Name] = []
        event_index_by_id: dict[int, int] = {}
        handlers: list[ast.ExceptHandler] = []
        raises_bindings: dict[int, tuple[ast.Call, ast.Name | None]] = {}

        for node in _iter_body_nodes(ctx.node.body):
            if isinstance(node, ast.Name):
                event_index_by_id[id(node)] = len(name_events)
                name_events.append(node)
            elif isinstance(node, ast.ExceptHandler):
                handlers.append(node)
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    if isinstance(item.context_expr, ast.Call) and _is_pytest_raises_call(
                        item.context_expr, ctx.imports
                    ):
                        bound = (
                            item.optional_vars if isinstance(item.optional_vars, ast.Name) else None
                        )
                        raises_bindings[id(item.context_expr)] = (item.context_expr, bound)
            elif isinstance(node, ast.Assign):
                if (
                    len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name)
                    and isinstance(node.value, ast.Call)
                    and _is_pytest_raises_call(node.value, ctx.imports)
                ):
                    raises_bindings[id(node.value)] = (node.value, node.targets[0])
            elif isinstance(node, ast.AnnAssign):
                if (
                    isinstance(node.target, ast.Name)
                    and isinstance(node.value, ast.Call)
                    and _is_pytest_raises_call(node.value, ctx.imports)
                ):
                    raises_bindings[id(node.value)] = (node.value, node.target)
            elif isinstance(node, ast.NamedExpr):
                if isinstance(node.value, ast.Call) and _is_pytest_raises_call(
                    node.value, ctx.imports
                ):
                    raises_bindings[id(node.value)] = (node.value, node.target)
            elif isinstance(node, ast.Call) and _is_pytest_raises_call(node, ctx.imports):
                raises_bindings.setdefault(id(node), (node, None))

        findings: list[Finding] = []
        prefixes = ctx.config.assertion_helper_prefixes

        for handler in handlers:
            is_broad = handler.type is None or _is_broad_exception_expr(handler.type, ctx.imports)
            if not is_broad:
                continue
            if _handler_has_verification(handler.body, ctx.imports, prefixes):
                continue

            exc_label = "bare `except:`" if handler.type is None else ast.unparse(handler.type)
            findings.append(
                Finding(
                    rule_id=self.rule_id,
                    severity=self.default_severity,
                    file_path=ctx.file_path,
                    line=handler.lineno,
                    test_name=ctx.qualname,
                    message=(
                        f"Broad exception handler ({exc_label}) swallows exceptions without "
                        "an assertion, re-raise, or failure call."
                    ),
                    remediation_hint=(
                        "Catch a specific exception type or assert on the caught exception "
                        "(or prefer `with pytest.raises(SpecificError):`)."
                    ),
                )
            )

        for call, bound_name in raises_bindings.values():
            exc_arg = call.args[0] if call.args else _get_kwarg(call, "expected_exception")
            if exc_arg is None or not _is_broad_exception_expr(exc_arg, ctx.imports):
                continue

            match_arg = _get_kwarg(call, "match")
            check_arg = _get_kwarg(call, "check")
            if (match_arg is not None and not _is_none_constant(match_arg)) or (
                check_arg is not None and not _is_none_constant(check_arg)
            ):
                continue

            if bound_name is not None and _is_binding_read_before_rebind(
                bound_name, name_events, event_index_by_id
            ):
                continue

            exc_src = ast.unparse(exc_arg)
            findings.append(
                Finding(
                    rule_id=self.rule_id,
                    severity=self.default_severity,
                    file_path=ctx.file_path,
                    line=call.lineno,
                    test_name=ctx.qualname,
                    message=(
                        f"`pytest.raises({exc_src})` catches an overly broad exception without "
                        "`match=` or inspecting the captured exception info."
                    ),
                    remediation_hint=(
                        "Assert on a more specific exception subclass, pass `match=...` to "
                        "`pytest.raises`, or inspect `exc_info.value` in an assertion."
                    ),
                )
            )

        findings.sort(key=lambda item: item.line)
        return findings


__all__ = [
    "AssertionFreeRule",
    "BroadExceptionRule",
    "TautologicalAssertionRule",
    "VacuousExistenceRule",
]
