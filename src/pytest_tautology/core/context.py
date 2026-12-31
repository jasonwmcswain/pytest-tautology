"""Single-pass AST context extraction for pytest-tautology."""

from __future__ import annotations

import ast
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pytest_tautology.config import TautologyConfig

PatchKind = Literal["decorator", "with", "mocker", "monkeypatch"]

_PATCH_TARGETS: dict[str, str] = {
    "patch": "patch",
    "mock.patch": "patch",
    "unittest.mock.patch": "patch",
    "patch.object": "patch.object",
    "mock.patch.object": "patch.object",
    "unittest.mock.patch.object": "patch.object",
    "patch.dict": "patch.dict",
    "mock.patch.dict": "patch.dict",
    "unittest.mock.patch.dict": "patch.dict",
    "patch.multiple": "patch.multiple",
    "mock.patch.multiple": "patch.multiple",
    "unittest.mock.patch.multiple": "patch.multiple",
}

_MOCKER_TARGETS: dict[str, str] = {
    "mocker.patch": "patch",
    "mocker.patch.object": "patch.object",
    "mocker.patch.dict": "patch.dict",
    "mocker.patch.multiple": "patch.multiple",
    "mocker.spy": "spy",
}

_MONKEYPATCH_TARGETS: dict[str, str] = {
    "monkeypatch.setattr": "setattr",
    "monkeypatch.setitem": "setitem",
    "monkeypatch.delattr": "delattr",
}

_MOCK_CONSTRUCTOR_NAMES: frozenset[str] = frozenset(
    {
        "Mock",
        "MagicMock",
        "AsyncMock",
        "NonCallableMock",
        "NonCallableMagicMock",
    }
)

_LEAF_AST_NODES = (
    ast.Name,
    ast.Constant,
    ast.expr_context,
    ast.operator,
    ast.unaryop,
    ast.cmpop,
    ast.boolop,
)


@dataclass(frozen=True, slots=True)
class PatchSite:
    """A single mock/patch/monkeypatch invocation associated with a test."""

    kind: PatchKind
    target: str | None
    symbol_name: str | None
    line: int
    node: ast.AST
    bound_name: str | None
    return_value_node: ast.expr | None


@dataclass(frozen=True, slots=True)
class ParsedTestContext:
    """Pre-parsed AST metadata for one test function or method."""

    file_path: str
    test_name: str
    qualname: str
    node: ast.FunctionDef | ast.AsyncFunctionDef
    source_lines: tuple[str, ...]
    decorators: tuple[ast.expr, ...]
    fixture_args: tuple[str, ...]
    imports: dict[str, str]
    assertions: tuple[ast.Assert, ...]
    patch_calls: tuple[PatchSite, ...]
    config: TautologyConfig
    start_line: int
    end_line: int

    def has_marker(self, name: str) -> bool:
        """Return True if the test (or its enclosing class) has `@pytest.mark.<name>`."""
        for decorator in self.decorators:
            marker = _extract_pytest_marker(decorator, self.imports)
            if marker is not None and marker[0] == name:
                return True
        return False

    def tautology_ignored_rules(self) -> set[str]:
        """Return rule IDs suppressed via `@pytest.mark.tautology_ignore(...)`."""
        ignored: set[str] = set()
        for decorator in self.decorators:
            marker = _extract_pytest_marker(decorator, self.imports)
            if marker is None or marker[0] != "tautology_ignore":
                continue

            call = marker[1]
            if call is None:
                return {"*"}

            explicit_rules = _extract_ignore_marker_rules(call)
            if not explicit_rules or "*" in explicit_rules:
                return {"*"}
            ignored.update(explicit_rules)
        return ignored


def _dotted_name(expr: ast.expr) -> str | None:
    """Extract a dotted attribute chain such as `unittest.mock.patch`."""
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


def _resolve_dotted_name(dotted: str, imports: dict[str, str]) -> str:
    """Expand the leading identifier of a dotted name via module-level imports."""
    head, sep, tail = dotted.partition(".")
    resolved = imports.get(head)
    if resolved is None:
        return dotted
    return f"{resolved}.{tail}" if sep else resolved


