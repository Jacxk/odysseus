"""Tests for Codex client payload and SSE parsing."""
import json

from src.oauth_providers.codex.transport import (
    _extract_delta_from_event,
    _parse_sse_event,
    messages_to_codex_payload,
)


def test_messages_to_codex_payload_maps_system_to_instructions():
    payload = messages_to_codex_payload([
        {"role": "system", "content": "Be helpful"},
        {"role": "user", "content": "Hi"},
    ], "gpt-5.3-codex", stream=True)
    assert payload["instructions"] == "Be helpful"
    assert payload["stream"] is True
    assert payload["store"] is False
    assert payload["model"] == "gpt-5.3-codex"
    assert payload["input"][0]["role"] == "user"
    assert payload["input"][0]["content"][0]["type"] == "input_text"


def test_messages_default_instructions_when_no_system():
    payload = messages_to_codex_payload([
        {"role": "user", "content": "Hi"},
    ], "gpt-5", stream=False)
    assert payload["instructions"]
    assert payload["stream"] is False


def test_parse_sse_event_and_delta():
    line = 'data: {"type":"response.output_text.delta","delta":"Hello"}'
    event = _parse_sse_event(line)
    assert event is not None
    assert _extract_delta_from_event(event) == "Hello"


def test_parse_sse_done_returns_none():
    assert _parse_sse_event("data: [DONE]") is None
