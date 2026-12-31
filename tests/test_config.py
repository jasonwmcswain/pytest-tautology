from __future__ import annotations

from dataclasses import FrozenInstanceError
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import pytest_tautology.config as config_mod
from pytest_tautology import __version__
from pytest_tautology.config import (
    KNOWN_RULE_IDS,
    TautologyConfig,
    _find_pyproject,
    _load_toml_file,
    _parse_minimal_toml,
    load_config,
    parse_rule_list,
)
from pytest_tautology.core.protocol import SEVERITY_RANK, Finding, TautologyRule


def test_version_and_finding_contract() -> None:
    assert __version__ == "1.0.1"
    f = Finding(
        rule_id="TAU004",
        severity="error",
        file_path="tests/test_a.py",
        line=10,
        test_name="test_x",
        message="msg",
        remediation_hint="hint",
    )
    assert f.rule_id == "TAU004"
    assert f.severity == "error"
    assert f.file_path == "tests/test_a.py"
    assert f.line == 10
    assert f.test_name == "test_x"
    assert f.message == "msg"
    assert f.remediation_hint == "hint"
    assert SEVERITY_RANK["error"] > SEVERITY_RANK["warning"] > SEVERITY_RANK["info"]

    with pytest.raises(FrozenInstanceError):
        f.line = 20  # type: ignore[misc]


def test_tautology_rule_protocol_structural_conformance() -> None:
    class DummyRule:
        rule_id: str = "TAU001"
        default_severity = "error"

        def check(self, ctx: Any) -> list[Finding]:
            return []

    rule: TautologyRule = DummyRule()  # type: ignore[assignment]
    assert rule.rule_id == "TAU001"
    assert rule.default_severity == "error"
    assert rule.check(None) == []


def test_known_rule_ids() -> None:
    expected = frozenset(f"TAU00{i}" for i in range(1, 9))
    assert expected == KNOWN_RULE_IDS


def test_default_config() -> None:
    cfg = TautologyConfig()
    assert cfg.fail_on == "error"
    assert cfg.max_mocks == 3
    assert cfg.select is None
    assert cfg.ignore == ()
    assert cfg.assertion_helper_prefixes == ("assert_", "verify_", "check_")
    assert cfg.exclude == ()
    assert cfg.diff is False
    assert cfg.base == "origin/main"
    assert cfg.json_path is None
    assert cfg.sarif_path is None


def test_load_config_from_pyproject_and_cli_overrides(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        "[tool.pytest-tautology]\n"
        'fail_on = "warning"\n'
        "max_mocks = 5\n"
        'select = ["TAU001", "TAU004"]\n'
        'ignore = ["TAU008"]\n'
        'assertion_helper_prefixes = ["assert_", "verify_"]\n'
        'exclude = ["tests/legacy/**"]\n'
        "diff = true\n"
        'base = "origin/develop"\n'
        'json_path = "out/report.json"\n'
        'sarif_path = "out/report.sarif"\n',
        encoding="utf-8",
    )
    cfg = load_config(
        pyproject_path=pyproject,
        overrides={
            "fail_on": "error",
            "max_mocks": 2,
            "json_path": None,
            "sarif_path": tmp_path / "custom.sarif",
        },
    )
    assert cfg.fail_on == "error"
    assert cfg.max_mocks == 2
    assert cfg.select == ("TAU001", "TAU004")
    assert cfg.ignore == ("TAU008",)
    assert cfg.assertion_helper_prefixes == ("assert_", "verify_")
    assert cfg.exclude == ("tests/legacy/**",)
    assert cfg.diff is True
    assert cfg.base == "origin/develop"
    assert cfg.json_path == "out/report.json"
    assert cfg.sarif_path == str(tmp_path / "custom.sarif")