def _extract_pytest_marker(
    decorator: ast.expr,
    imports: dict[str, str],
) -> tuple[str, ast.Call | None] | None:
    """If decorator is `@pytest.mark.<name>` (or alias), return `(name, call_or_none)`."""
    if isinstance(decorator, ast.Call):
        target = decorator.func
        call: ast.Call | None = decorator
    else:
        target = decorator
        call = None

    if not isinstance(target, ast.Attribute):
        return None

    owner_dotted = _dotted_name(target.value)
    if owner_dotted is None:
        return None

    resolved_owner = _resolve_dotted_name(owner_dotted, imports)
    if owner_dotted == "pytest.mark" or resolved_owner == "pytest.mark":
        return (target.attr, call)
    return None


def _collect_rule_strings(expr: ast.expr, out: list[str]) -> None:
    """Collect normalized rule IDs from string literals or string sequences."""
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        for token in expr.value.split(","):
            cleaned = token.strip().upper()
            if cleaned:
                out.append(cleaned)
    elif isinstance(expr, (ast.List, ast.Tuple, ast.Set)):
        for elt in expr.elts:
            _collect_rule_strings(elt, out)


def _extract_ignore_marker_rules(call: ast.Call) -> list[str]:
    """Extract rule IDs passed to `@pytest.mark.tautology_ignore(...)`."""
    rules: list[str] = []
    for arg in call.args:
        _collect_rule_strings(arg, rules)
    for kw in call.keywords:
        if kw.arg == "rules":
            _collect_rule_strings(kw.value, rules)
    return rules


def _str_constant(expr: ast.expr | None) -> str | None:
    """Return string value if `expr` is a string literal `ast.Constant`."""
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return expr.value
    return None


def _get_kwarg(call: ast.Call, name: str) -> ast.expr | None:
    """Return the expression value for keyword argument `name`, if present."""
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def _expr_target_name(expr: ast.expr | None) -> str | None:
    """Convert an expression representing a patch target into a readable string."""
    if expr is None:
        return None
    literal = _str_constant(expr)
    if literal is not None:
        return literal
    return _dotted_name(expr)


def _join_target(obj_name: str | None, attr_name: str | None) -> str | None:
    """Combine an object name and attribute name into a qualified target string."""
    if obj_name and attr_name:
        return f"{obj_name}.{attr_name}"
    return attr_name or obj_name


def _extract_callable_return_value(
    expr: ast.expr | None,
    imports: dict[str, str],
) -> ast.expr | None:
    """Extract return value expression from a lambda body or `Mock(return_value=...)`."""
    if expr is None:
        return None
    if isinstance(expr, ast.Lambda):
        return expr.body
    if isinstance(expr, ast.Call):
        dotted = _dotted_name(expr.func)
        if dotted is not None:
            resolved = _resolve_dotted_name(dotted, imports)
            leaf = resolved.rsplit(".", 1)[-1]
            if leaf in _MOCK_CONSTRUCTOR_NAMES:
                return _get_kwarg(expr, "return_value")
    return None


def _classify_patch_call(call: ast.Call, imports: dict[str, str]) -> str | None:
    """Classify a `unittest.mock.patch*` call, or return None."""
    dotted = _dotted_name(call.func)
    if dotted is None:
        return None
    resolved = _resolve_dotted_name(dotted, imports)
    return _PATCH_TARGETS.get(resolved) or _PATCH_TARGETS.get(dotted)


def _classify_mocker_call(call: ast.Call) -> str | None:
    """Classify a `mocker.patch*` or `mocker.spy` call, or return None."""
    dotted = _dotted_name(call.func)
    if dotted is None:
        return None
    return _MOCKER_TARGETS.get(dotted)


def _classify_monkeypatch_call(call: ast.Call) -> str | None:
    """Classify a `monkeypatch.setattr`/`setitem`/`delattr` call, or return None."""
    dotted = _dotted_name(call.func)
    if dotted is None:
        return None
    return _MONKEYPATCH_TARGETS.get(dotted)


