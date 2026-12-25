"""build_gemini_tools leaves market-only tools out of other markets' schema."""

import sys
from pathlib import Path

from google.genai import types

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from orchestrator import build_gemini_tools  # noqa: E402


def _names(tools):
    return {d.name for tool in tools for d in (tool.function_declarations or [])}


REMOTE = [types.Tool(function_declarations=[
    types.FunctionDeclaration(name="search_properties", parameters_json_schema={"type": "object"}),
    types.FunctionDeclaration(name="record_marketing_consent", parameters_json_schema={"type": "object"}),
])]


def test_consent_tool_only_for_uae_calls():
    assert "record_marketing_consent" in _names(build_gemini_tools(REMOTE, "AE"))
    us = _names(build_gemini_tools(REMOTE, "US"))
    assert "record_marketing_consent" not in us
    assert {"search_properties", "transfer_to_human_agent"} <= us


def test_default_market_is_us():
    assert "record_marketing_consent" not in _names(build_gemini_tools(REMOTE))
