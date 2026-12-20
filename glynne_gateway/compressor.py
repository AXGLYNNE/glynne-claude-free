"""Context, tool-schema, and history compression for free-tier TPM protection."""

from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List

_ERROR_LINE_RE = re.compile(
    r"(error|exception|traceback|failed|fatal|panic|ts\d{4}|enoent|eacces)",
    re.IGNORECASE,
)

_CODE_MODE_DIRECTIVE = (
    "\n[Token-Efficiency Mode]: Be concise. Use targeted edits instead of rewriting whole files. "
    "Avoid verbose prose or repeating file contents already shown."
)


def compress_text(text: str, max_chars: int) -> str:
    """Trim oversized text while keeping head, tail, and diagnostic error lines."""
    if not text or len(text) <= max_chars or max_chars < 400:
        return text

    lines = text.splitlines()
    if len(lines) <= 12:
        half = max_chars // 2 - 40
        return f"{text[:half]}\n\n...[truncated {len(text) - max_chars} chars]...\n\n{text[-half:]}"

    head_budget = int(max_chars * 0.35)
    tail_budget = int(max_chars * 0.35)
    diag_budget = max_chars - head_budget - tail_budget - 120

    head: List[str] = []
    used = 0
    for line in lines:
        if used + len(line) + 1 > head_budget:
            break
        head.append(line)
        used += len(line) + 1

    tail: List[str] = []
    used = 0
    for line in reversed(lines[len(head) :]):
        if used + len(line) + 1 > tail_budget:
            break
        tail.append(line)
        used += len(line) + 1
    tail.reverse()

    middle = lines[len(head) : len(lines) - len(tail)]
    diag: List[str] = []
    used = 0
    for line in middle:
        if _ERROR_LINE_RE.search(line):
            if used + len(line) + 1 > diag_budget:
                break
            diag.append(line)
            used += len(line) + 1

    parts = ["\n".join(head)]
    omitted = len(middle) - len(diag)
    if diag:
        parts.append(f"...[{omitted} lines omitted; preserved diagnostics]...\n" + "\n".join(diag))
    elif omitted > 0:
        parts.append(f"...[{omitted} lines omitted]...")
    parts.append("\n".join(tail))
    return "\n".join(parts)


def _compact_schema(schema: Any, max_prop_desc: int = 60) -> Any:
    if not isinstance(schema, dict):
        return schema
    out: Dict[str, Any] = {}
    for k, v in schema.items():
        if k == "description" and isinstance(v, str) and len(v) > max_prop_desc:
            out[k] = v[:max_prop_desc].rsplit(" ", 1)[0] + "..."
        elif k == "properties" and isinstance(v, dict):
            out[k] = {pk: _compact_schema(pv, max_prop_desc) for pk, pv in v.items()}
        elif k == "items" and isinstance(v, dict):
            out[k] = _compact_schema(v, max_prop_desc)
        else:
            out[k] = v
    return out


