"""Mocking and complexity AST audit rules: TAU004, TAU005, TAU006, and TAU008."""

from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from pytest_tautology.core.context import ParsedTestContext, PatchSite
from pytest_tautology.core.protocol import Finding, Severity

_MOCK_CONSTRUCTOR_NAMES: frozenset[str] = frozenset(
    {
        "Mock",
        "MagicMock",
        "AsyncMock",
        "NonCallableMock",
        "NonCallableMagicMock",
    }
)

_NON_SUT_PATCH_CALLS: frozenset[str] = frozenset(
    {
        "patch.dict",
        "mock.patch.dict",
        "unittest.mock.patch.dict",
        "mocker.patch.dict",
        "patch.multiple",
        "mock.patch.multiple",
        "unittest.mock.patch.multiple",
        "mocker.patch.multiple",
        "mocker.spy",
        "monkeypatch.setitem",
        "monkeypatch.delattr",
    }
)

_COMPREHENSION_NODES = (ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp)

_MAX_TEST_COMPLEXITY = 4

_MISSING = object()


@dataclass(slots=True)
class _ReturnValueBinding:
    """Captured mock return-value expression and its resolved variable snapshot."""

    expr: ast.expr
    resolved_expr: ast.expr | None


@dataclass(slots=True)
class _MockResultOrigin:
    """Origin metadata for a direct mock or patched-symbol invocation."""

    callable_label: str
    binding: _ReturnValueBinding


@dataclass(slots=True)
class _MockEchoState:
    """Mutable intra-function tracking state for TAU004."""

    mock_return_values: dict[str, _ReturnValueBinding] = field(default_factory=dict)
    patched_return_values: dict[str, _ReturnValueBinding] = field(default_factory=dict)
    bound_to_patch_target: dict[str, str] = field(default_factory=dict)
    mock_result_vars: dict[str, _MockResultOrigin] = field(default_factory=dict)
    var_values: dict[str, ast.expr] = field(default_factory=dict)


def _dotted_name(expr: ast.expr) -> str | None:
    """Extract a dotted attribute chain such as `unittest.mock.Mock`."""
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


def _get_kwarg(call: ast.Call, name: str) -> ast.expr | None:
    """Return the keyword argument expression matching `name`, or None."""
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def _is_mock_constructor_call(call: ast.Call, imports: Mapping[str, str]) -> bool:
    """Return True if `call` constructs a unittest.mock mock object."""
    dotted = _dotted_name(call.func)
    if dotted is None:
        return False
    resolved = _resolve_dotted_name(dotted, imports)
    leaf = resolved.rsplit(".", 1)[-1]
    return leaf in _MOCK_CONSTRUCTOR_NAMES


def _make_binding(expr: ast.expr, var_values: Mapping[str, ast.expr]) -> _ReturnValueBinding:
    """Capture a return-value expression along with any currently bound local value."""
    resolved = var_values.get(expr.id) if isinstance(expr, ast.Name) else None
    return _ReturnValueBinding(expr=expr, resolved_expr=resolved)


def _extract_replacement_expr(site: PatchSite) -> ast.expr | None:
    """Extract a replacement callable expression passed to patch/monkeypatch, if any."""
    if not isinstance(site.node, ast.Call):
        return None
    call = site.node
    if site.kind == "monkeypatch":
        value_kw = _get_kwarg(call, "value")
        if value_kw is not None:
            return value_kw
        if len(call.args) >= 3:
            return call.args[2]
        if (
            len(call.args) == 2
            and isinstance(call.args[0], ast.Constant)
            and isinstance(call.args[0].value, str)
        ):
            return call.args[1]
        return None

    new_kw = _get_kwarg(call, "new")
    if new_kw is not None:
        return new_kw
    dotted = _dotted_name(call.func) or ""
    if dotted.endswith("patch.object") and len(call.args) >= 3:
        return call.args[2]
    if dotted.endswith("patch") and len(call.args) >= 2:
        return call.args[1]
    return None


