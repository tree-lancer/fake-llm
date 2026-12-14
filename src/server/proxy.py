"""Transparent recording proxy engine (MITM pass-through for OpenAI & Anthropic)."""

import json
import os
import urllib.error
import urllib.request

from src.server.protocol import estimate_payload_tokens, estimate_text_tokens, make_id


HOP_BY_HOP_HEADERS = {
    "host",
    "content-length",
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "accept-encoding",
    "x-upstream-url",
    "x-upstream-key",
    "x-reply-strategy",
}


def resolve_upstream(provider, headers=None):
    lower = {(k or "").lower(): v for k, v in (headers or {}).items()}
    explicit_url = lower.get("x-upstream-url")
    explicit_key = lower.get("x-upstream-key")
    if explicit_url:
        return explicit_url.strip(), (explicit_key.strip() if explicit_key else None)

    if provider == "anthropic":
        url = os.environ.get("ANTHROPIC_UPSTREAM_URL") or os.environ.get("UPSTREAM_URL")
        key = os.environ.get("ANTHROPIC_UPSTREAM_KEY") or os.environ.get("UPSTREAM_API_KEY")
    elif provider == "google":
        url = os.environ.get("GEMINI_UPSTREAM_URL") or os.environ.get("UPSTREAM_URL")
        key = os.environ.get("GEMINI_UPSTREAM_KEY") or os.environ.get("UPSTREAM_API_KEY")
    else:
        url = os.environ.get("OPENAI_UPSTREAM_URL") or os.environ.get("UPSTREAM_URL")
        key = os.environ.get("OPENAI_UPSTREAM_KEY") or os.environ.get("UPSTREAM_API_KEY")
    return (url.strip() if url else None), (key.strip() if key else None)


def build_upstream_url(base_url, request_path):
    base = base_url.rstrip("/")
    path = request_path if request_path.startswith("/") else f"/{request_path}"
    if base.endswith("/v1") and path.startswith("/v1/"):
        path = path[3:]
    elif base.endswith("/v1") and path == "/v1":
        path = ""
    return f"{base}{path}"


def build_upstream_headers(headers, provider, upstream_key=None):
    out = {}
    for k, v in (headers or {}).items():
        if k.lower() in HOP_BY_HOP_HEADERS:
            continue
        out[k] = v
    if upstream_key:
        if provider == "anthropic":
            out["x-api-key"] = upstream_key
            out.pop("Authorization", None)
            out.pop("authorization", None)
        elif provider == "google":
            out["x-goog-api-key"] = upstream_key
        else:
            out["Authorization"] = f"Bearer {upstream_key}"
            out.pop("x-api-key", None)
            out.pop("X-Api-Key", None)
    return out


def forward_request(handler, provider, endpoint, path, headers, raw_body, payload, upstream_url, upstream_key=None, *, request_id=None, session_id=None):
    target_url = build_upstream_url(upstream_url, path)
    up_headers = build_upstream_headers(headers, provider, upstream_key)
    req = urllib.request.Request(
        target_url,
        data=raw_body.encode("utf-8"),
        headers=up_headers,
        method="POST",
    )
    is_stream = payload.get("stream") is True
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            status = resp.status
            ctype = resp.headers.get("content-type") or "application/json; charset=utf-8"
            if is_stream or "text/event-stream" in ctype.lower():
                return _relay_stream(handler, resp, status, provider, payload, request_id=request_id, session_id=session_id)
            body_bytes = resp.read()
            handler.send_response(status)
            handler.send_header("content-type", ctype)
            if request_id:
                handler.send_header("x-request-id", request_id)
            if session_id:
                handler.send_header("x-session-id", session_id)
            handler.send_header("content-length", str(len(body_bytes)))
            handler.end_headers()
            handler.wfile.write(body_bytes)
            handler.wfile.flush()
            parsed = _safe_json(body_bytes.decode("utf-8", "replace"))
            in_tok, out_tok = _extract_usage(parsed, payload)
            return status, parsed, in_tok, out_tok
    except urllib.error.HTTPError as exc:
        err_bytes = exc.read()
        handler.send_response(exc.code)
        handler.send_header("content-type", exc.headers.get("content-type") or "application/json; charset=utf-8")
        if request_id:
            handler.send_header("x-request-id", request_id)
        if session_id:
            handler.send_header("x-session-id", session_id)
        handler.send_header("content-length", str(len(err_bytes)))
        handler.end_headers()
        handler.wfile.write(err_bytes)
        handler.wfile.flush()
        parsed = _safe_json(err_bytes.decode("utf-8", "replace"))
        return exc.code, parsed, estimate_payload_tokens(payload), 0
    except Exception as exc:
        err_obj = {"error": {"message": f"upstream proxy error: {exc}", "type": "proxy_error"}}
        handler.send_json(err_obj, status=502, request_id=request_id, session_id=session_id)
        return 502, err_obj, estimate_payload_tokens(payload), 0


