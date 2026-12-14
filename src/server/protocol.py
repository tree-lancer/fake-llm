"""Core protocol utilities: IDs, token estimation, session tracking, and model catalog."""

import hashlib
import json
import re
import secrets
import time


TOKEN_PATTERN = re.compile(r"[\w]+|[^\s\w]", re.UNICODE)
CJK_PATTERN = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")

DEFAULT_MODELS = (
    {"id": "gpt-4o", "owned_by": "openai", "display_name": "GPT-4o"},
    {"id": "gpt-4o-mini", "owned_by": "openai", "display_name": "GPT-4o mini"},
    {"id": "gpt-4.1", "owned_by": "openai", "display_name": "GPT-4.1"},
    {"id": "o3-mini", "owned_by": "openai", "display_name": "o3-mini"},
    {"id": "claude-sonnet-4-20250514", "owned_by": "anthropic", "display_name": "Claude Sonnet 4"},
    {"id": "claude-3-7-sonnet-20250219", "owned_by": "anthropic", "display_name": "Claude 3.7 Sonnet"},
    {"id": "claude-3-5-haiku-20241022", "owned_by": "anthropic", "display_name": "Claude 3.5 Haiku"},
    {"id": "gemini-2.5-pro", "owned_by": "google", "display_name": "Gemini 2.5 Pro"},
    {"id": "gemini-2.5-flash", "owned_by": "google", "display_name": "Gemini 2.5 Flash"},
    {"id": "fake-model", "owned_by": "fakellm", "display_name": "FakeLLM Default Model"},
)


def make_id(prefix):
    stamp = format(int(time.time() * 1000), "x")[-8:]
    rand = secrets.token_hex(8)
    return f"{prefix}_{stamp}{rand}"


def estimate_text_tokens(text):
    if not text:
        return 0
    if not isinstance(text, str):
        text = json.dumps(text, ensure_ascii=False)
    cjk_count = len(CJK_PATTERN.findall(text))
    non_cjk = CJK_PATTERN.sub(" ", text)
    words_and_punct = TOKEN_PATTERN.findall(non_cjk)
    subword_extra = sum((len(tok) - 1) // 4 for tok in words_and_punct if len(tok) > 4)
    return max(1, cjk_count + len(words_and_punct) + subword_extra)


def estimate_payload_tokens(payload):
    if not isinstance(payload, dict):
        return estimate_text_tokens(str(payload or ""))
    total = 0
    for key in ("system", "instructions", "systemInstruction"):
        if payload.get(key):
            total += estimate_text_tokens(payload[key]) + 4
    messages = payload.get("messages")
    if isinstance(messages, list):
        for msg in messages:
            total += 4 + estimate_text_tokens(msg)
    contents = payload.get("contents")
    if isinstance(contents, list):
        for item in contents:
            total += 4 + estimate_text_tokens(item)
    inp = payload.get("input")
    if inp:
        total += 4 + estimate_text_tokens(inp)
    tools = payload.get("tools")
    if isinstance(tools, list) and tools:
        total += 8 + estimate_text_tokens(tools)
    return max(1, total) if total > 0 else estimate_text_tokens(payload)


def split_stream_chunks(text, chunk_size=24):
    if not text:
        return [""]
    if len(text) <= chunk_size:
        return [text]
    return [text[i : i + chunk_size] for i in range(0, len(text), chunk_size)]


def normalize_headers(headers):
    return {(k or "").lower(): v for k, v in (headers or {}).items()}


def clean_session_token(value):
    if value is None:
        return ""
    raw = str(value).strip()
    if not raw:
        return ""
    if raw.startswith("{") and raw.endswith("}"):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                for key in ("session_id", "conversation_id", "device_id", "user_id"):
                    if obj.get(key):
                        raw = str(obj[key]).strip()
                        break
        except Exception:
            pass
    if re.fullmatch(r"[A-Za-z0-9_.:-]{1,28}", raw):
        return raw
    return f"ses_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:10]}"


def derive_session_id(payload, headers=None):
    lower = normalize_headers(headers)
    for key in ("x-session-id", "session_id", "session-id", "x-conversation-id"):
        if lower.get(key):
            return clean_session_token(lower[key])
    if isinstance(payload, dict):
        meta = payload.get("metadata")
        if isinstance(meta, dict):
            for key in ("session_id", "conversation_id", "user_id"):
                if meta.get(key):
                    return clean_session_token(meta[key])
        if payload.get("previous_response_id"):
            return f"ses_{hashlib.sha256(str(payload['previous_response_id']).encode('utf-8')).hexdigest()[:10]}"
        seed = _conversation_seed(payload)
        if seed:
            return f"ses_{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:10]}"
    return make_id("ses")


def _conversation_seed(payload):
    messages = payload.get("messages")
    if isinstance(messages, list) and messages:
        for msg in messages:
            if isinstance(msg, dict) and msg.get("role") == "user":
                return json.dumps(msg, ensure_ascii=False, sort_keys=True)
    inp = payload.get("input")
    if inp:
        if isinstance(inp, list) and inp:
            return json.dumps(inp[0], ensure_ascii=False, sort_keys=True)
        return str(inp)
    contents = payload.get("contents")
    if isinstance(contents, list) and contents:
        return json.dumps(contents[0], ensure_ascii=False, sort_keys=True)
    for key in ("system", "instructions", "systemInstruction"):
        if payload.get(key):
            return json.dumps(payload[key], ensure_ascii=False, sort_keys=True)
    return ""


def list_models():
    now = 1735689600
    data = []
    for item in DEFAULT_MODELS:
        data.append(
            {
                "id": item["id"],
                "object": "model",
                "created": now,
                "owned_by": item["owned_by"],
                "type": "model",
                "display_name": item["display_name"],
            }
        )
    return {"object": "list", "data": data, "has_more": False}


def get_model(model_id):
    now = 1735689600
    for item in DEFAULT_MODELS:
        if item["id"] == model_id:
            return {
                "id": item["id"],
                "object": "model",
                "created": now,
                "owned_by": item["owned_by"],
                "type": "model",
                "display_name": item["display_name"],
            }
    return {
        "id": model_id,
        "object": "model",
        "created": now,
        "owned_by": "custom",
        "type": "model",
        "display_name": model_id,
    }