def _resolve_site_binding(site: PatchSite, state: _MockEchoState) -> _ReturnValueBinding | None:
    """Resolve the effective return-value binding configured by a `PatchSite`."""
    if site.return_value_node is not None:
        return _make_binding(site.return_value_node, state.var_values)

    replacement = _extract_replacement_expr(site)
    if replacement is not None:
        rep_dotted = _dotted_name(replacement)
        if rep_dotted is not None and rep_dotted in state.mock_return_values:
            return state.mock_return_values[rep_dotted]
    return None


def _activate_patch_site(
    site: PatchSite,
    state: _MockEchoState,
    *,
    track_restore: dict[str, object] | None = None,
    track_bound_restore: dict[str, str | None] | None = None,
) -> None:
    """Record a `PatchSite`'s mock bindings and return value in `state`."""
    binding = _resolve_site_binding(site, state)

    if site.bound_name is not None:
        if track_bound_restore is not None and site.bound_name not in track_bound_restore:
            track_bound_restore[site.bound_name] = state.bound_to_patch_target.get(site.bound_name)
        state.mock_result_vars.pop(site.bound_name, None)
        state.var_values.pop(site.bound_name, None)
        if site.target is not None:
            state.bound_to_patch_target[site.bound_name] = site.target
        else:
            state.bound_to_patch_target.pop(site.bound_name, None)
        if binding is not None:
            state.mock_return_values[site.bound_name] = binding
        else:
            state.mock_return_values.pop(site.bound_name, None)

    if site.target is not None:
        if track_restore is not None and site.target not in track_restore:
            track_restore[site.target] = state.patched_return_values.get(site.target, _MISSING)
        if binding is not None:
            state.patched_return_values[site.target] = binding
        else:
            state.patched_return_values.pop(site.target, None)


def _invalidate_name(name: str, state: _MockEchoState) -> None:
    """Clear all tracked mock/variable state for a rebound local name."""
    state.mock_return_values.pop(name, None)
    state.bound_to_patch_target.pop(name, None)
    state.mock_result_vars.pop(name, None)
    state.var_values.pop(name, None)


def _invalidate_target(target: ast.expr, state: _MockEchoState) -> None:
    """Invalidate all variable names assigned by an arbitrary assignment target."""
    for node in ast.walk(target):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            _invalidate_name(node.id, state)


def _match_mock_call(
    expr: ast.expr,
    state: _MockEchoState,
    imports: Mapping[str, str],
) -> _MockResultOrigin | None:
    """Return mock origin if `expr` is a direct call (or awaited call) to a configured mock."""
    call_expr = expr.value if isinstance(expr, ast.Await) else expr
    if not isinstance(call_expr, ast.Call):
        return None

    dotted = _dotted_name(call_expr.func)
    if dotted is None:
        return None

    if dotted in state.mock_return_values:
        return _MockResultOrigin(callable_label=dotted, binding=state.mock_return_values[dotted])

    resolved_call = _resolve_dotted_name(dotted, imports)
    for target, binding in state.patched_return_values.items():
        resolved_target = _resolve_dotted_name(target, imports)
        if (
            dotted == target
            or resolved_call in (target, resolved_target)
            or target.endswith(f".{resolved_call}")
            or resolved_target.endswith(f".{resolved_call}")
        ):
            return _MockResultOrigin(callable_label=dotted, binding=binding)

    return None


def _match_mock_result_expr(
    expr: ast.expr,
    state: _MockEchoState,
    imports: Mapping[str, str],
) -> _MockResultOrigin | None:
    """Return mock origin if `expr` is a direct mock call or holds a direct mock call result."""
    if isinstance(expr, ast.Name) and expr.id in state.mock_result_vars:
        return state.mock_result_vars[expr.id]
    return _match_mock_call(expr, state, imports)