def _relay_stream(handler, resp, status, provider, payload, *, request_id=None, session_id=None):
    handler.send_response(status)
    handler.send_header("content-type", "text/event-stream; charset=utf-8")
    handler.send_header("cache-control", "no-cache")
    handler.send_header("connection", "close")
    if request_id:
        handler.send_header("x-request-id", request_id)
    if session_id:
        handler.send_header("x-session-id", session_id)
    handler.end_headers()

    chunks = []
    for raw_line in resp:
        handler.wfile.write(raw_line)
        handler.wfile.flush()
        chunks.append(raw_line.decode("utf-8", "replace"))
    reconstructed = reassemble_sse_Transcript(provider, payload, "".join(chunks))
    in_tok, out_tok = _extract_usage(reconstructed, payload)
    return status, reconstructed, in_tok, out_tok


def reassemble_sse_Transcript(provider, payload, sse_text):
    text_parts = []
    tool_calls = {}
    completed_response = None
    msg_id = None
    model = payload.get("model", "proxied-model")
    in_tokens = 0
    out_tokens = 0

    for line in sse_text.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        data_str = line[5:].strip()
        if not data_str or data_str == "[DONE]":
            continue
        obj = _safe_json(data_str)
        if not isinstance(obj, dict):
            continue
        if obj.get("id") and not msg_id:
            msg_id = obj["id"]
        if obj.get("model"):
            model = obj["model"]
        if obj.get("type") == "response.completed" and isinstance(obj.get("response"), dict):
            completed_response = obj["response"]
        if obj.get("type") == "message_start" and isinstance(obj.get("message"), dict):
            m = obj["message"]
            msg_id = m.get("id") or msg_id
            u = m.get("usage") or {}
            in_tokens = u.get("input_tokens") or in_tokens
        if obj.get("type") == "content_block_start" and isinstance(obj.get("content_block"), dict):
            cb = obj["content_block"]
            idx = obj.get("index", 0)
            if cb.get("type") == "tool_use":
                tool_calls[idx] = {"id": cb.get("id") or make_id("toolu"), "name": cb.get("name") or "tool", "json": ""}
        if obj.get("type") == "content_block_delta" and isinstance(obj.get("delta"), dict):
            delta = obj["delta"]
            idx = obj.get("index", 0)
            if delta.get("type") == "text_delta":
                text_parts.append(delta.get("text") or "")
            elif delta.get("type") == "input_json_delta" and idx in tool_calls:
                tool_calls[idx]["json"] += delta.get("partial_json") or ""
        if obj.get("type") == "message_delta" and isinstance(obj.get("usage"), dict):
            out_tokens = obj["usage"].get("output_tokens") or out_tokens
        if obj.get("type") == "response.output_text.delta":
            text_parts.append(obj.get("delta") or "")
        if isinstance(obj.get("choices"), list) and obj["choices"]:
            delta = obj["choices"][0].get("delta") or {}
            if delta.get("content"):
                text_parts.append(delta["content"])
            for tc in delta.get("tool_calls") or []:
                idx = tc.get("index", 0)
                entry = tool_calls.setdefault(idx, {"id": tc.get("id") or make_id("call"), "name": "", "json": ""})
                if tc.get("id"):
                    entry["id"] = tc["id"]
                fn = tc.get("function") or {}
                if fn.get("name"):
                    entry["name"] = fn["name"]
                if fn.get("arguments"):
                    entry["json"] += fn["arguments"]
        if isinstance(obj.get("usage"), dict):
            u = obj["usage"]
            in_tokens = u.get("prompt_tokens") or u.get("input_tokens") or in_tokens
            out_tokens = u.get("completion_tokens") or u.get("output_tokens") or out_tokens

    if completed_response:
        return completed_response
    full_text = "".join(text_parts)
    in_tokens = in_tokens or estimate_payload_tokens(payload)
    out_tokens = out_tokens or estimate_text_tokens(full_text)
    if provider == "anthropic":
        content = []
        if full_text:
            content.append({"type": "text", "text": full_text})
        for tc in tool_calls.values():
            content.append({"type": "tool_use", "id": tc["id"], "name": tc["name"], "input": _safe_json(tc["json"])})
        return {
            "id": msg_id or make_id("msg"),
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": content or [{"type": "text", "text": ""}],
            "stop_reason": "tool_use" if tool_calls else "end_turn",
            "usage": {"input_tokens": in_tokens, "output_tokens": out_tokens},
        }
    msg = {"role": "assistant", "content": full_text or None}
    if tool_calls:
        msg["tool_calls"] = [
            {"id": tc["id"], "type": "function", "function": {"name": tc["name"], "arguments": tc["json"]}}
            for tc in tool_calls.values()
        ]
    return {
        "id": msg_id or make_id("chatcmpl"),
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if tool_calls else "stop"}],
        "usage": {"prompt_tokens": in_tokens, "completion_tokens": out_tokens, "total_tokens": in_tokens + out_tokens},
    }


def _extract_usage(resp_obj, payload):
    if isinstance(resp_obj, dict):
        u = resp_obj.get("usage")
        if isinstance(u, dict):
            in_t = u.get("input_tokens") or u.get("prompt_tokens") or estimate_payload_tokens(payload)
            out_t = u.get("output_tokens") or u.get("completion_tokens") or 0
            return int(in_t), int(out_t)
    return estimate_payload_tokens(payload), estimate_text_tokens(resp_obj)


def _safe_json(text):
    try:
        return json.loads(text)
    except Exception:
        return {"raw": text}
