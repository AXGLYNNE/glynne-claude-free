"""Unit tests for the bidirectional Anthropic <-> OpenAI translator and compressor."""

import json

import pytest

from glynne_gateway.compressor import compact_openai_payload, compress_text
from glynne_gateway.translator import (
    anthropic_to_openai,
    openai_sse_to_anthropic_sse,
    openai_to_anthropic,
)


def test_anthropic_to_openai_strips_billing_header_and_maps_tools():
    req = {
        "model": "claude-sonnet-4-5",
        "system": [
            {
                "type": "text",
                "text": "x-anthropic-billing-header: abc-123\nYou are a helpful coder.",
            }
        ],
        "messages": [
            {"role": "user", "content": "List files"},
            {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "Checking..."},
                    {"type": "tool_use", "id": "toolu_1", "name": "ls", "input": {"path": "."}},
                ],
            },
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "toolu_1", "content": "README.md"}
                ],
            },
        ],
        "tools": [
            {
                "name": "ls",
                "description": "List directory",
                "input_schema": {
                    "$schema": "https://json-schema.org/draft/2020-12/schema",
                    "type": "object",
                },
            }
        ],
        "tool_choice": {"type": "any"},
        "max_tokens": 32000,
        "stream": False,
    }

    out = anthropic_to_openai(req)
    assert out["messages"][0] == {"role": "system", "content": "You are a helpful coder."}
    assert out["messages"][2]["tool_calls"][0]["function"]["name"] == "ls"
    assert out["messages"][3] == {"role": "tool", "tool_call_id": "toolu_1", "content": "README.md"}
    assert out["tools"][0]["function"]["parameters"] == {"type": "object", "properties": {}}
    assert out["tool_choice"] == "required"
    assert out["max_tokens"] == 8192


def test_openai_to_anthropic_converts_tool_calls():
    openai_resp = {
        "id": "chatcmpl-123",
        "model": "llama-3.3-70b-versatile",
        "choices": [
            {
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": "Running tool.",
                    "tool_calls": [
                        {
                            "id": "call_abc",
                            "type": "function",
                            "function": {"name": "read_file", "arguments": '{"path":"a.py"}'},
                        }
                    ],
                },
            }
        ],
        "usage": {"prompt_tokens": 40, "completion_tokens": 12},
    }

    anth = openai_to_anthropic(openai_resp, "claude-sonnet-4-5")
    assert anth["stop_reason"] == "tool_use"
    assert anth["content"][0] == {"type": "text", "text": "Running tool."}
    assert anth["content"][1] == {
        "type": "tool_use",
        "id": "call_abc",
        "name": "read_file",
        "input": {"path": "a.py"},
    }
    assert anth["usage"] == {"input_tokens": 40, "output_tokens": 12}


@pytest.mark.asyncio
async def test_openai_sse_to_anthropic_sse_streaming():
    chunks = [
        b'data: {"choices":[{"delta":{"content":"Hola "},"finish_reason":null}]}\n\n',
        b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","function":{"name":"ping","arguments":"{\\"x\\":"}}]},"finish_reason":null}]}\n\n',
        b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"1}"}}]},"finish_reason":"tool_calls"}],"usage":{"prompt_tokens":10,"completion_tokens":5}}\n\n',
        b"data: [DONE]\n\n",
    ]

    async def _gen():
        for c in chunks:
            yield c

    events = []
    async for raw in openai_sse_to_anthropic_sse(_gen(), "claude-sonnet-4-5"):
        events.append(raw.decode("utf-8"))

    joined = "".join(events)
    assert "event: message_start" in joined
    assert '"type": "text_delta", "text": "Hola "' in joined
    assert '"type": "tool_use", "id": "call_1", "name": "ping"' in joined
    assert '"type": "input_json_delta", "partial_json": "{\\"x\\":"' in joined
    assert '"stop_reason": "tool_use"' in joined
    assert "event: message_stop" in joined


def test_compress_text_preserves_error_lines():
    lines = [f"info line {i}" for i in range(200)]
    lines[100] = "FATAL Error: connection refused on port 5432"
    text = "\n".join(lines)
    compressed = compress_text(text, max_chars=700)
    assert len(compressed) < len(text)
    assert "FATAL Error: connection refused on port 5432" in compressed


def test_compact_openai_payload_dedups_and_compacts_old_turns():
    big_file = "line\n" * 200
    payload = {
        "model": "auto",
        "messages": [
            {"role": "system", "content": "You are a coder."},
            {"role": "tool", "tool_call_id": "1", "content": big_file},
            {"role": "assistant", "content": "ok"},
            {"role": "user", "content": "next"},
            {"role": "assistant", "content": "ok2"},
            {"role": "user", "content": "next2"},
            {"role": "assistant", "content": "ok3"},
            {"role": "tool", "tool_call_id": "2", "content": big_file},
            {"role": "user", "content": "edit"},
        ],
    }
    out = compact_openai_payload(payload)
    assert "[Token-Efficiency Mode]" in out["messages"][0]["content"]
    assert "Duplicate tool output omitted" in out["messages"][1]["content"]
    assert out["messages"][7]["content"] == big_file