def _expr_matches_binding(
    other: ast.expr,
    binding: _ReturnValueBinding,
    var_values: Mapping[str, ast.expr],
) -> bool:
    """Return True if `other` matches the mock's configured return-value expression."""
    rv_expr = binding.expr
    resolved_rv = binding.resolved_expr

    if isinstance(rv_expr, ast.Name):
        rv_still_valid = var_values.get(rv_expr.id) is resolved_rv
        if isinstance(other, ast.Name) and other.id == rv_expr.id:
            return rv_still_valid
        rv_dumps: set[str] = set()
        if rv_still_valid:
            rv_dumps.add(ast.dump(rv_expr))
        if resolved_rv is not None:
            rv_dumps.add(ast.dump(resolved_rv))
    else:
        rv_dumps = {ast.dump(rv_expr)}

    if not rv_dumps:
        return False

    other_dumps = {ast.dump(other)}
    if isinstance(other, ast.Name) and other.id in var_values:
        other_dumps.add(ast.dump(var_values[other.id]))

    return bool(rv_dumps & other_dumps)


def _find_mock_echo_in_expr(
    expr: ast.expr,
    state: _MockEchoState,
    imports: Mapping[str, str],
) -> tuple[str, ast.expr] | None:
    """Return `(callable_label, expected_expr)` if `expr` asserts a direct mock echo."""
    if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.And):
        for value in expr.values:
            hit = _find_mock_echo_in_expr(value, state, imports)
            if hit is not None:
                return hit
        return None

    if not isinstance(expr, ast.Compare):
        return None

    operands = [expr.left, *expr.comparators]
    for idx, op in enumerate(expr.ops):
        if not isinstance(op, (ast.Eq, ast.Is)):
            continue
        left = operands[idx]
        right = operands[idx + 1]

        left_origin = _match_mock_result_expr(left, state, imports)
        if left_origin is not None and _expr_matches_binding(
            right, left_origin.binding, state.var_values
        ):
            return (left_origin.callable_label, right)

        right_origin = _match_mock_result_expr(right, state, imports)
        if right_origin is not None and _expr_matches_binding(
            left, right_origin.binding, state.var_values
        ):
            return (right_origin.callable_label, left)

    return None


def _handle_named_assignment(
    target_name: str,
    value: ast.expr,
    state: _MockEchoState,
    imports: Mapping[str, str],
    body_patches_by_id: Mapping[int, PatchSite],
) -> None:
    """Update `state` for `target_name = value`."""
    if isinstance(value, ast.Call):
        site = body_patches_by_id.get(id(value))
        if site is not None:
            _activate_patch_site(site, state)
            return
        if _is_mock_constructor_call(value, imports):
            _invalidate_name(target_name, state)
            rv_expr = _get_kwarg(value, "return_value")
            if rv_expr is not None:
                state.mock_return_values[target_name] = _make_binding(rv_expr, state.var_values)
            return

    if isinstance(value, ast.Name) and value.id in state.mock_return_values:
        _invalidate_name(target_name, state)
        state.mock_return_values[target_name] = state.mock_return_values[value.id]
        if value.id in state.bound_to_patch_target:
            state.bound_to_patch_target[target_name] = state.bound_to_patch_target[value.id]
        return

    origin = _match_mock_result_expr(value, state, imports)
    if origin is not None:
        _invalidate_name(target_name, state)
        state.mock_result_vars[target_name] = origin
        return

    _invalidate_name(target_name, state)
    state.var_values[target_name] = value


def _handle_return_value_attr_assignment(
    target: ast.Attribute,
    value: ast.expr,
    state: _MockEchoState,
) -> bool:
    """Handle `<mock>.return_value = value`, returning True if matched."""
    if target.attr != "return_value":
        return False
    base_dotted = _dotted_name(target.value)
    if base_dotted is None:
        return False
    binding = _make_binding(value, state.var_values)
    state.mock_return_values[base_dotted] = binding
    patch_target = state.bound_to_patch_target.get(base_dotted)
    if patch_target is not None:
        state.patched_return_values[patch_target] = binding
    return True


def _activate_expr_patches(
    expr: ast.expr,
    state: _MockEchoState,
    body_patches_by_id: Mapping[int, PatchSite],
    imports: Mapping[str, str],
) -> None:
    """Activate any inline patch/monkeypatch calls or walrus bindings inside an expression."""
    for node in ast.walk(expr):
        if isinstance(node, ast.NamedExpr):
            _handle_named_assignment(node.target.id, node.value, state, imports, body_patches_by_id)
        elif isinstance(node, ast.Call):
            site = body_patches_by_id.get(id(node))
            if site is not None and site.kind in ("mocker", "monkeypatch"):
                _activate_patch_site(site, state)


