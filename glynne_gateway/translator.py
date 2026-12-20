"""Bidirectional protocol translator between Anthropic Messages API and OpenAI Chat Completions."""

from __future__ import annotations

import json
import re
import uuid
from typing import Any, AsyncIterator, Dict, List, Optional

_BILLING_HEADER_RE = re.compile(r"^x-anthropic-billing-header:[^\n]*(?:\r?\n)?", re.IGNORECASE)

_FINISH_REASON_MAP = {
    "stop": "end_turn",
    "length": "max_tokens",
    "tool_calls": "tool_use",
    "content_filter": "end_turn",
}

# Cache Gemini 3.x tool_call extra_content (thought_signature) by tool_call id
_TOOL_EXTRA_CONTENT: Dict[str, Dict[str, Any]] = {}


def _strip_billing_header(text: str) -> str:
    return _BILLING_HEADER_RE.sub("", text).strip()


def _extract_text_blocks(content: Any) -> str:
    if isinstance(content, str):
        return _strip_billing_header(content)
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(_strip_billing_header(str(item.get("text", ""))))
            elif isinstance(item, str):
                parts.append(_strip_billing_header(item))
        return "\n".join(p for p in parts if p)
    return ""


def _normalize_schema(schema: Any) -> Dict[str, Any]:
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}
    normalized = {k: v for k, v in schema.items() if k != "$schema"}
    if normalized.get("type") == "object" and "properties" not in normalized:
        normalized["properties"] = {}
    return normalized


def _format_sse(event_name: str, data: Dict[str, Any]) -> bytes:
    return f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8")


def anthropic_to_openai(body: Dict[str, Any], max_output_tokens_cap: int = 8192) -> Dict[str, Any]:
    """Convert an Anthropic /v1/messages request body into OpenAI /v1/chat/completions format."""
    messages: List[Dict[str, Any]] = []

    system_text = _extract_text_blocks(body.get("system"))
    if system_text:
        messages.append({"role": "system", "content": system_text})

    for msg in body.get("messages", []):
        role = msg.get("role", "user")
        content = msg.get("content")

        if isinstance(content, str):
            messages.append({"role": role, "content": content})
            continue

        if not isinstance(content, list):
            messages.append({"role": role, "content": ""})
            continue

        if role == "user":
            text_parts: List[Dict[str, Any]] = []
            for block in content:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                if btype == "tool_result":
                    raw_res = block.get("content", "")
                    if isinstance(raw_res, list):
                        res_text = _extract_text_blocks(raw_res) or "(empty)"
                    elif isinstance(raw_res, str):
                        res_text = raw_res or "(empty)"
                    else:
                        res_text = json.dumps(raw_res, ensure_ascii=False)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": block.get("tool_use_id", ""),
                            "content": res_text,
                        }
                    )
                elif btype == "text":
                    text_parts.append({"type": "text", "text": block.get("text", "")})
                elif btype == "image":
                    source = block.get("source", {})
                    if source.get("type") == "base64":
                        media_type = source.get("media_type", "image/png")
                        data = source.get("data", "")
                        text_parts.append(
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:{media_type};base64,{data}"},
                            }
                        )
            if text_parts:
                if len(text_parts) == 1 and text_parts[0]["type"] == "text":
                    messages.append({"role": "user", "content": text_parts[0]["text"]})
                else:
                    messages.append({"role": "user", "content": text_parts})

        elif role == "assistant":
            text_chunks: List[str] = []
            tool_calls: List[Dict[str, Any]] = []
            for block in content:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                if btype == "text":
                    text_chunks.append(block.get("text", ""))
                elif btype == "tool_use":
                    tool_calls.append(
                        {
                            "id": block.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                            "type": "function",
                            "function": {
                                "name": block.get("name", ""),
                                "arguments": json.dumps(block.get("input", {}), ensure_ascii=False),
                            },
                        }
                    )
            assistant_msg: Dict[str, Any] = {
                "role": "assistant",
                "content": "\n".join(text_chunks) if text_chunks else (None if tool_calls else ""),
            }
            if tool_calls:
                assistant_msg["tool_calls"] = tool_calls
            messages.append(assistant_msg)

    out: Dict[str, Any] = {
        "model": body.get("model", "auto"),
        "messages": messages,
        "stream": bool(body.get("stream", False)),
    }

    if body.get("max_tokens") is not None:
        out["max_tokens"] = min(int(body["max_tokens"]), max_output_tokens_cap)
    if body.get("temperature") is not None:
        out["temperature"] = body["temperature"]
    if body.get("top_p") is not None:
        out["top_p"] = body["top_p"]
    if body.get("stop_sequences"):
        out["stop"] = body["stop_sequences"]

    if isinstance(body.get("tools"), list) and body["tools"]:
        openai_tools = []
        for tool in body["tools"]:
            if not isinstance(tool, dict) or not tool.get("name"):
                continue
            openai_tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": tool["name"],
                        "description": tool.get("description", ""),
                        "parameters": _normalize_schema(tool.get("input_schema")),
                    },
                }
            )
        if openai_tools:
            out["tools"] = openai_tools

    tool_choice = body.get("tool_choice")
    if isinstance(tool_choice, dict):
        tc_type = tool_choice.get("type")
        if tc_type == "auto":
            out["tool_choice"] = "auto"
        elif tc_type == "any":
            out["tool_choice"] = "required"
        elif tc_type == "tool" and tool_choice.get("name"):
            out["tool_choice"] = {
                "type": "function",
                "function": {"name": tool_choice["name"]},
            }

    return out


