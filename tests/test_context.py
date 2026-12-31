from __future__ import annotations

import ast
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from pytest_tautology.config import TautologyConfig
from pytest_tautology.core.context import (
    ParsedTestContext,
    PatchSite,
    extract_test_contexts,
)


def test_extracts_top_level_async_and_test_class_methods_only() -> None:
    source = """\
def helper():
    assert True

class HelperClass:
    def test_ignored_in_non_test_class(self):
        assert 1 == 1

def test_one():
    assert 1 == 1

async def test_async():
    assert 2 == 2

class TestSuite:
    def helper_method(self):
        assert True

    def test_method(self):
        assert 3 == 3

    async def test_async_method(self):
        assert 4 == 4
"""
    contexts = extract_test_contexts("tests/test_sample.py", TautologyConfig(), source=source)

    assert [(c.test_name, c.qualname) for c in contexts] == [
        ("test_one", "test_one"),
        ("test_async", "test_async"),
        ("test_method", "TestSuite.test_method"),
        ("test_async_method", "TestSuite.test_async_method"),
    ]
    assert isinstance(contexts[0].node, ast.FunctionDef)
    assert isinstance(contexts[1].node, ast.AsyncFunctionDef)
    assert isinstance(contexts[2].node, ast.FunctionDef)
    assert isinstance(contexts[3].node, ast.AsyncFunctionDef)
    assert contexts[0].file_path == "tests/test_sample.py"
    assert isinstance(contexts[0], ParsedTestContext)
    assert contexts[0].source_lines == tuple(source.splitlines())


def test_captures_fixture_args_imports_direct_assertions_and_line_bounds() -> None:
    source = """\
import os
from pkg.mod import fn as f
from pkg.other import util

@pytest.mark.smoke
def test_func(tmp_path, mocker, *, kw_fixture):
    def inner_helper():
        assert False

    class Inner:
        def method(self):
            assert False

    assert os.path.sep
    if True:
        assert f() == util()

class TestWithFixtures:
    def test_cls_method(self, db_session, caplog):
        assert db_session is not None
"""
    contexts = extract_test_contexts("tests/test_meta.py", TautologyConfig(), source=source)
    assert len(contexts) == 2

    func_ctx, method_ctx = contexts
    assert func_ctx.fixture_args == ("tmp_path", "mocker", "kw_fixture")
    assert method_ctx.fixture_args == ("db_session", "caplog")

    assert func_ctx.imports == {
        "os": "os",
        "f": "pkg.mod.fn",
        "util": "pkg.other.util",
    }
    assert method_ctx.imports == func_ctx.imports

    # Only direct test-body assertions (not inside inner_helper or Inner.method)
    assert len(func_ctx.assertions) == 2
    assert [a.lineno for a in func_ctx.assertions] == [14, 16]

    # start_line includes decorator line; end_line reaches last body line
    assert func_ctx.start_line == 5
    assert func_ctx.end_line == 16
    assert method_ctx.start_line == 19
    assert method_ctx.end_line == 20


def test_captures_patch_sites_across_all_supported_forms() -> None:
    source = """\
from unittest.mock import patch

@patch("pkg.mod.fn", return_value=1)
def test_decorator_patch(mock_fn):
    assert mock_fn() == 1

def test_with_patch_object():
    with patch.object(Obj, "method", return_value=2) as m:
        assert m() == 2

def test_mocker_patch(mocker):
    patched = mocker.patch("a.b.c", return_value=3)
    assert patched() == 3

def test_monkeypatch_forms(monkeypatch):
    monkeypatch.setattr(mod, "fn", lambda: 4)
    monkeypatch.setattr("pkg.mod.fn", fake)
    monkeypatch.setitem(config, "key", "val")
    monkeypatch.delattr(mod, "old_fn")
"""
    contexts = extract_test_contexts("tests/test_patches.py", TautologyConfig(), source=source)
    assert len(contexts) == 4

    # 1. @patch decorator
    dec_patches = contexts[0].patch_calls
    assert len(dec_patches) == 1
    p0 = dec_patches[0]
    assert isinstance(p0, PatchSite)
    assert p0.kind == "decorator"
    assert p0.target == "pkg.mod.fn"
    assert p0.symbol_name == "fn"
    assert p0.bound_name == "mock_fn"
    assert p0.line == 3
    assert isinstance(p0.return_value_node, ast.Constant)
    assert p0.return_value_node.value == 1

    # 2. with patch.object(...) as m
    with_patches = contexts[1].patch_calls
    assert len(with_patches) == 1
    p1 = with_patches[0]
    assert p1.kind == "with"
    assert p1.target == "Obj.method"
    assert p1.symbol_name == "method"
    assert p1.bound_name == "m"
    assert p1.line == 8
    assert isinstance(p1.return_value_node, ast.Constant)
    assert p1.return_value_node.value == 2

    # 3. mocker.patch(...)
    mocker_patches = contexts[2].patch_calls
    assert len(mocker_patches) == 1
    p2 = mocker_patches[0]
    assert p2.kind == "mocker"
    assert p2.target == "a.b.c"
    assert p2.symbol_name == "c"
    assert p2.bound_name == "patched"
    assert p2.line == 12
    assert isinstance(p2.return_value_node, ast.Constant)
    assert p2.return_value_node.value == 3

    # 4. monkeypatch forms
    mp_patches = contexts[3].patch_calls
    assert len(mp_patches) == 4
    mp0, mp1, mp2, mp3 = mp_patches

    assert mp0.kind == "monkeypatch"
    assert mp0.target == "mod.fn"
    assert mp0.symbol_name == "fn"
    assert mp0.bound_name is None
    assert isinstance(mp0.return_value_node, ast.Constant)
    assert mp0.return_value_node.value == 4

    assert mp1.kind == "monkeypatch"
    assert mp1.target == "pkg.mod.fn"
    assert mp1.symbol_name == "fn"
    assert mp1.bound_name is None
    assert mp1.return_value_node is None

    assert mp2.kind == "monkeypatch"
    assert mp2.symbol_name == "key"

    assert mp3.kind == "monkeypatch"
    assert mp3.target == "mod.old_fn"
    assert mp3.symbol_name == "old_fn"