def _is_non_sut_patch(site: PatchSite, imports: Mapping[str, str]) -> bool:
    """Return True if a patch site is a spy or dict/delete helper rather than SUT replacement."""
    if not isinstance(site.node, ast.Call):
        return False
    dotted = _dotted_name(site.node.func)
    if dotted is None:
        return False
    resolved = _resolve_dotted_name(dotted, imports)
    return dotted in _NON_SUT_PATCH_CALLS or resolved in _NON_SUT_PATCH_CALLS


def _count_condition_boolops(expr: ast.expr) -> int:
    """Count extra `BoolOp` operands inside a control-flow condition expression."""
    extra = 0

    def _walk(node: ast.AST) -> None:
        nonlocal extra
        if isinstance(node, (ast.IfExp, ast.Lambda, *_COMPREHENSION_NODES)):
            return
        if isinstance(node, ast.BoolOp):
            extra += max(0, len(node.values) - 1)
        for child in ast.iter_child_nodes(node):
            _walk(child)

    _walk(expr)
    return extra


_LEAF_AST_NODES = (
    ast.Name,
    ast.Constant,
    ast.expr_context,
    ast.operator,
    ast.unaryop,
    ast.cmpop,
    ast.boolop,
)

_SKIP_COMPLEXITY_NODES = _LEAF_AST_NODES + _COMPREHENSION_NODES


def _compute_cyclomatic_complexity(body: Sequence[ast.stmt]) -> int:
    """Compute test-body McCabe cyclomatic complexity per TAU008 specification."""
    complexity = 1
    stack: list[ast.AST] = list(body)

    while stack:
        node = stack.pop()
        if isinstance(node, _SKIP_COMPLEXITY_NODES):
            continue

        if isinstance(node, ast.If):
            complexity += 1 + _count_condition_boolops(node.test)
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            complexity += 1
        elif isinstance(node, ast.While):
            complexity += 1 + _count_condition_boolops(node.test)
        elif isinstance(node, ast.ExceptHandler):
            complexity += 1
        elif isinstance(node, ast.IfExp):
            complexity += 1 + _count_condition_boolops(node.test)
        elif isinstance(node, ast.match_case):
            is_irrefutable_wildcard = (
                isinstance(node.pattern, ast.MatchAs)
                and node.pattern.pattern is None
                and node.guard is None
            )
            if not is_irrefutable_wildcard:
                complexity += 1
            if node.guard is not None:
                complexity += _count_condition_boolops(node.guard)

        for field_name in node._fields:
            value = getattr(node, field_name, None)
            if isinstance(value, ast.AST):
                if not isinstance(value, _SKIP_COMPLEXITY_NODES):
                    stack.append(value)
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, ast.AST) and not isinstance(item, _SKIP_COMPLEXITY_NODES):
                        stack.append(item)

    return complexity


