"""SARIF 2.1.0 reporter for GitHub Code Scanning and CI quality gates."""

from __future__ import annotations

import json
from pathlib import Path

from pytest_tautology import __version__
from pytest_tautology.core.engine import AuditResult
from pytest_tautology.core.protocol import Severity
from pytest_tautology.rules import RULE_METADATA

SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
SARIF_VERSION = "2.1.0"
TOOL_NAME = "pytest-tautology"
TOOL_INFORMATION_URI = "https://github.com/jasonwmcswain/pytest-tautology"

_SARIF_LEVEL_MAP: dict[Severity, str] = {
    "error": "error",
    "warning": "warning",
    "info": "note",
}


def _normalize_sarif_uri(file_path: str, base_dir: Path | None = None) -> str:
    """Normalize a file path to a forward-slash SARIF URI, relativizing inside `base_dir`."""
    if base_dir is not None:
        candidate = Path(file_path)
        if candidate.is_absolute():
            try:
                rel = candidate.resolve().relative_to(base_dir.resolve())
            except ValueError:
                pass
            else:
                return rel.as_posix().lstrip("/")
    return file_path.replace("\\", "/")


def _build_rule_descriptors(result: AuditResult) -> list[dict[str, object]]:
    """Build SARIF driver rule descriptors for all built-in and custom rules."""
    rules: list[dict[str, object]] = []
    seen_ids: set[str] = set()

    for rule_id, (name, default_severity, description) in RULE_METADATA.items():
        seen_ids.add(rule_id)
        rules.append(
            {
                "id": rule_id,
                "name": name,
                "shortDescription": {"text": description},
                "defaultConfiguration": {
                    "level": _SARIF_LEVEL_MAP[default_severity],
                },
            }
        )

    for finding in result.findings:
        if finding.rule_id in seen_ids:
            continue
        seen_ids.add(finding.rule_id)
        rules.append(
            {
                "id": finding.rule_id,
                "name": finding.rule_id,
                "shortDescription": {"text": f"Custom rule {finding.rule_id}."},
                "defaultConfiguration": {
                    "level": _SARIF_LEVEL_MAP[finding.severity],
                },
            }
        )

    return rules


def build_sarif_payload(
    result: AuditResult,
    base_dir: Path | None = None,
) -> dict[str, object]:
    """Build a SARIF 2.1.0 payload from an `AuditResult`."""
    sarif_results: list[dict[str, object]] = [
        {
            "ruleId": finding.rule_id,
            "level": _SARIF_LEVEL_MAP[finding.severity],
            "message": {"text": finding.message},
            "locations": [
                {
                    "physicalLocation": {
                        "artifactLocation": {
                            "uri": _normalize_sarif_uri(finding.file_path, base_dir=base_dir),
                        },
                        "region": {
                            "startLine": max(1, finding.line),
                        },
                    }
                }
            ],
            "properties": {
                "test": finding.test_name,
                "remediation_hint": finding.remediation_hint,
            },
        }
        for finding in result.findings
    ]

    return {
        "$schema": SARIF_SCHEMA,
        "version": SARIF_VERSION,
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": TOOL_NAME,
                        "version": __version__,
                        "informationUri": TOOL_INFORMATION_URI,
                        "rules": _build_rule_descriptors(result),
                    }
                },
                "results": sarif_results,
            }
        ],
    }


def write_sarif(
    result: AuditResult,
    output_path: str | Path,
    base_dir: Path | None = None,
) -> Path:
    """Serialize an `AuditResult` to UTF-8 SARIF 2.1.0 JSON, creating parent directories."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = build_sarif_payload(result, base_dir=base_dir)
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    path.write_text(serialized, encoding="utf-8")
    return path


__all__ = [
    "SARIF_SCHEMA",
    "SARIF_VERSION",
    "TOOL_INFORMATION_URI",
    "TOOL_NAME",
    "build_sarif_payload",
    "write_sarif",
]