def _patch_decorator_injects_arg(call: ast.Call, variant: str) -> bool:
    """Return True if a `@patch*` decorator injects a positional mock parameter."""
    if variant in ("patch.dict", "patch.multiple"):
        return False
    if _get_kwarg(call, "new") is not None:
        return False
    if variant == "patch" and len(call.args) >= 2:
        return False
    return not (variant == "patch.object" and len(call.args) >= 3)


def _build_patch_site(
    call: ast.Call,
    kind: PatchKind,
    variant: str,
    bound_name: str | None,
    imports: dict[str, str],
) -> PatchSite:
    """Build a `PatchSite` from a classified patch/mocker/monkeypatch call."""
    target: str | None = None
    symbol_name: str | None = None
    return_value_node: ast.expr | None = None

    if variant == "patch":
        target_expr = call.args[0] if call.args else _get_kwarg(call, "target")
        target = _expr_target_name(target_expr)
        if target:
            symbol_name = target.rsplit(".", 1)[-1]
        return_value_node = _get_kwarg(call, "return_value")
        if return_value_node is None:
            new_expr = call.args[1] if len(call.args) >= 2 else _get_kwarg(call, "new")
            return_value_node = _extract_callable_return_value(new_expr, imports)

    elif variant == "patch.object":
        obj_expr = call.args[0] if call.args else _get_kwarg(call, "target")
        attr_expr = call.args[1] if len(call.args) >= 2 else _get_kwarg(call, "attribute")
        obj_name = _expr_target_name(obj_expr)
        attr_name = _str_constant(attr_expr)
        symbol_name = attr_name
        target = _join_target(obj_name, attr_name)
        return_value_node = _get_kwarg(call, "return_value")
        if return_value_node is None:
            new_expr = call.args[2] if len(call.args) >= 3 else _get_kwarg(call, "new")
            return_value_node = _extract_callable_return_value(new_expr, imports)

    elif variant in ("patch.dict", "patch.multiple"):
        first_kw = "in_dict" if variant == "patch.dict" else "target"
        target_expr = call.args[0] if call.args else _get_kwarg(call, first_kw)
        target = _expr_target_name(target_expr)
        if target:
            symbol_name = target.rsplit(".", 1)[-1]

    elif variant == "spy":
        obj_expr = call.args[0] if call.args else _get_kwarg(call, "obj")
        name_expr = call.args[1] if len(call.args) >= 2 else _get_kwarg(call, "name")
        obj_name = _expr_target_name(obj_expr)
        attr_name = _str_constant(name_expr)
        symbol_name = attr_name
        target = _join_target(obj_name, attr_name)

    elif variant == "setattr":
        value_kw = _get_kwarg(call, "value")
        target_expr = call.args[0] if call.args else _get_kwarg(call, "target")
        name_expr = call.args[1] if len(call.args) >= 2 else _get_kwarg(call, "name")
        value_expr = call.args[2] if len(call.args) >= 3 else value_kw

        is_two_arg_string = (
            value_expr is None
            and target_expr is not None
            and _str_constant(target_expr) is not None
            and name_expr is not None
        )
        if is_two_arg_string:
            target = _str_constant(target_expr)
            if target:
                symbol_name = target.rsplit(".", 1)[-1]
            return_value_node = _extract_callable_return_value(name_expr, imports)
        else:
            obj_name = _expr_target_name(target_expr)
            attr_name = _str_constant(name_expr)
            symbol_name = attr_name
            target = _join_target(obj_name, attr_name)
            return_value_node = _extract_callable_return_value(value_expr, imports)

    elif variant == "setitem":
        mapping_expr = call.args[0] if call.args else _get_kwarg(call, "dic")
        key_expr = call.args[1] if len(call.args) >= 2 else _get_kwarg(call, "name")
        mapping_name = _expr_target_name(mapping_expr)
        key_name = _str_constant(key_expr)
        symbol_name = key_name
        target = (
            f"{mapping_name}[{key_name!r}]"
            if mapping_name and key_name
            else (mapping_name or key_name)
        )

    elif variant == "delattr":
        target_expr = call.args[0] if call.args else _get_kwarg(call, "target")
        name_expr = call.args[1] if len(call.args) >= 2 else _get_kwarg(call, "name")
        if name_expr is None:
            target = _expr_target_name(target_expr)
            if target:
                symbol_name = target.rsplit(".", 1)[-1]
        else:
            obj_name = _expr_target_name(target_expr)
            attr_name = _str_constant(name_expr)
            symbol_name = attr_name
            target = _join_target(obj_name, attr_name)

    return PatchSite(
        kind=kind,
        target=target,
        symbol_name=symbol_name,
        line=call.lineno,
        node=call,
        bound_name=bound_name,
        return_value_node=return_value_node,
    )