class MockEchoRule:
    """TAU004: Detect assertions that merely echo a mock's configured `return_value`."""

    rule_id: str = "TAU004"
    default_severity: Severity = "error"

    def check(self, ctx: ParsedTestContext) -> list[Finding]:
        """Track mock/patch return values in execution order and flag direct echo assertions."""
        if not ctx.assertions:
            return []
        if not ctx.patch_calls and ctx.end_line <= len(ctx.source_lines):
            body_lines = ctx.source_lines[ctx.node.lineno - 1 : ctx.end_line]
            if not any("return_value" in line for line in body_lines):
                return []

        state = _MockEchoState()
        body_patches_by_id: dict[int, PatchSite] = {}

        for site in ctx.patch_calls:
            if site.kind == "decorator":
                _activate_patch_site(site, state)
            else:
                body_patches_by_id[id(site.node)] = site

        findings: list[Finding] = []

        def _walk_statements(stmts: Sequence[ast.stmt]) -> None:
            for stmt in stmts:
                if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    continue

                if isinstance(stmt, ast.Assert):
                    hit = _find_mock_echo_in_expr(stmt.test, state, ctx.imports)
                    if hit is not None:
                        callable_label, expected_expr = hit
                        expected_src = ast.unparse(expected_expr)
                        findings.append(
                            Finding(
                                rule_id=self.rule_id,
                                severity=self.default_severity,
                                file_path=ctx.file_path,
                                line=stmt.lineno,
                                test_name=ctx.qualname,
                                message=(
                                    f"Mock echo assertion compares direct call to "
                                    f"`{callable_label}()` against its own configured "
                                    f"return value `{expected_src}`."
                                ),
                                remediation_hint=(
                                    "Invoke the real unit under test that consumes this mock and "
                                    "assert on the transformed output or state changes."
                                ),
                            )
                        )
                    continue

                if isinstance(stmt, ast.Assign):
                    if len(stmt.targets) == 1:
                        target = stmt.targets[0]
                        if isinstance(target, ast.Name):
                            _handle_named_assignment(
                                target.id, stmt.value, state, ctx.imports, body_patches_by_id
                            )
                            continue
                        if isinstance(
                            target, ast.Attribute
                        ) and _handle_return_value_attr_assignment(target, stmt.value, state):
                            continue
                    for target in stmt.targets:
                        _invalidate_target(target, state)
                    _activate_expr_patches(stmt.value, state, body_patches_by_id, ctx.imports)
                    continue

                if isinstance(stmt, ast.AnnAssign):
                    if isinstance(stmt.target, ast.Name) and stmt.value is not None:
                        _handle_named_assignment(
                            stmt.target.id, stmt.value, state, ctx.imports, body_patches_by_id
                        )
                    else:
                        _invalidate_target(stmt.target, state)
                        if stmt.value is not None:
                            _activate_expr_patches(
                                stmt.value, state, body_patches_by_id, ctx.imports
                            )
                    continue

                if isinstance(stmt, ast.AugAssign):
                    _invalidate_target(stmt.target, state)
                    _activate_expr_patches(stmt.value, state, body_patches_by_id, ctx.imports)
                    continue

                if isinstance(stmt, ast.Expr):
                    _activate_expr_patches(stmt.value, state, body_patches_by_id, ctx.imports)
                    continue

                if isinstance(stmt, (ast.With, ast.AsyncWith)):
                    restore_patched: dict[str, object] = {}
                    restore_bound: dict[str, str | None] = {}
                    for item in stmt.items:
                        if isinstance(item.context_expr, ast.Call):
                            site = body_patches_by_id.get(id(item.context_expr))
                            if site is not None:
                                _activate_patch_site(
                                    site,
                                    state,
                                    track_restore=restore_patched,
                                    track_bound_restore=restore_bound,
                                )
                                continue
                        _activate_expr_patches(
                            item.context_expr, state, body_patches_by_id, ctx.imports
                        )
                        if item.optional_vars is not None:
                            _invalidate_target(item.optional_vars, state)
                    _walk_statements(stmt.body)
                    for target_key, previous in restore_patched.items():
                        if previous is _MISSING:
                            state.patched_return_values.pop(target_key, None)
                        elif isinstance(previous, _ReturnValueBinding):
                            state.patched_return_values[target_key] = previous
                    for bound_name, prev_target in restore_bound.items():
                        if prev_target is None:
                            state.bound_to_patch_target.pop(bound_name, None)
                        else:
                            state.bound_to_patch_target[bound_name] = prev_target
                    continue

                if isinstance(stmt, (ast.If, ast.For, ast.AsyncFor, ast.While)):
                    if isinstance(stmt, (ast.If, ast.While)):
                        _activate_expr_patches(stmt.test, state, body_patches_by_id, ctx.imports)
                    else:
                        _invalidate_target(stmt.target, state)
                    _walk_statements(stmt.body)
                    _walk_statements(stmt.orelse)
                elif isinstance(stmt, ast.Try):
                    _walk_statements(stmt.body)
                    for handler in stmt.handlers:
                        _walk_statements(handler.body)
                    _walk_statements(stmt.orelse)
                    _walk_statements(stmt.finalbody)
                elif isinstance(stmt, ast.Match):
                    for case in stmt.cases:
                        _walk_statements(case.body)

        _walk_statements(ctx.node.body)
        return findings