def compact_openai_payload_with_stats(
    body: Dict[str, Any],
    max_tool_output_chars: int = 6000,
    max_system_chars: int = 2800,
    max_tool_desc_chars: int = 120,
) -> tuple[Dict[str, Any], int]:
    """Compact payload and return (compacted_body, estimated_tokens_saved)."""
    import json

    before_chars = len(json.dumps(body, ensure_ascii=False))
    compacted = compact_openai_payload(
        body,
        max_tool_output_chars=max_tool_output_chars,
        max_system_chars=max_system_chars,
        max_tool_desc_chars=max_tool_desc_chars,
    )
    after_chars = len(json.dumps(compacted, ensure_ascii=False))
    saved_tokens = max(0, (before_chars - after_chars) // 4)
    return compacted, saved_tokens


def _dedup_and_compact_history(
    messages: List[Dict[str, Any]],
    max_tool_output_chars: int,
    recent_turns_window: int = 6,
) -> List[Dict[str, Any]]:
    """Deduplicate identical old tool outputs and compact stale turns outside the recent window."""
    total = len(messages)
    cutoff = max(0, total - recent_turns_window)

    # Track last occurrence of large tool outputs by content hash so duplicates are collapsed
    last_seen_hash: Dict[str, int] = {}
    for idx, msg in enumerate(messages):
        if msg.get("role") == "tool" and isinstance(msg.get("content"), str):
            content = msg["content"]
            if len(content) > 400:
                digest = hashlib.sha256(content.encode("utf-8", errors="ignore")).hexdigest()[:16]
                last_seen_hash[digest] = idx

    result: List[Dict[str, Any]] = []
    for idx, msg in enumerate(messages):
        role = msg.get("role")
        content = msg.get("content")
        if role == "tool" and isinstance(content, str):
            if len(content) > 400:
                digest = hashlib.sha256(content.encode("utf-8", errors="ignore")).hexdigest()[:16]
                if last_seen_hash.get(digest, idx) > idx:
                    msg = {**msg, "content": "[Duplicate tool output omitted; newer copy exists below]"}
                    result.append(msg)
                    continue

            if idx < cutoff and len(content) > 500:
                first_line = content.splitlines()[0][:120] if content.splitlines() else ""
                msg = {
                    **msg,
                    "content": f"[Old tool output compacted ({len(content)} chars): {first_line}...]",
                }
            elif len(content) > max_tool_output_chars:
                msg = {**msg, "content": compress_text(content, max_tool_output_chars)}
        result.append(msg)
    return result


def compact_openai_payload(
    body: Dict[str, Any],
    max_tool_output_chars: int = 6000,
    max_system_chars: int = 2800,
    max_tool_desc_chars: int = 120,
) -> Dict[str, Any]:
    """Shrink system prompts, tool schemas, duplicate outputs, and stale history."""
    out = dict(body)
    messages = out.get("messages")
    if isinstance(messages, list):
        compacted_msgs: List[Dict[str, Any]] = []
        for msg in messages:
            if msg.get("role") == "system" and isinstance(msg.get("content"), str):
                sys_txt = msg["content"]
                if len(sys_txt) > max_system_chars:
                    sys_txt = compress_text(sys_txt, max_system_chars)
                if "[Token-Efficiency Mode]" not in sys_txt:
                    sys_txt = sys_txt + _CODE_MODE_DIRECTIVE
                msg = {**msg, "content": sys_txt}
            compacted_msgs.append(msg)

        out["messages"] = _dedup_and_compact_history(
            compacted_msgs, max_tool_output_chars=max_tool_output_chars
        )

    tools = out.get("tools")
    if isinstance(tools, list):
        compacted_tools: List[Dict[str, Any]] = []
        for tool in tools:
            if not isinstance(tool, dict) or tool.get("type") != "function":
                compacted_tools.append(tool)
                continue
            fn = dict(tool.get("function") or {})
            desc = fn.get("description")
            if isinstance(desc, str) and len(desc) > max_tool_desc_chars:
                first_sentence = desc.split("\n", 1)[0].strip()
                if len(first_sentence) > max_tool_desc_chars:
                    first_sentence = first_sentence[:max_tool_desc_chars].rsplit(" ", 1)[0] + "..."
                fn["description"] = first_sentence
            if "parameters" in fn:
                fn["parameters"] = _compact_schema(fn["parameters"])
            compacted_tools.append({**tool, "function": fn})
        out["tools"] = compacted_tools

    return out


def compact_openai_payload_with_stats(
    body: Dict[str, Any],
    max_tool_output_chars: int = 6000,
    max_system_chars: int = 2800,
    max_tool_desc_chars: int = 120,
) -> tuple[Dict[str, Any], int]:
    """Compact payload and return (compacted_body, estimated_tokens_saved)."""
    import json

    before_chars = len(json.dumps(body, ensure_ascii=False))
    compacted = compact_openai_payload(
        body,
        max_tool_output_chars=max_tool_output_chars,
        max_system_chars=max_system_chars,
        max_tool_desc_chars=max_tool_desc_chars,
    )
    after_chars = len(json.dumps(compacted, ensure_ascii=False))
    saved_tokens = max(0, (before_chars - after_chars) // 4)
    return compacted, saved_tokens


def compress_openai_messages(
    messages: List[Dict[str, Any]], max_tool_output_chars: int
) -> List[Dict[str, Any]]:
    """Compress oversized tool results in OpenAI-format messages without mutating input."""
    return _dedup_and_compact_history(messages, max_tool_output_chars=max_tool_output_chars)
