"""Token-optimized JSON reporter for automated coding-agent remediation loops."""

from __future__ import annotations

import json
from pathlib import Path

from pytest_tautology.core.engine import AuditResult


def build_agent_json_payload(result: AuditResult) -> dict[str, object]:
    """Build the token-optimized agent JSON payload for an `AuditResult`."""
    findings: list[dict[str, object]] = [
        {
            "rule_id": finding.rule_id,
            "severity": finding.severity,
            "file": finding.file_path,
            "line": finding.line,
            "test": finding.test_name,
            "message": finding.message,
            "remediation_hint": finding.remediation_hint,
        }
        for finding in result.findings
    ]
    return {
        "integrity_score": result.integrity_score,
        "files_scanned": result.files_scanned,
        "findings": findings,
    }


def write_agent_json(result: AuditResult, output_path: str | Path) -> Path:
    """Serialize an `AuditResult` to UTF-8 JSON, creating parent directories if needed."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = build_agent_json_payload(result)
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    path.write_text(serialized, encoding="utf-8")
    return path


__all__ = [
    "build_agent_json_payload",
    "write_agent_json",
]