class PatchExplosionRule:
    """TAU005: Detect tests with an excessive number of patches or monkeypatches."""

    rule_id: str = "TAU005"
    default_severity: Severity = "warning"

    def check(self, ctx: ParsedTestContext) -> list[Finding]:
        """Flag tests whose patch/monkeypatch count strictly exceeds `config.max_mocks`."""
        patch_count = len(ctx.patch_calls)
        limit = ctx.config.max_mocks
        if patch_count <= limit:
            return []

        return [
            Finding(
                rule_id=self.rule_id,
                severity=self.default_severity,
                file_path=ctx.file_path,
                line=ctx.node.lineno,
                test_name=ctx.qualname,
                message=(
                    f"Test '{ctx.qualname}' uses {patch_count} patches/monkeypatches, "
                    f"exceeding the maximum of {limit}."
                ),
                remediation_hint=(
                    "Reduce mocking by injecting dependencies explicitly or using lightweight "
                    "fakes instead of patching many collaborators."
                ),
            )
        ]


class SutSelfMockingRule:
    """TAU006: Detect tests that mock or patch the exact function/method under test."""

    rule_id: str = "TAU006"
    default_severity: Severity = "error"

    def check(self, ctx: ParsedTestContext) -> list[Finding]:
        """Flag any patch targeting the exact symbol name derived from `test_<subject>`."""
        subject = ctx.test_name.removeprefix("test_")
        if not subject:
            return []

        findings: list[Finding] = []
        for site in ctx.patch_calls:
            if _is_non_sut_patch(site, ctx.imports):
                continue
            if site.symbol_name != subject:
                continue
            target_label = site.target or site.symbol_name
            findings.append(
                Finding(
                    rule_id=self.rule_id,
                    severity=self.default_severity,
                    file_path=ctx.file_path,
                    line=site.line,
                    test_name=ctx.qualname,
                    message=(
                        f"Test '{ctx.qualname}' patches its own subject `{target_label}` "
                        f"(exact match on `{subject}`)."
                    ),
                    remediation_hint=(
                        "Patch only external dependencies/collaborators and invoke the real "
                        f"`{subject}` implementation under test."
                    ),
                )
            )
        return findings


class MirroredLogicRule:
    """TAU008: Detect test bodies with high cyclomatic complexity suggesting mirrored logic."""

    rule_id: str = "TAU008"
    default_severity: Severity = "info"

    def check(self, ctx: ParsedTestContext) -> list[Finding]:
        """Flag tests whose body McCabe cyclomatic complexity exceeds 4."""
        if ctx.node.body and ctx.end_line <= len(ctx.source_lines):
            first_stmt = ctx.node.body[0]
            first_body_line = min(
                (first_stmt.lineno, *(d.lineno for d in getattr(first_stmt, "decorator_list", ())))
            )
            body_lines = ctx.source_lines[first_body_line - 1 : ctx.end_line]
            if not any(
                "if" in line
                or "for" in line
                or "while" in line
                or "except" in line
                or "case" in line
                for line in body_lines
            ):
                return []

        complexity = _compute_cyclomatic_complexity(ctx.node.body)
        if complexity <= _MAX_TEST_COMPLEXITY:
            return []

        return [
            Finding(
                rule_id=self.rule_id,
                severity=self.default_severity,
                file_path=ctx.file_path,
                line=ctx.node.lineno,
                test_name=ctx.qualname,
                message=(
                    f"Test '{ctx.qualname}' has cyclomatic complexity {complexity} "
                    f"(limit: {_MAX_TEST_COMPLEXITY}), suggesting mirrored production logic."
                ),
                remediation_hint=(
                    "Replace branching or looping test oracle logic with explicit input/expected "
                    "cases (for example, using `@pytest.mark.parametrize`)."
                ),
            )
        ]


__all__ = [
    "MirroredLogicRule",
    "MockEchoRule",
    "PatchExplosionRule",
    "SutSelfMockingRule",
]
