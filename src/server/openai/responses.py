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


def response(payload, text, *, response_id=None, message_id=None, created_at=None):
    response_id = response_id or make_id("resp")
    message_id = message_id or make_id("msg")
    created_at = created_at if created_at is not None else int(time.time())
    input_tokens = estimate_payload_tokens(payload)
    output_tokens = estimate_text_tokens(text)
    return {
        "id": response_id,
        "object": "response",
        "created_at": created_at,
        "status": "completed",
        "model": payload.get("model", "fake-model"),
        "output": [
            {
                "id": message_id,
                "type": "message",
                "status": "completed",
                "role": "assistant",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            }
        ],
        "usage": {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        },
    }


def stream_events(payload, text, *, full_response=None):
    full = full_response or response(payload, text)
    item = full["output"][0]
    part = item["content"][0]
    started = {
        **full,
        "status": "in_progress",
        "output": [],
        "usage": None,
    }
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
