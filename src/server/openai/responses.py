import json
import time

from src.server.protocol import (
    estimate_payload_tokens,
    estimate_text_tokens,
    make_id,
    split_stream_chunks,
)


def extract_message(payload):
    value = payload.get("input", "")
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = []
        for item in value:
            content = item.get("content") if isinstance(item, dict) else None
            if isinstance(content, str):
                parts.append(content)
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict):
                        text = part.get("text") or part.get("input_text")
                        if text:
                            parts.append(text)
        return "\n".join(parts)
    return ""


def _parse_tool_directive(text):
    try:
        parsed = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return None
    if isinstance(parsed, dict) and isinstance(parsed.get("__fakellm_tool_call__"), dict):
        spec = parsed["__fakellm_tool_call__"]
        args = spec.get("arguments") if isinstance(spec.get("arguments"), dict) else {}
        return {
            "name": str(spec.get("name") or "tool"),
            "arguments": json.dumps(args, ensure_ascii=False),
        }
    return None


def response(payload, text, *, response_id=None, message_id=None, created_at=None):
    response_id = response_id or make_id("resp")
    message_id = message_id or make_id("msg")
    created_at = created_at if created_at is not None else int(time.time())
    input_tokens = estimate_payload_tokens(payload)
    output_tokens = estimate_text_tokens(text)
    tool_spec = _parse_tool_directive(text)
    if tool_spec:
        output_item = {
            "id": make_id("fc"),
            "type": "function_call",
            "status": "completed",
            "call_id": make_id("call"),
            "name": tool_spec["name"],
            "arguments": tool_spec["arguments"],
        }
    else:
        output_item = {
            "id": message_id,
            "type": "message",
            "status": "completed",
            "role": "assistant",
            "content": [{"type": "output_text", "text": text, "annotations": []}],
        }
    return {
        "id": response_id,
        "object": "response",
        "created_at": created_at,
        "status": "completed",
        "model": payload.get("model", "fake-model"),
        "output": [output_item],
        "usage": {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        },
    }


def stream_events(payload, text, *, full_response=None):
    full = full_response or response(payload, text)
    item = full["output"][0]
    started = {
        **full,
        "status": "in_progress",
        "output": [],
        "usage": None,
    }
    if item.get("type") == "function_call":
        args_str = item.get("arguments", "{}")
        events = [
            ("response.created", {"type": "response.created", "sequence_number": 0, "response": started}),
            ("response.in_progress", {"type": "response.in_progress", "sequence_number": 1, "response": started}),
            (
                "response.output_item.added",
                {
                    "type": "response.output_item.added",
                    "sequence_number": 2,
                    "output_index": 0,
                    "item": {**item, "status": "in_progress", "arguments": ""},
                },
            ),
        ]
        seq = 3
        for chunk in split_stream_chunks(args_str):
            events.append(
                (
                    "response.function_call_arguments.delta",
                    {
                        "type": "response.function_call_arguments.delta",
                        "sequence_number": seq,
                        "item_id": item["id"],
                        "output_index": 0,
                        "delta": chunk,
                    },
                )
            )
            seq += 1
        events.extend(
            [
                (
                    "response.function_call_arguments.done",
                    {
                        "type": "response.function_call_arguments.done",
                        "sequence_number": seq,
                        "item_id": item["id"],
                        "output_index": 0,
                        "arguments": args_str,
                    },
                ),
                (
                    "response.output_item.done",
                    {
                        "type": "response.output_item.done",
                        "sequence_number": seq + 1,
                        "output_index": 0,
                        "item": item,
                    },
                ),
                (
                    "response.completed",
                    {
                        "type": "response.completed",
                        "sequence_number": seq + 2,
                        "response": full,
                    },
                ),
            ]
        )
        return events
    part = item["content"][0]
    events = [
        ("response.created", {"type": "response.created", "sequence_number": 0, "response": started}),
        ("response.in_progress", {"type": "response.in_progress", "sequence_number": 1, "response": started}),
        (
            "response.output_item.added",
            {
                "type": "response.output_item.added",
                "sequence_number": 2,
                "output_index": 0,
                "item": {**item, "status": "in_progress", "content": []},
            },
        ),
        (
            "response.content_part.added",
            {
                "type": "response.content_part.added",
                "sequence_number": 3,
                "item_id": item["id"],
                "output_index": 0,
                "content_index": 0,
                "part": {**part, "text": ""},
            },
        ),
    ]
    seq = 4
    for chunk in split_stream_chunks(text):
        events.append(
            (
                "response.output_text.delta",
                {
                    "type": "response.output_text.delta",
                    "sequence_number": seq,
                    "item_id": item["id"],
                    "output_index": 0,
                    "content_index": 0,
                    "delta": chunk,
                },
            )
        )
        seq += 1
    events.extend(
        [
            (
                "response.output_text.done",
                {
                    "type": "response.output_text.done",
                    "sequence_number": seq,
                    "item_id": item["id"],
                    "output_index": 0,
                    "content_index": 0,
                    "text": text,
                },
            ),
            (
                "response.content_part.done",
                {
                    "type": "response.content_part.done",
                    "sequence_number": seq + 1,
                    "item_id": item["id"],
                    "output_index": 0,
                    "content_index": 0,
                    "part": part,
                },
            ),
            (
                "response.output_item.done",
                {
                    "type": "response.output_item.done",
                    "sequence_number": seq + 2,
                    "output_index": 0,
                    "item": item,
                },
            ),
            (
                "response.completed",
                {
                    "type": "response.completed",
                    "sequence_number": seq + 3,
                    "response": full,
                },
            ),
        ]
    )
    return events