def test_stacked_patch_decorators_map_bottom_to_top_excluding_self_and_non_injecting() -> None:
    source = """\
import unittest.mock as mock
from unittest.mock import patch

class TestStacked:
    @patch("pkg.outer", return_value="out")
    @patch.dict("os.environ", {"A": "1"})
    @mock.patch("pkg.middle", new=custom_replacement)
    @unittest.mock.patch("pkg.inner", return_value="in")
    def test_order(self, mock_inner, mock_outer, tmp_path):
        assert mock_inner() == "in"
        assert mock_outer() == "out"
"""
    contexts = extract_test_contexts("tests/test_stacked.py", TautologyConfig(), source=source)
    assert len(contexts) == 1
    patches = contexts[0].patch_calls
    assert len(patches) == 4

    by_target = {p.target: p for p in patches}
    assert by_target["pkg.inner"].bound_name == "mock_inner"
    assert by_target["pkg.outer"].bound_name == "mock_outer"
    assert by_target["os.environ"].bound_name is None
    assert by_target["pkg.middle"].bound_name is None


def test_mocker_spy_and_patch_object_and_patch_multiple() -> None:
    source = """\
from unittest.mock import patch

@patch.multiple("pkg.mod", foo=1, bar=2)
def test_multiple_and_spy(mocker):
    spy = mocker.spy(service, "compute")
    m = mocker.patch.object(Client, "fetch", return_value={"ok": True})
    assert spy is not None
    assert m() == {"ok": True}
"""
    contexts = extract_test_contexts("tests/test_more_patches.py", TautologyConfig(), source=source)
    assert len(contexts) == 1
    patches = contexts[0].patch_calls
    assert len(patches) == 3

    assert patches[0].kind == "decorator"
    assert patches[0].target == "pkg.mod"
    assert patches[0].symbol_name == "mod"
    assert patches[0].bound_name is None

    assert patches[1].kind == "mocker"
    assert patches[1].target == "service.compute"
    assert patches[1].symbol_name == "compute"
    assert patches[1].bound_name == "spy"

    assert patches[2].kind == "mocker"
    assert patches[2].target == "Client.fetch"
    assert patches[2].symbol_name == "fetch"
    assert patches[2].bound_name == "m"
    assert isinstance(patches[2].return_value_node, ast.Dict)


def test_has_marker_and_tautology_ignored_rules() -> None:
    source = """\
import pytest

@pytest.mark.smoke
@pytest.mark.tautology_ignore("TAU001", "TAU004")
def test_specific_ignores():
    assert True

@pytest.mark.tautology_ignore
def test_bare_ignore():
    pass

@pytest.mark.tautology_ignore()
def test_empty_call_ignore():
    pass

def test_no_markers():
    assert 1 == 1
"""
    contexts = extract_test_contexts("tests/test_markers.py", TautologyConfig(), source=source)
    assert len(contexts) == 4

    c_specific, c_bare, c_empty_call, c_none = contexts
    assert c_specific.has_marker("smoke") is True
    assert c_specific.has_marker("slow") is False
    assert c_specific.has_marker("tautology_ignore") is True
    assert c_specific.tautology_ignored_rules() == {"TAU001", "TAU004"}

    assert c_bare.has_marker("tautology_ignore") is True
    assert c_bare.tautology_ignored_rules() == {"*"}

    assert c_empty_call.has_marker("tautology_ignore") is True
    assert c_empty_call.tautology_ignored_rules() == {"*"}

    assert c_none.has_marker("smoke") is False
    assert c_none.tautology_ignored_rules() == set()


