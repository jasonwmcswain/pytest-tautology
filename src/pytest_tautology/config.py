"""Configuration dataclass and pyproject.toml loader for pytest-tautology."""

from __future__ import annotations

import importlib
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from pytest_tautology.core.protocol import FailOnLevel

KNOWN_RULE_IDS: frozenset[str] = frozenset(
    {
        "TAU001",
        "TAU002",
        "TAU003",
        "TAU004",
        "TAU005",
        "TAU006",
        "TAU007",
        "TAU008",
    }
)

_VALID_FAIL_ON_LEVELS: frozenset[str] = frozenset({"error", "warning", "info", "none"})
_DEFAULT_ASSERTION_HELPER_PREFIXES: tuple[str, ...] = ("assert_", "verify_", "check_")


@dataclass(frozen=True, slots=True)
class TautologyConfig:
    """Resolved runtime configuration for pytest-tautology."""

    fail_on: FailOnLevel = "error"
    max_mocks: int = 3
    select: tuple[str, ...] | None = None
    ignore: tuple[str, ...] = ()
    assertion_helper_prefixes: tuple[str, ...] = _DEFAULT_ASSERTION_HELPER_PREFIXES
    exclude: tuple[str, ...] = ()
    diff: bool = False
    base: str = "origin/main"
    json_path: str | None = None
    sarif_path: str | None = None


def parse_rule_list(raw: str | Sequence[str] | None) -> tuple[str, ...] | None:
    """Parse and validate a rule list from a comma-separated string or string sequence."""
    if raw is None:
        return None

    items: list[str]
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",") if part.strip()]
    elif isinstance(raw, Sequence):
        items = []
        for entry in raw:
            if not isinstance(entry, str):
                raise ValueError(f"Rule ID must be a string, got {type(entry).__name__}")
            stripped = entry.strip()
            if stripped:
                items.append(stripped)
    else:
        raise ValueError(
            f"Rule list must be a string or sequence of strings, got {type(raw).__name__}"
        )

    if not items:
        return None

    seen: set[str] = set()
    normalized: list[str] = []
    for item in items:
        rule_id = item.upper()
        if rule_id not in KNOWN_RULE_IDS:
            valid = ", ".join(sorted(KNOWN_RULE_IDS))
            raise ValueError(f"Unknown rule ID {item!r}. Valid rule IDs: {valid}")
        if rule_id not in seen:
            seen.add(rule_id)
            normalized.append(rule_id)

    return tuple(normalized)


def _strip_toml_comment(line: str) -> str:
    """Remove a trailing `# ...` comment outside single or double quoted strings."""
    in_double = False
    in_single = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if in_double:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            if ch == "'":
                in_single = False
        else:
            if ch == '"':
                in_double = True
            elif ch == "'":
                in_single = True
            elif ch == "#":
                return line[:idx]
    return line


def _split_toml_array_items(inner: str) -> list[str]:
    """Split top-level comma-separated TOML array items, respecting quotes and nested brackets."""
    items: list[str] = []
    current: list[str] = []
    in_double = False
    in_single = False
    escaped = False
    depth = 0

    for ch in inner:
        if escaped:
            current.append(ch)
            escaped = False
            continue
        if in_double:
            current.append(ch)
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
            continue
        if in_single:
            current.append(ch)
            if ch == "'":
                in_single = False
            continue

        if ch == '"':
            in_double = True
            current.append(ch)
        elif ch == "'":
            in_single = True
            current.append(ch)
        elif ch == "[":
            depth += 1
            current.append(ch)
        elif ch == "]":
            depth -= 1
            current.append(ch)
        elif ch == "," and depth == 0:
            token = "".join(current).strip()
            if token:
                items.append(token)
            current = []
        else:
            current.append(ch)

    trailing = "".join(current).strip()
    if trailing:
        items.append(trailing)
    return items


def _unescape_basic_string(raw: str) -> str:
    """Decode standard TOML basic-string escape sequences."""
    escapes = {
        "b": "\b",
        "t": "\t",
        "n": "\n",
        "f": "\f",
        "r": "\r",
        '"': '"',
        "\\": "\\",
    }
    out: list[str] = []
    idx = 0
    length = len(raw)
    while idx < length:
        ch = raw[idx]
        if ch == "\\" and idx + 1 < length:
            nxt = raw[idx + 1]
            out.append(escapes.get(nxt, nxt))
            idx += 2
        else:
            out.append(ch)
            idx += 1
    return "".join(out)