def openai_to_anthropic(resp: Dict[str, Any], requested_model: str) -> Dict[str, Any]:
    """Convert a non-streaming OpenAI chat completion response into Anthropic Messages format."""
    choices = resp.get("choices") or []
    choice = choices[0] if choices else {}
    message = choice.get("message") or {}
    finish_reason = choice.get("finish_reason") or "stop"

    content_blocks: List[Dict[str, Any]] = []
    text = message.get("content")
    if isinstance(text, str) and text:
        content_blocks.append({"type": "text", "text": text})

    for tc in message.get("tool_calls") or []:
        tc_id = tc.get("id") or f"toolu_{uuid.uuid4().hex[:12]}"
        if isinstance(tc.get("extra_content"), dict):
            _TOOL_EXTRA_CONTENT[tc_id] = tc["extra_content"]
        fn = tc.get("function") or {}
        raw_args = fn.get("arguments", "{}")
        try:
            parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
        except json.JSONDecodeError:
            parsed_args = {"_raw": raw_args}
        content_blocks.append(
            {
                "type": "tool_use",
                "id": tc_id,
                "name": fn.get("name", ""),
                "input": parsed_args,
            }
        )

    if not content_blocks:
        content_blocks.append({"type": "text", "text": ""})

    usage = resp.get("usage") or {}
    return {
        "id": resp.get("id") or f"msg_{uuid.uuid4().hex[:16]}",
        "type": "message",
        "role": "assistant",
        "model": requested_model or resp.get("model", "glynne-gateway"),
        "content": content_blocks,
        "stop_reason": _FINISH_REASON_MAP.get(finish_reason, "end_turn"),
        "stop_sequence": None,
        "usage": {
            "input_tokens": int(usage.get("prompt_tokens", 0)),
            "output_tokens": int(usage.get("completion_tokens", 0)),
        },
    }


async def openai_sse_to_anthropic_sse(
    openai_stream: AsyncIterator[bytes], requested_model: str
) -> AsyncIterator[bytes]:
    """Translate an OpenAI SSE byte stream into Anthropic Messages SSE events."""
    msg_id = f"msg_{uuid.uuid4().hex[:16]}"
    yield _format_sse(
        "message_start",
        {
            "type": "message_start",
            "message": {
                "id": msg_id,
                "type": "message",
                "role": "assistant",
                "model": requested_model or "glynne-gateway",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 0, "output_tokens": 0},
            },
        },
    )

    next_block_index = 0
    text_block_index: Optional[int] = None
    tool_block_indices: Dict[int, int] = {}
    stop_reason = "end_turn"
    input_tokens = 0
    output_tokens = 0
    buffer = ""

    async for raw_chunk in openai_stream:
        buffer += raw_chunk.decode("utf-8", errors="replace")
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            line = line.strip()
            if not line or not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if data_str == "[DONE]":
                continue

            try:
                chunk = json.loads(data_str)
            except json.JSONDecodeError:
                continue

            usage = chunk.get("usage")
            if isinstance(usage, dict):
                input_tokens = int(usage.get("prompt_tokens", input_tokens))
                output_tokens = int(usage.get("completion_tokens", output_tokens))

            choices = chunk.get("choices") or []
            if not choices:
                continue
            choice = choices[0]
            delta = choice.get("delta") or {}

            if choice.get("finish_reason"):
                stop_reason = _FINISH_REASON_MAP.get(choice["finish_reason"], "end_turn")

            text_delta = delta.get("content")
            if isinstance(text_delta, str) and text_delta:
                if text_block_index is None:
                    text_block_index = next_block_index
                    next_block_index += 1
                    yield _format_sse(
                        "content_block_start",
                        {
                            "type": "content_block_start",
                            "index": text_block_index,
                            "content_block": {"type": "text", "text": ""},
                        },
                    )
                yield _format_sse(
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": text_block_index,
                        "delta": {"type": "text_delta", "text": text_delta},
                    },
                )

            for tc in delta.get("tool_calls") or []:
                tc_idx = int(tc.get("index", 0))
                if tc_idx not in tool_block_indices:
                    if text_block_index is not None:
                        yield _format_sse(
                            "content_block_stop",
                            {"type": "content_block_stop", "index": text_block_index},
                        )
                        text_block_index = None

                    block_idx = next_block_index
                    next_block_index += 1
                    tool_block_indices[tc_idx] = block_idx
                    fn = tc.get("function") or {}
                    tc_id = tc.get("id") or f"toolu_{uuid.uuid4().hex[:12]}"
                    if isinstance(tc.get("extra_content"), dict):
                        _TOOL_EXTRA_CONTENT[tc_id] = tc["extra_content"]
                    yield _format_sse(
                        "content_block_start",
                        {
                            "type": "content_block_start",
                            "index": block_idx,
                            "content_block": {
                                "type": "tool_use",
                                "id": tc_id,
                                "name": fn.get("name", ""),
                                "input": {},
                            },
                        },
                    )

                block_idx = tool_block_indices[tc_idx]
                args_delta = (tc.get("function") or {}).get("arguments")
                if isinstance(args_delta, str) and args_delta:
                    yield _format_sse(
                        "content_block_delta",
                        {
                            "type": "content_block_delta",
                            "index": block_idx,
                            "delta": {"type": "input_json_delta", "partial_json": args_delta},
                        },
                    )

    if text_block_index is not None:
        yield _format_sse(
            "content_block_stop",
            {"type": "content_block_stop", "index": text_block_index},
        )
    for block_idx in tool_block_indices.values():
        yield _format_sse(
            "content_block_stop",
            {"type": "content_block_stop", "index": block_idx},
        )

    yield _format_sse(
        "message_delta",
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
            "usage": {"output_tokens": output_tokens},
        },
    )
    yield _format_sse("message_stop", {"type": "message_stop"})