def test_load_config_walks_up_directories_and_accepts_file_start_dir(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[tool.pytest-tautology]\nfail-on = "info"\nmax-mocks = 7\n',
        encoding="utf-8",
    )
    nested = tmp_path / "pkg" / "subpkg"
    nested.mkdir(parents=True)
    test_file = nested / "test_mod.py"
    test_file.write_text("", encoding="utf-8")

    cfg_from_dir = load_config(start_dir=nested)
    assert cfg_from_dir.fail_on == "info"
    assert cfg_from_dir.max_mocks == 7

    assert _find_pyproject(test_file) == pyproject


def test_find_pyproject_returns_none_at_filesystem_root() -> None:
    assert _find_pyproject(Path("/")) is None


def test_load_config_defaults_when_missing_or_empty_section(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "demo"\n', encoding="utf-8")

    cfg = load_config(pyproject_path=pyproject)
    assert cfg == TautologyConfig()


def test_parse_rule_list() -> None:
    assert parse_rule_list(None) is None
    assert parse_rule_list("") is None
    assert parse_rule_list("   ") is None
    assert parse_rule_list("tau001, TAU004 , tau001") == ("TAU001", "TAU004")
    assert parse_rule_list(["TAU002", " tau003 "]) == ("TAU002", "TAU003")
    assert parse_rule_list([]) is None

    with pytest.raises(ValueError, match="Unknown rule"):
        parse_rule_list("TAU999")
    with pytest.raises(ValueError, match="must be a string"):
        parse_rule_list([123])  # type: ignore[list-item]
    with pytest.raises(ValueError, match="string or sequence"):
        parse_rule_list(123)  # type: ignore[arg-type]


def test_minimal_toml_fallback_parser() -> None:
    text = (
        "# top-level comment\n"
        '[tool.other]\nfoo = "bar"\n'
        "[[tool.other.items]]\n"
        'name = "ignored"\n'
        "[tool.pytest-tautology]\n"
        'fail_on = "info" # comment\n'
        "max_mocks = 4\n"
        "diff = false\n"
        "enabled = true\n"
        "base = 'main#branch' # single-quoted with hash inside\n"
        'escaped = "hello \\"world\\" \\\\ \\n"\n'
        'select = ["TAU001", "TAU002"]\n'
        "ignore = [\n"
        '    "TAU007",\n'
        '    "TAU008",\n'
        "]\n"
        "empty = []\n"
        'nested = [["a", \'b\'], ["c\\"d"]]\n'
        'exclude = ["tests/foo#bar/**"] # trailing comment after array\n'
        "malformed_line_without_equals\n"
    )
    parsed = _parse_minimal_toml(text)
    section = parsed["tool"]["pytest-tautology"]
    assert section["fail_on"] == "info"
    assert section["max_mocks"] == 4
    assert section["diff"] is False
    assert section["enabled"] is True
    assert section["base"] == "main#branch"
    assert section["escaped"] == 'hello "world" \\ \n'
    assert section["select"] == ["TAU001", "TAU002"]
    assert section["ignore"] == ["TAU007", "TAU008"]
    assert section["empty"] == []
    assert section["nested"] == [["a", "b"], ['c"d']]
    assert section["exclude"] == ["tests/foo#bar/**"]

    with pytest.raises(ValueError, match="Empty TOML value"):
        _parse_minimal_toml("[tool.pytest-tautology]\nfail_on = \n")
    with pytest.raises(ValueError, match="Unsupported TOML value"):
        _parse_minimal_toml("[tool.pytest-tautology]\nfail_on = not_a_value\n")


def test_minimal_toml_handles_pep621_and_multiline_strings() -> None:
    pep621_text = (
        "[build-system]\n"
        'requires = ["hatchling"]\n'
        'build-backend = "hatchling.build"\n'
        "\n"
        "[project]\n"
        'name = "demo-pkg"\n'
        'version = "1.0.1"\n'
        'license = { text = "Apache-2.0" }\n'
        "authors = [\n"
        '    { name = "Jason", email = "jason@example.com" },\n'
        "]\n"
        "threshold = 3.14\n"
        'inline_tricky = "escaped \\" quote and not \'\'\' multiline" # comment with """\n'
        'single_tricky = \'not """ multiline\'\n'
        'notes = """\n'
        'contains escaped \\"\\"\\" triple quotes\n'
        "[tool.pytest-tautology]\n"
        'fail_on = "none"\n'
        '"""\n'
        "literal_notes = '''\n"
        "[tool.pytest-tautology]\n"
        'fail_on = "info"\n'
        "'''\n"
        "matrix = [\n"
        '    ["a", "b"]\n'
        "]\n"
        "\n"
        "[tool.pytest-tautology]\n"
        'fail_on = "warning"\n'
        "max_mocks = 5\n"
        'select = ["TAU001", "TAU004"]\n'
    )
    parsed = _parse_minimal_toml(pep621_text)
    section = parsed["tool"]["pytest-tautology"]
    assert section["fail_on"] == "warning"
    assert section["max_mocks"] == 5
    assert section["select"] == ["TAU001", "TAU004"]

    # Also verify this repository's own pyproject.toml parses cleanly without crashing.
    repo_pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    repo_parsed = _parse_minimal_toml(repo_pyproject.read_text(encoding="utf-8"))
    assert "pytest-tautology" not in repo_parsed.get("tool", {})


def test_load_toml_file_python310_fallback_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text("[tool.pytest-tautology]\nmax_mocks = 6\n", encoding="utf-8")

    monkeypatch.setattr(config_mod.sys, "version_info", (3, 10, 12))

    # Case 1: tomli is not installed -> falls back to _parse_minimal_toml
    def raise_import_error(name: str) -> Any:
        raise ImportError(name)

    monkeypatch.setattr(config_mod.importlib, "import_module", raise_import_error)
    data = _load_toml_file(pyproject)
    assert data["tool"]["pytest-tautology"]["max_mocks"] == 6

    # Case 2: tomli is installed -> delegates to tomli.loads
    fake_tomli = SimpleNamespace(
        loads=lambda _text: {"tool": {"pytest-tautology": {"max_mocks": 9}}}
    )
    monkeypatch.setattr(config_mod.importlib, "import_module", lambda _name: fake_tomli)
    data_tomli = _load_toml_file(pyproject)
    assert data_tomli["tool"]["pytest-tautology"]["max_mocks"] == 9


def test_invalid_config_values_raise(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="fail_on"):
        load_config(start_dir=tmp_path, overrides={"fail_on": "fatal"})
    with pytest.raises(ValueError, match="max_mocks"):
        load_config(start_dir=tmp_path, overrides={"max_mocks": -1})
    with pytest.raises(ValueError, match="max_mocks"):
        load_config(start_dir=tmp_path, overrides={"max_mocks": True})
    with pytest.raises(ValueError, match="Unknown rule"):
        load_config(start_dir=tmp_path, overrides={"select": "TAU999"})
    with pytest.raises(ValueError, match="Unknown rule"):
        load_config(start_dir=tmp_path, overrides={"ignore": ["TAU000"]})
    with pytest.raises(ValueError, match="assertion_helper_prefixes"):
        load_config(start_dir=tmp_path, overrides={"assertion_helper_prefixes": "assert_"})
    with pytest.raises(ValueError, match="assertion_helper_prefixes"):
        load_config(start_dir=tmp_path, overrides={"assertion_helper_prefixes": [123]})
    with pytest.raises(ValueError, match="diff"):
        load_config(start_dir=tmp_path, overrides={"diff": "yes"})
    with pytest.raises(ValueError, match="base"):
        load_config(start_dir=tmp_path, overrides={"base": "   "})
    with pytest.raises(ValueError, match="base"):
        load_config(start_dir=tmp_path, overrides={"base": "--output=/tmp/pwned"})
    with pytest.raises(ValueError, match="base"):
        load_config(start_dir=tmp_path, overrides={"base": " -main"})
    with pytest.raises(ValueError, match="json_path"):
        load_config(start_dir=tmp_path, overrides={"json_path": 42})
    with pytest.raises(ValueError, match="sarif_path"):
        load_config(start_dir=tmp_path, overrides={"sarif_path": 42})
