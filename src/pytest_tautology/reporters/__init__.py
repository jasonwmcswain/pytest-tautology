"""Output reporters (terminal, agent-ready JSON, and SARIF 2.1.0) for pytest-tautology."""

from __future__ import annotations

from pytest_tautology.reporters.json_agent import build_agent_json_payload, write_agent_json
from pytest_tautology.reporters.sarif import build_sarif_payload, write_sarif
from pytest_tautology.reporters.terminal import format_terminal_report

__all__ = [
    "build_agent_json_payload",
    "build_sarif_payload",
    "format_terminal_report",
    "write_agent_json",
    "write_sarif",
]