def _parse_toml_value(raw_value: str) -> Any:
    """Parse a minimal TOML scalar or array value."""
    value = raw_value.strip()
    if not value:
        raise ValueError("Empty TOML value")

    if value.startswith('"') and value.endswith('"') and len(value) >= 2:
        return _unescape_basic_string(value[1:-1])
    if value.startswith("'") and value.endswith("'") and len(value) >= 2:
        return value[1:-1]
    if value == "true":
        return True
    if value == "false":
        return False
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        if not inner:
            return []
        return [_parse_toml_value(item) for item in _split_toml_array_items(inner)]

    int_candidate = value.replace("_", "")
    try:
        return int(int_candidate)
    except ValueError as exc:
        raise ValueError(f"Unsupported TOML value in fallback parser: {value!r}") from exc


def _bracket_balance(text: str) -> int:
    """Return net square-bracket depth outside string literals."""
    depth = 0
    in_double = False
    in_single = False
    escaped = False
    for ch in text:
        if escaped:
            escaped = False
            continue
        if in_double:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            if ch == "'":
                in_single = False
        else:
            if ch == '"':
                in_double = True
            elif ch == "'":
                in_single = True
            elif ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
    return depth


def _scan_non_target_line(
    line: str,
    multiline_delim: str | None,
    open_brackets: int,
) -> tuple[str | None, int]:
    """Update multiline-string and square-bracket state while skipping non-target TOML lines."""
    idx = 0
    length = len(line)
    in_double = False
    in_single = False
    escaped = False

    while idx < length:
        if multiline_delim is not None:
            if multiline_delim == '"""':
                if escaped:
                    escaped = False
                    idx += 1
                    continue
                if line[idx] == "\\":
                    escaped = True
                    idx += 1
                    continue
            if line.startswith(multiline_delim, idx):
                multiline_delim = None
                idx += 3
                continue
            idx += 1
            continue

        ch = line[idx]
        if in_double:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
            idx += 1
            continue

        if in_single:
            if ch == "'":
                in_single = False
            idx += 1
            continue

        if ch == "#":
            break
        if line.startswith('"""', idx):
            multiline_delim = '"""'
            idx += 3
            continue
        if line.startswith("'''", idx):
            multiline_delim = "'''"
            idx += 3
            continue
        if ch == '"':
            in_double = True
        elif ch == "'":
            in_single = True
        elif ch == "[":
            open_brackets += 1
        elif ch == "]":
            open_brackets = max(0, open_brackets - 1)
        idx += 1

    return multiline_delim, open_brackets


def _parse_minimal_toml(text: str) -> dict[str, Any]:
    """Minimal stdlib-only fallback TOML parser supporting `[tool.pytest-tautology]`."""
    root: dict[str, Any] = {}
    target_path = ("tool", "pytest-tautology")
    current_path: tuple[str, ...] = ()
    target_table: dict[str, Any] | None = None
    multiline_delim: str | None = None
    open_brackets = 0
    lines = text.splitlines()
    idx = 0
    total = len(lines)

    while idx < total:
        raw_line = lines[idx]
        idx += 1

        if multiline_delim is not None:
            multiline_delim, open_brackets = _scan_non_target_line(
                raw_line, multiline_delim, open_brackets
            )
            continue

        cleaned = _strip_toml_comment(raw_line).strip()
        if not cleaned:
            continue

        if open_brackets == 0:
            if cleaned.startswith("[[") and cleaned.endswith("]]"):
                current_path = ()
                continue

            if cleaned.startswith("[") and cleaned.endswith("]"):
                header = cleaned[1:-1].strip()
                current_path = tuple(
                    part.strip().strip('"').strip("'") for part in header.split(".")
                )
                if current_path == target_path and target_table is None:
                    tool_dict = root.setdefault("tool", {})
                    target_table = tool_dict.setdefault("pytest-tautology", {})
                continue

        if current_path != target_path:
            multiline_delim, open_brackets = _scan_non_target_line(
                raw_line, multiline_delim, open_brackets
            )
            continue

        if "=" not in cleaned or target_table is None:
            continue

        key_raw, val_raw = cleaned.split("=", 1)
        key = key_raw.strip().strip('"').strip("'")
        val_text = val_raw.strip()

        while _bracket_balance(val_text) > 0 and idx < total:
            next_cleaned = _strip_toml_comment(lines[idx]).strip()
            idx += 1
            if next_cleaned:
                val_text = f"{val_text} {next_cleaned}"

        target_table[key] = _parse_toml_value(val_text)

    return root


def _load_toml_file(path: Path) -> dict[str, Any]:
    """Load a TOML file using stdlib tomllib, optional tomli, or the minimal fallback parser."""
    text = path.read_text(encoding="utf-8")
    if sys.version_info >= (3, 11):
        import tomllib

        return tomllib.loads(text)

    try:
        tomli = importlib.import_module("tomli")
    except ImportError:
        return _parse_minimal_toml(text)
    return cast(dict[str, Any], tomli.loads(text))