def _extract_module_imports(module: ast.Module) -> dict[str, str]:
    """Collect module-level imports as `{local_name: qualified_name}`."""
    imports: dict[str, str] = {}

    def _visit_node(node: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        if isinstance(node, ast.Import):
            for alias in node.names:
                local_name = alias.asname or alias.name
                imports[local_name] = alias.name
            return
        if isinstance(node, ast.ImportFrom):
            module_name = node.module or ""
            prefix = "." * node.level + module_name
            for alias in node.names:
                if alias.name == "*":
                    continue
                local_name = alias.asname or alias.name
                if prefix:
                    sep = "" if prefix.endswith(".") else "."
                    qualified = f"{prefix}{sep}{alias.name}"
                else:
                    qualified = alias.name
                imports[local_name] = qualified
            return
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.stmt, ast.ExceptHandler, ast.match_case)):
                _visit_node(child)

    for stmt in module.body:
        _visit_node(stmt)
    return imports


def _extract_decorator_patches(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    positional_params: Sequence[str],
    imports: dict[str, str],
) -> list[PatchSite]:
    """Extract `@patch*` decorator sites, mapping stacked decorators bottom-to-top."""
    matched: list[tuple[int, ast.Call, str]] = []
    for idx, decorator in enumerate(fn.decorator_list):
        if isinstance(decorator, ast.Call):
            variant = _classify_patch_call(decorator, imports)
            if variant is not None:
                matched.append((idx, decorator, variant))

    if not matched:
        return []

    bound_by_index: dict[int, str | None] = {}
    param_idx = 0
    for idx, call, variant in reversed(matched):
        if _patch_decorator_injects_arg(call, variant) and param_idx < len(positional_params):
            bound_by_index[idx] = positional_params[param_idx]
            param_idx += 1
        else:
            bound_by_index[idx] = None

    return [
        _build_patch_site(call, "decorator", variant, bound_by_index[idx], imports)
        for idx, call, variant in matched
    ]


