import json
import time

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
                if isinstance(part, dict) and part.get("text"):
                    texts.append(part["text"])
    return "\n".join(texts)


def _forced_tool_call(payload, text):
    try:
        parsed = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        parsed = None
    if isinstance(parsed, dict) and isinstance(parsed.get("__fakellm_tool_call__"), dict):
        spec = parsed["__fakellm_tool_call__"]
        args = spec.get("arguments") if isinstance(spec.get("arguments"), dict) else {}
        return {
            "id": make_id("call"),
            "type": "function",
            "function": {
                "name": str(spec.get("name") or "tool"),
                "arguments": json.dumps(args, ensure_ascii=False),
            },
        }
    tool_choice = payload.get("tool_choice")
    tools = payload.get("tools") or []
    chosen_name = None
    if isinstance(tool_choice, dict) and tool_choice.get("type") == "function":
        chosen_name = (tool_choice.get("function") or {}).get("name")
    if not chosen_name:
        return None
    matched = any(
        isinstance(t, dict) and (t.get("function") or {}).get("name") == chosen_name
        for t in tools
    )
    if not matched or not isinstance(parsed, dict):
        return None
    return {
        "id": make_id("call"),
        "type": "function",
        "function": {
            "name": chosen_name,
            "arguments": json.dumps(parsed, ensure_ascii=False),
        },
    }


def response(payload, text, *, completion_id=None, created=None):
    completion_id = completion_id or make_id("chatcmpl")
    created = created if created is not None else int(time.time())
    prompt_tokens = estimate_payload_tokens(payload)
    completion_tokens = estimate_text_tokens(text)
    tool_call = _forced_tool_call(payload, text)
    if tool_call:
        message = {"role": "assistant", "content": None, "tool_calls": [tool_call]}
        finish_reason = "tool_calls"
    else:
        message = {"role": "assistant", "content": text}
        finish_reason = "stop"
    return {
        "id": completion_id,
        "object": "chat.completion",
        "created": created,
        "model": payload.get("model", "fake-model"),
        "system_fingerprint": "fp_fakellm_v1",
        "choices": [
            {
                "index": 0,
                "message": message,
                "logprobs": None,
                "finish_reason": finish_reason,
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


def stream_events(payload, text, *, full_response=None):
    full = full_response or response(payload, text)
    completion_id = full["id"]
    created = full["created"]
    model = full["model"]
    choice = full["choices"][0]
    message = choice["message"]
    finish_reason = choice["finish_reason"]
    events = [
        (
            None,
            {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model,
                "system_fingerprint": "fp_fakellm_v1",
                "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}],
            },
        )
    ]
    if message.get("tool_calls"):
        tc = message["tool_calls"][0]
        args_str = tc["function"]["arguments"]
        chunks = split_stream_chunks(args_str)
        for idx, chunk in enumerate(chunks):
            fn_delta = {"arguments": chunk}
            if idx == 0:
                fn_delta["name"] = tc["function"]["name"]
            tc_delta = {"index": 0, "function": fn_delta}
            if idx == 0:
                tc_delta["id"] = tc["id"]
                tc_delta["type"] = "function"
            events.append(
                (
                    None,
                    {
                        "id": completion_id,
                        "object": "chat.completion.chunk",
                        "created": created,
                        "model": model,
                        "system_fingerprint": "fp_fakellm_v1",
                        "choices": [{"index": 0, "delta": {"tool_calls": [tc_delta]}, "finish_reason": None}],
                    },
                )
            )
    else:
        for chunk in split_stream_chunks(text):
            events.append(
                (
                    None,
                    {
                        "id": completion_id,
                        "object": "chat.completion.chunk",
                        "created": created,
                        "model": model,
                        "system_fingerprint": "fp_fakellm_v1",
                        "choices": [{"index": 0, "delta": {"content": chunk}, "finish_reason": None}],
                    },
                )
            )
    events.append(
        (
            None,
            {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model,
                "system_fingerprint": "fp_fakellm_v1",
                "choices": [{"index": 0, "delta": {}, "finish_reason": finish_reason}],
            },
        )
    )
    if (payload.get("stream_options") or {}).get("include_usage"):
        events.append(
            (
                None,
                {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": model,
                    "system_fingerprint": "fp_fakellm_v1",
                    "choices": [],
                    "usage": full["usage"],
                },
            )
        )
    return events