def find_pyproject(start_dir: Path | None = None) -> Path | None:
    """Walk upward from start_dir (or cwd) to locate the nearest pyproject.toml."""
    base = (start_dir if start_dir is not None else Path.cwd()).resolve()
    directory = base.parent if base.is_file() else base

    for candidate_dir in (directory, *directory.parents):
        pyproject = candidate_dir / "pyproject.toml"
        if pyproject.is_file():
            return pyproject
    return None


_find_pyproject = find_pyproject


def _coerce_str_tuple(raw: object, field_name: str) -> tuple[str, ...]:
    """Validate and normalize a sequence of strings into a tuple."""
    if isinstance(raw, str) or not isinstance(raw, Sequence):
        raise ValueError(f"Invalid {field_name}: expected a list of strings")
    result: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise ValueError(f"Invalid {field_name}: all entries must be strings")
        result.append(item)
    return tuple(result)


def _coerce_optional_path_str(raw: object, field_name: str) -> str | None:
    """Validate and normalize an optional path string field."""
    if raw is None:
        return None
    if isinstance(raw, Path):
        return str(raw)
    if isinstance(raw, str):
        return raw
    raise ValueError(f"Invalid {field_name}: expected a string path or None")


def load_config(
    pyproject_path: Path | None = None,
    start_dir: Path | None = None,
    overrides: Mapping[str, object] | None = None,
) -> TautologyConfig:
    """Load TautologyConfig from pyproject.toml and apply any non-None CLI overrides."""
    resolved_path = pyproject_path if pyproject_path is not None else find_pyproject(start_dir)

    merged: dict[str, object] = {}
    if resolved_path is not None:
        data = _load_toml_file(resolved_path)
        tool_table = data.get("tool")
        if isinstance(tool_table, Mapping):
            section = tool_table.get("pytest-tautology")
            if isinstance(section, Mapping):
                for key, value in section.items():
                    if isinstance(key, str):
                        merged[key.replace("-", "_")] = value

    if overrides is not None:
        for key, value in overrides.items():
            if value is not None:
                merged[key.replace("-", "_")] = value

    raw_fail_on = merged.get("fail_on", "error")
    if not isinstance(raw_fail_on, str) or raw_fail_on not in _VALID_FAIL_ON_LEVELS:
        valid_levels = ", ".join(sorted(_VALID_FAIL_ON_LEVELS))
        raise ValueError(f"Invalid fail_on value {raw_fail_on!r}. Must be one of: {valid_levels}")
    fail_on = cast(FailOnLevel, raw_fail_on)

    raw_max_mocks = merged.get("max_mocks", 3)
    if isinstance(raw_max_mocks, bool) or not isinstance(raw_max_mocks, int) or raw_max_mocks < 0:
        raise ValueError(
            f"Invalid max_mocks value {raw_max_mocks!r}. Must be a non-negative integer"
        )

    raw_select = merged.get("select")
    select = parse_rule_list(cast(str | Sequence[str] | None, raw_select))

    raw_ignore = merged.get("ignore")
    ignore = parse_rule_list(cast(str | Sequence[str] | None, raw_ignore)) or ()

    raw_prefixes = merged.get("assertion_helper_prefixes", _DEFAULT_ASSERTION_HELPER_PREFIXES)
    assertion_helper_prefixes = _coerce_str_tuple(raw_prefixes, "assertion_helper_prefixes")

    raw_exclude = merged.get("exclude", ())
    exclude = _coerce_str_tuple(raw_exclude, "exclude")

    raw_diff = merged.get("diff", False)
    if not isinstance(raw_diff, bool):
        raise ValueError(f"Invalid diff value {raw_diff!r}. Must be a boolean")

    raw_base = merged.get("base", "origin/main")
    if not isinstance(raw_base, str) or not raw_base.strip():
        raise ValueError(f"Invalid base value {raw_base!r}. Must be a non-empty string")
    if raw_base.strip().startswith("-"):
        raise ValueError(f"Invalid base value {raw_base!r}. Git base ref must not start with '-'")

    json_path = _coerce_optional_path_str(merged.get("json_path"), "json_path")
    sarif_path = _coerce_optional_path_str(merged.get("sarif_path"), "sarif_path")

    return TautologyConfig(
        fail_on=fail_on,
        max_mocks=raw_max_mocks,
        select=select,
        ignore=ignore,
        assertion_helper_prefixes=assertion_helper_prefixes,
        exclude=exclude,
        diff=raw_diff,
        base=raw_base,
        json_path=json_path,
        sarif_path=sarif_path,
    )


__all__ = [
    "KNOWN_RULE_IDS",
    "TautologyConfig",
    "find_pyproject",
    "load_config",
    "parse_rule_list",
]