def _collect_body_assertions_and_patches(
    body: Sequence[ast.stmt],
    imports: dict[str, str],
) -> tuple[list[ast.Assert], list[PatchSite]]:
    """Walk direct test-body statements without descending into nested defs/classes."""
    assertions: list[ast.Assert] = []
    patches: list[PatchSite] = []

    def _try_collect_bound_mocker(bound_name: str, value: ast.expr) -> bool:
        if not isinstance(value, ast.Call):
            return False
        mocker_variant = _classify_mocker_call(value)
        if mocker_variant is None:
            return False
        patches.append(_build_patch_site(value, "mocker", mocker_variant, bound_name, imports))
        for arg in value.args:
            _visit(arg)
        for kw in value.keywords:
            _visit(kw.value)
        return True

    def _visit(node: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return

        if isinstance(node, ast.Assert):
            assertions.append(node)

        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if isinstance(item.context_expr, ast.Call):
                    variant = _classify_patch_call(item.context_expr, imports)
                    if variant is not None:
                        bound = (
                            item.optional_vars.id
                            if isinstance(item.optional_vars, ast.Name)
                            else None
                        )
                        patches.append(
                            _build_patch_site(
                                item.context_expr,
                                "with",
                                variant,
                                bound,
                                imports,
                            )
                        )
                _visit(item.context_expr)
                if item.optional_vars is not None:
                    _visit(item.optional_vars)
            for stmt in node.body:
                _visit(stmt)
            return

        elif isinstance(node, ast.Assign):
            if (
                len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and _try_collect_bound_mocker(node.targets[0].id, node.value)
            ):
                return

        elif isinstance(node, ast.AnnAssign):
            if (
                isinstance(node.target, ast.Name)
                and node.value is not None
                and _try_collect_bound_mocker(node.target.id, node.value)
            ):
                return

        elif isinstance(node, ast.NamedExpr):
            if _try_collect_bound_mocker(node.target.id, node.value):
                return

        elif isinstance(node, ast.Call):
            mocker_variant = _classify_mocker_call(node)
            if mocker_variant is not None:
                patches.append(_build_patch_site(node, "mocker", mocker_variant, None, imports))
            else:
                mp_variant = _classify_monkeypatch_call(node)
                if mp_variant is not None:
                    patches.append(
                        _build_patch_site(node, "monkeypatch", mp_variant, None, imports)
                    )

        for field in node._fields:
            value = getattr(node, field, None)
            if isinstance(value, ast.AST):
                if not isinstance(value, _LEAF_AST_NODES):
                    _visit(value)
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, ast.AST) and not isinstance(item, _LEAF_AST_NODES):
                        _visit(item)

    for stmt in body:
        _visit(stmt)

    return assertions, patches


def _collect_body_assertions_only(body: Sequence[ast.stmt]) -> list[ast.Assert]:
    """Collect direct test-body `ast.Assert` statements in DFS order without expressions."""
    assertions: list[ast.Assert] = []
    try_star_cls: type[ast.AST] | None = getattr(ast, "TryStar", None)

    def _walk(stmts: Sequence[ast.stmt]) -> None:
        for stmt in stmts:
            if isinstance(stmt, ast.Assert):
                assertions.append(stmt)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            elif isinstance(stmt, (ast.If, ast.For, ast.AsyncFor, ast.While)):
                _walk(stmt.body)
                if stmt.orelse:
                    _walk(stmt.orelse)
            elif isinstance(stmt, (ast.With, ast.AsyncWith)):
                _walk(stmt.body)
            elif isinstance(stmt, ast.Try):
                _walk(stmt.body)
                for handler in stmt.handlers:
                    _walk(handler.body)
                if stmt.orelse:
                    _walk(stmt.orelse)
                if stmt.finalbody:
                    _walk(stmt.finalbody)
            elif try_star_cls is not None and isinstance(stmt, try_star_cls):
                _walk(getattr(stmt, "body", ()))
                for handler in getattr(stmt, "handlers", ()):
                    _walk(handler.body)
                orelse = getattr(stmt, "orelse", ())
                if orelse:
                    _walk(orelse)
                finalbody = getattr(stmt, "finalbody", ())
                if finalbody:
                    _walk(finalbody)
            elif isinstance(stmt, ast.Match):
                for case in stmt.cases:
                    _walk(case.body)

    _walk(body)
    return assertions


def _source_may_have_patches(source: str, imports: dict[str, str]) -> bool:
    """Return True if the module source or imports could possibly contain patch/mock calls."""
    if "patch" in source or "mocker" in source or "monkeypatch" in source:
        return True
    return any(
        val in _PATCH_TARGETS or val.endswith(".patch") or ".patch." in val
        for val in imports.values()
    )


