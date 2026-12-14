import json

from src.server.protocol import (
    estimate_payload_tokens,
    estimate_text_tokens,
    make_id,
    split_stream_chunks,
)


def extract_message(payload):
    messages = payload.get("messages") or []
    texts = []
    for message in messages:
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str):
            texts.append(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict):
                    text = part.get("text")
                    if text:
                        texts.append(text)
    return "\n".join(texts)


def count_tokens(payload):
    return {"input_tokens": estimate_payload_tokens(payload)}


def response(payload, text, *, message_id=None, tool_use_id=None):
    message_id = message_id or make_id("msg")
    input_tokens = estimate_payload_tokens(payload)
    output_tokens = estimate_text_tokens(text)
    usage = {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0,
    }
    tool_choice = payload.get("tool_choice") or {}
    tools = payload.get("tools") or []
    chosen = tool_choice.get("name") if tool_choice.get("type") == "tool" else None
    try:
        parsed = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        parsed = None
    if isinstance(parsed, dict) and isinstance(parsed.get("__fakellm_tool_call__"), dict):
        spec = parsed["__fakellm_tool_call__"]
        chosen = str(spec.get("name") or "tool")
        tool_input = spec.get("arguments") if isinstance(spec.get("arguments"), dict) else {}
        return {
            "id": message_id,
            "type": "message",
            "role": "assistant",
            "model": payload.get("model", "fake-model"),
            "content": [
                {
                    "type": "tool_use",
                    "id": tool_use_id or make_id("toolu"),
                    "name": chosen,
                    "input": tool_input,
                }
            ],
            "stop_reason": "tool_use",
            "stop_sequence": None,
            "usage": usage,
        }
    if chosen and any(tool.get("name") == chosen for tool in tools):
        if isinstance(parsed, dict):
            return {
                "id": message_id,
                "type": "message",
                "role": "assistant",
                "model": payload.get("model", "fake-model"),
                "content": [
                    {
                        "type": "tool_use",
                        "id": tool_use_id or make_id("toolu"),
                        "name": chosen,
                        "input": parsed,
                    }
                ],
                "stop_reason": "tool_use",
                "stop_sequence": None,
                "usage": usage,
            }
    return {
        "id": message_id,
        "type": "message",
        "role": "assistant",
        "model": payload.get("model", "fake-model"),
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": usage,
    }


def stream_events(payload, text, *, full_response=None):
    full = full_response or response(payload, text)
    block = full["content"][0]
    initial_message = {
        **full,
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {**full["usage"], "output_tokens": 0},
    }
    events = [
        ("message_start", {"type": "message_start", "message": initial_message}),
        ("ping", {"type": "ping"}),
    ]
    if block["type"] == "tool_use":
        events.append(
            (
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {
                        "type": "tool_use",
                        "id": block["id"],
                        "name": block["name"],
                        "input": {},
                    },
                },
            )
        )
        partial_json = json.dumps(block["input"], ensure_ascii=False)
        for chunk in split_stream_chunks(partial_json):
            events.append(
                (
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {"type": "input_json_delta", "partial_json": chunk},
                    },
                )
            )
    else:
        events.append(
            (
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                },
            )
        )
        for chunk in split_stream_chunks(block.get("text", "")):
            events.append(
                (
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {"type": "text_delta", "text": chunk},
                    },
                )
            )
    events.extend(
        [
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            (
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {
                        "stop_reason": full["stop_reason"],
                        "stop_sequence": full["stop_sequence"],
                    },
                    "usage": {"output_tokens": full["usage"]["output_tokens"]},
                },
            ),
            ("message_stop", {"type": "message_stop"}),
        ]
    )
    return events