def test_marker_via_imported_mark_alias_and_class_markers() -> None:
    source = """\
from pytest import mark as m

@m.smoke
class TestClassMarked:
    @m.tautology_ignore("tau003")
    def test_inherits_class_marker(self):
        assert self is not None
"""
    contexts = extract_test_contexts("tests/test_cls_markers.py", TautologyConfig(), source=source)
    assert len(contexts) == 1
    ctx = contexts[0]
    assert ctx.has_marker("smoke") is True
    assert ctx.tautology_ignored_rules() == {"TAU003"}
    # start_line is the method's decorator line, not the class decorator line
    assert ctx.start_line == 5


def test_syntax_error_and_invalid_utf8_and_missing_file_return_empty(tmp_path: Path) -> None:
    cfg = TautologyConfig()

    # SyntaxError via source argument
    assert extract_test_contexts("broken.py", cfg, source="def test_broken(:\n    pass\n") == []

    # SyntaxError on disk
    bad_syntax = tmp_path / "test_bad_syntax.py"
    bad_syntax.write_text("def test_oops(:\n", encoding="utf-8")
    assert extract_test_contexts(bad_syntax, cfg) == []

    # Invalid UTF-8 bytes on disk
    bad_bytes = tmp_path / "test_bad_bytes.py"
    bad_bytes.write_bytes(b"\xff\xfe\x00\x00def test_bin(): pass\n")
    assert extract_test_contexts(bad_bytes, cfg) == []

    # Non-existent file on disk
    assert extract_test_contexts(tmp_path / "does_not_exist.py", cfg) == []


def test_dataclasses_are_frozen() -> None:
    contexts = extract_test_contexts(
        "tests/test_frozen.py",
        TautologyConfig(),
        source='from unittest.mock import patch\n@patch("a.b")\ndef test_x(m):\n    assert m\n',
    )
    ctx = contexts[0]
    with pytest.raises(FrozenInstanceError):
        ctx.test_name = "other"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        ctx.patch_calls[0].target = "other"  # type: ignore[misc]


def test_reads_valid_file_from_disk_and_handles_nested_classes_and_imports(tmp_path: Path) -> None:
    test_file = tmp_path / "test_disk.py"
    test_file.write_text(
        """\
from . import local_mod
from .sub import helper as h
from something import *

try:
    import tomllib
except ImportError:
    import tomli as tomllib

class TestOuter:
    class TestInner:
        def test_deep(self):
            assert tomllib is not None
""",
        encoding="utf-8",
    )
    contexts = extract_test_contexts(test_file, TautologyConfig())
    assert len(contexts) == 1
    ctx = contexts[0]
    assert ctx.file_path == str(test_file)
    assert ctx.qualname == "TestOuter.TestInner.test_deep"
    assert ctx.imports["local_mod"] == ".local_mod"
    assert ctx.imports["h"] == ".sub.helper"
    assert ctx.imports["tomllib"] == "tomli"
    assert "*" not in ctx.imports


def test_additional_patch_and_marker_edge_cases() -> None:
    source = """\
import pytest
from unittest.mock import MagicMock, patch

@custom_decorator
@pytest.mark.tautology_ignore(rules=["TAU005", "TAU008"])
@patch("pkg.fn", new=MagicMock(return_value=99))
@patch.object(Service, "run", lambda x: 7)
def test_edge_patches(mocker, monkeypatch):
    ann_mock: MagicMock = mocker.patch("pkg.ann", return_value=10)
    if (walrus_mock := mocker.patch("pkg.walrus", return_value=20)):
        pass
    mocker.patch("pkg.unbound")
    monkeypatch.setattr("pkg.str_fn", lambda: 55)
    monkeypatch.delattr("pkg.old_target")
    with patch("pkg.no_as"):
        assert ann_mock() == 10
        assert walrus_mock() == 20
"""
    contexts = extract_test_contexts("tests/test_edges.py", TautologyConfig(), source=source)
    assert len(contexts) == 1
    ctx = contexts[0]

    assert ctx.tautology_ignored_rules() == {"TAU005", "TAU008"}
    assert ctx.has_marker("custom_decorator") is False

    by_target = {p.target: p for p in ctx.patch_calls}
    assert by_target["pkg.fn"].bound_name is None
    assert isinstance(by_target["pkg.fn"].return_value_node, ast.Constant)
    assert by_target["pkg.fn"].return_value_node.value == 99

    assert by_target["Service.run"].bound_name is None
    assert isinstance(by_target["Service.run"].return_value_node, ast.Constant)
    assert by_target["Service.run"].return_value_node.value == 7

    assert by_target["pkg.ann"].bound_name == "ann_mock"
    assert by_target["pkg.walrus"].bound_name == "walrus_mock"
    assert by_target["pkg.unbound"].bound_name is None

    assert by_target["pkg.str_fn"].symbol_name == "str_fn"
    assert isinstance(by_target["pkg.str_fn"].return_value_node, ast.Constant)
    assert by_target["pkg.str_fn"].return_value_node.value == 55

    assert by_target["pkg.old_target"].symbol_name == "old_target"
    assert by_target["pkg.no_as"].kind == "with"
    assert by_target["pkg.no_as"].bound_name is None
