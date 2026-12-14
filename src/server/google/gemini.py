"""Google Gemini API protocol support (generateContent & streamGenerateContent)."""

import json

from src.server.protocol import (
    estimate_payload_tokens,
    estimate_text_tokens,
    make_id,
    split_stream_chunks,
)


def extract_message(payload):
    if not isinstance(payload, dict):
        return ""
    texts = []
    for item in payload.get("contents") or []:
        if not isinstance(item, dict):
            continue
        for part in item.get("parts") or []:
            if isinstance(part, dict) and part.get("text"):
                texts.append(str(part["text"]))
    return "\n".join(texts)


def _parse_tool_directive(text):
    try:
        parsed = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return None
    if isinstance(parsed, dict) and isinstance(parsed.get("__fakellm_tool_call__"), dict):
        spec = parsed["__fakellm_tool_call__"]
        args = spec.get("arguments") if isinstance(spec.get("arguments"), dict) else {}
        return {"name": str(spec.get("name") or "tool"), "args": args}
    return None


def response(payload, text, *, model="gemini-2.5-pro", response_id=None):
    response_id = response_id or make_id("gem")
    prompt_tokens = estimate_payload_tokens(payload)
    completion_tokens = estimate_text_tokens(text)
    tool_spec = _parse_tool_directive(text)
    if tool_spec:
        part = {
            "functionCall": {
                "name": tool_spec["name"],
                "args": tool_spec["args"],
            }
        }
    else:
        part = {"text": text}
    return {
        "responseId": response_id,
        "modelVersion": model,
        "candidates": [
            {
                "content": {
                    "role": "model",
                    "parts": [part],
                },
                "finishReason": "STOP",
                "index": 0,
            }
        ],
        "usageMetadata": {
            "promptTokenCount": prompt_tokens,
            "candidatesTokenCount": completion_tokens,
            "totalTokenCount": prompt_tokens + completion_tokens,
        },
    }


def stream_events(payload, text, *, model="gemini-2.5-pro", full_response=None):
    full = full_response or response(payload, text, model=model)
    first_part = full["candidates"][0]["content"]["parts"][0]
    if "functionCall" in first_part:
        return [(None, full)]
    chunks = split_stream_chunks(text)
    events = []
    for idx, chunk in enumerate(chunks):
        is_last = idx == len(chunks) - 1
        item = {
            "responseId": full["responseId"],
            "modelVersion": model,
            "candidates": [
                {
                    "content": {"role": "model", "parts": [{"text": chunk}]},
                    "finishReason": "STOP" if is_last else None,
                    "index": 0,
                }
            ],
        }
        if is_last:
            item["usageMetadata"] = full["usageMetadata"]
        events.append((None, item))
    return events