def _build_test_context(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    file_path: str,
    qualname: str,
    source_lines: tuple[str, ...],
    class_decorators: Sequence[ast.expr],
    imports: dict[str, str],
    config: TautologyConfig,
    may_have_patches: bool = True,
) -> ParsedTestContext:
    """Construct a `ParsedTestContext` for a single discovered test function/method."""
    positional_params = [
        arg.arg for arg in (*fn.args.posonlyargs, *fn.args.args) if arg.arg not in ("self", "cls")
    ]
    kwonly_params = [arg.arg for arg in fn.args.kwonlyargs if arg.arg not in ("self", "cls")]
    fixture_args = tuple((*positional_params, *kwonly_params))

    decorators = (*class_decorators, *fn.decorator_list)
    start_line = min((fn.lineno, *(d.lineno for d in fn.decorator_list)))
    end_line = fn.end_lineno if fn.end_lineno is not None else fn.lineno

    if may_have_patches:
        decorator_patches = _extract_decorator_patches(fn, positional_params, imports)
        assertions, body_patches = _collect_body_assertions_and_patches(fn.body, imports)
        patch_calls = tuple((*decorator_patches, *body_patches))
    else:
        assertions = _collect_body_assertions_only(fn.body)
        patch_calls = ()

    return ParsedTestContext(
        file_path=file_path,
        test_name=fn.name,
        qualname=qualname,
        node=fn,
        source_lines=source_lines,
        decorators=decorators,
        fixture_args=fixture_args,
        imports=imports,
        assertions=tuple(assertions),
        patch_calls=patch_calls,
        config=config,
        start_line=start_line,
        end_line=end_line,
    )


def _extract_class_tests(
    cls: ast.ClassDef,
    *,
    prefix: str,
    inherited_decorators: Sequence[ast.expr],
    file_path: str,
    source_lines: tuple[str, ...],
    imports: dict[str, str],
    config: TautologyConfig,
    out: list[ParsedTestContext],
    may_have_patches: bool = True,
) -> None:
    """Extract `test_*` methods (and nested `Test*` classes) from a `Test*` class."""
    cls_qual = f"{prefix}.{cls.name}" if prefix else cls.name
    cls_decorators = (*inherited_decorators, *cls.decorator_list)

    for stmt in cls.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and stmt.name.startswith(
            "test_"
        ):
            out.append(
                _build_test_context(
                    stmt,
                    file_path=file_path,
                    qualname=f"{cls_qual}.{stmt.name}",
                    source_lines=source_lines,
                    class_decorators=cls_decorators,
                    imports=imports,
                    config=config,
                    may_have_patches=may_have_patches,
                )
            )
        elif isinstance(stmt, ast.ClassDef) and stmt.name.startswith("Test"):
            _extract_class_tests(
                stmt,
                prefix=cls_qual,
                inherited_decorators=cls_decorators,
                file_path=file_path,
                source_lines=source_lines,
                imports=imports,
                config=config,
                out=out,
                may_have_patches=may_have_patches,
            )


def extract_test_contexts(
    file_path: str | Path,
    config: TautologyConfig,
    source: str | None = None,
) -> list[ParsedTestContext]:
    """Parse a Python test file once and extract `ParsedTestContext` records for all tests."""
    path_str = str(file_path)
    if source is None:
        try:
            source = Path(file_path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return []

    try:
        module = ast.parse(source, filename=path_str)
    except (SyntaxError, ValueError):
        return []

    source_lines = tuple(source.splitlines())
    imports = _extract_module_imports(module)
    may_have_patches = _source_may_have_patches(source, imports)
    contexts: list[ParsedTestContext] = []

    for stmt in module.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and stmt.name.startswith(
            "test_"
        ):
            contexts.append(
                _build_test_context(
                    stmt,
                    file_path=path_str,
                    qualname=stmt.name,
                    source_lines=source_lines,
                    class_decorators=(),
                    imports=imports,
                    config=config,
                    may_have_patches=may_have_patches,
                )
            )
        elif isinstance(stmt, ast.ClassDef) and stmt.name.startswith("Test"):
            _extract_class_tests(
                stmt,
                prefix="",
                inherited_decorators=(),
                file_path=path_str,
                source_lines=source_lines,
                imports=imports,
                config=config,
                out=contexts,
                may_have_patches=may_have_patches,
            )

    return contexts


__all__ = [
    "ParsedTestContext",
    "PatchKind",
    "PatchSite",
    "extract_test_contexts",
]
