"""Canonical protocol inspector and turn-over-turn context diff engine."""

import difflib
import json
import shlex

from src.server.protocol import estimate_text_tokens


def _parse_json(value):
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value or "{}")
    except Exception:
        return {}


def extract_system_blocks(payload):
    if not isinstance(payload, dict):
        return []
    blocks = []
    if payload.get("system"):
        sys_val = payload["system"]
        if isinstance(sys_val, str):
            blocks.append({"source": "system", "text": sys_val, "tokens": estimate_text_tokens(sys_val)})
        elif isinstance(sys_val, list):
            for idx, part in enumerate(sys_val):
                text = part.get("text", str(part)) if isinstance(part, dict) else str(part)
                cache = part.get("cache_control") if isinstance(part, dict) else None
                blocks.append({"source": f"system[{idx}]", "text": text, "cache_control": cache, "tokens": estimate_text_tokens(text)})
    if payload.get("instructions"):
        inst = str(payload["instructions"])
        blocks.append({"source": "instructions", "text": inst, "tokens": estimate_text_tokens(inst)})
    if payload.get("systemInstruction"):
        si = payload["systemInstruction"]
        text = _flatten_content(si.get("parts") if isinstance(si, dict) else si)
        blocks.append({"source": "systemInstruction", "text": text, "tokens": estimate_text_tokens(text)})
    for idx, msg in enumerate(payload.get("messages") or []):
        if isinstance(msg, dict) and msg.get("role") in ("system", "developer"):
            text = _flatten_content(msg.get("content"))
            blocks.append({"source": f"{msg['role']}#{idx}", "text": text, "tokens": estimate_text_tokens(text)})
    return blocks


def _flatten_content(content):
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                ptype = item.get("type", "text")
                if ptype in ("text", "input_text", "output_text"):
                    parts.append(str(item.get("text") or item.get("input_text") or ""))
                elif ptype == "tool_use":
                    parts.append(f"[tool_use: {item.get('name')}({json.dumps(item.get('input', {}), ensure_ascii=False)})]")
                elif ptype == "tool_result":
                    parts.append(f"[tool_result ({item.get('tool_use_id', '')}): {_flatten_content(item.get('content'))}]")
                elif "functionCall" in item:
                    fc = item["functionCall"] or {}
                    parts.append(f"[functionCall: {fc.get('name')}({json.dumps(fc.get('args', {}), ensure_ascii=False)})]")
                elif "functionResponse" in item:
                    fr = item["functionResponse"] or {}
                    parts.append(f"[functionResponse ({fr.get('name', '')}): {json.dumps(fr.get('response', {}), ensure_ascii=False)}]")
                elif "text" in item and len(item) == 1:
                    parts.append(str(item["text"]))
                else:
                    parts.append(json.dumps(item, ensure_ascii=False))
            else:
                parts.append(str(item))
        return "\n".join(parts)
    return json.dumps(content, ensure_ascii=False)


def extract_tools(payload):
    if not isinstance(payload, dict):
        return []
    raw_tools = payload.get("tools") or []
    result = []
    for tool in raw_tools:
        if not isinstance(tool, dict):
            continue
        if tool.get("type") == "function" and isinstance(tool.get("function"), dict):
            fn = tool["function"]
            schema = fn.get("parameters") or {}
            result.append(
                {
                    "name": fn.get("name") or "unnamed",
                    "type": "function",
                    "description": fn.get("description") or "",
                    "schema": schema,
                    "tokens": estimate_text_tokens(tool),
                }
            )
        elif isinstance(tool.get("functionDeclarations"), list):
            for decl in tool["functionDeclarations"]:
                if not isinstance(decl, dict):
                    continue
                result.append(
                    {
                        "name": decl.get("name") or "unnamed",
                        "type": "functionDeclaration",
                        "description": decl.get("description") or "",
                        "schema": decl.get("parameters") or {},
                        "tokens": estimate_text_tokens(decl),
                    }
                )
        else:
            schema = tool.get("input_schema") or tool.get("parameters") or {}
            result.append(
                {
                    "name": tool.get("name") or tool.get("type") or "unnamed",
                    "type": tool.get("type") or "tool",
                    "description": tool.get("description") or "",
                    "schema": schema,
                    "tokens": estimate_text_tokens(tool),
                }
            )
    return result


def extract_timeline(payload):
    if not isinstance(payload, dict):
        return []
    items = []
    messages = payload.get("messages")
    if isinstance(messages, list):
        for idx, msg in enumerate(messages):
            if not isinstance(msg, dict):
                continue
            role = msg.get("role", "user")
            text = _flatten_content(msg.get("content"))
            tool_calls = msg.get("tool_calls") or []
            if tool_calls:
                calls_str = "\n".join(
                    f"[tool_call: {(tc.get('function') or {}).get('name')}({(tc.get('function') or {}).get('arguments', '')})]"
                    for tc in tool_calls
                    if isinstance(tc, dict)
                )
                text = f"{text}\n{calls_str}".strip()
            items.append({"index": idx, "role": role, "text": text, "tokens": estimate_text_tokens(msg)})
    inp = payload.get("input")
    if inp and not items:
        if isinstance(inp, str):
            items.append({"index": 0, "role": "user", "text": inp, "tokens": estimate_text_tokens(inp)})
        elif isinstance(inp, list):
            for idx, entry in enumerate(inp):
                if isinstance(entry, dict):
                    role = entry.get("role") or entry.get("type") or "input"
                    text = _flatten_content(entry.get("content") or entry)
                    items.append({"index": idx, "role": role, "text": text, "tokens": estimate_text_tokens(entry)})
                else:
                    items.append({"index": idx, "role": "user", "text": str(entry), "tokens": estimate_text_tokens(entry)})
    contents = payload.get("contents")
    if isinstance(contents, list) and not items:
        for idx, entry in enumerate(contents):
            if isinstance(entry, dict):
                role = entry.get("role") or "user"
                text = _flatten_content(entry.get("parts") or [])
                items.append({"index": idx, "role": role, "text": text, "tokens": estimate_text_tokens(entry)})
    return items


def extract_last_user_prompt(payload):
    timeline = extract_timeline(payload)
    for item in reversed(timeline):
        if item.get("role") in ("user", "input"):
            text = (item.get("text") or "").strip()
            lines = [
                ln.strip()
                for ln in text.splitlines()
                if ln.strip() and not ln.strip().startswith(("<system-reminder>", "</system-reminder>"))
            ]
            clean = lines[-1] if lines else text
            return clean
    return ""


def extract_reply_summary(response_obj):
    data = _parse_json(response_obj)
    if not isinstance(data, dict):
        return str(response_obj or "")
    if isinstance(data.get("choices"), list) and data["choices"]:
        msg = data["choices"][0].get("message") or {}
        if msg.get("tool_calls"):
            return "\n".join(
                f"[tool_call: {(tc.get('function') or {}).get('name')}({(tc.get('function') or {}).get('arguments', '')})]"
                for tc in msg["tool_calls"]
            )
        return str(msg.get("content") or "")
    if isinstance(data.get("output"), list) and data["output"]:
        first = data["output"][0]
        if isinstance(first, dict) and first.get("type") == "function_call":
            return f"[function_call: {first.get('name')}({first.get('arguments', '')})]"
        return _flatten_content(first.get("content"))
    if isinstance(data.get("candidates"), list) and data["candidates"]:
        cand = data["candidates"][0] or {}
        parts = (cand.get("content") or {}).get("parts") or []
        return _flatten_content(parts)
    if isinstance(data.get("content"), list):
        return _flatten_content(data["content"])
    return json.dumps(data, ensure_ascii=False)


def extract_params(payload):
    if not isinstance(payload, dict):
        return {}
    keys = (
        "model",
        "stream",
        "temperature",
        "top_p",
        "max_tokens",
        "max_completion_tokens",
        "max_output_tokens",
        "tool_choice",
        "reasoning_effort",
        "service_tier",
        "response_format",
    )
    return {k: payload[k] for k in keys if k in payload and payload[k] is not None}


def inspect_capture(row, prev_row=None):
    payload = _parse_json(row.get("request_body"))
    response_obj = _parse_json(row.get("response_body"))
    headers = _parse_json(row.get("request_headers"))
    system_blocks = extract_system_blocks(payload)
    tools = extract_tools(payload)
    timeline = extract_timeline(payload)
    params = extract_params(payload)
    diff = diff_captures(prev_row, row) if prev_row else None
    return {
        "system_blocks": system_blocks,
        "system_tokens": sum(b["tokens"] for b in system_blocks),
        "tools": tools,
        "tools_tokens": sum(t["tokens"] for t in tools),
        "timeline": timeline,
        "messages_tokens": sum(m["tokens"] for m in timeline),
        "params": params,
        "reply_summary": extract_reply_summary(response_obj),
        "diff": diff,
        "curl": build_curl(row, headers),
    }


def diff_captures(prev_row, curr_row):
    prev_payload = _parse_json(prev_row.get("request_body"))
    curr_payload = _parse_json(curr_row.get("request_body"))
    prev_sys = "\n\n".join(b["text"] for b in extract_system_blocks(prev_payload))
    curr_sys = "\n\n".join(b["text"] for b in extract_system_blocks(curr_payload))
    sys_diff = list(
        difflib.unified_diff(
            prev_sys.splitlines(),
            curr_sys.splitlines(),
            fromfile=f"turn#{prev_row.get('id')} system",
            tofile=f"turn#{curr_row.get('id')} system",
            lineterm="",
        )
    )
    prev_tools = {t["name"] for t in extract_tools(prev_payload)}
    curr_tools = {t["name"] for t in extract_tools(curr_payload)}
    prev_msgs = extract_timeline(prev_payload)
    curr_msgs = extract_timeline(curr_payload)
    common_prefix = 0
    for a, b in zip(prev_msgs, curr_msgs):
        if a["role"] == b["role"] and a["text"] == b["text"]:
            common_prefix += 1
        else:
            break
    added_messages = curr_msgs[common_prefix:]
    removed_messages = prev_msgs[common_prefix:]
    return {
        "prev_id": prev_row.get("id"),
        "prev_request_id": prev_row.get("request_id"),
        "token_delta": (curr_row.get("input_tokens") or 0) - (prev_row.get("input_tokens") or 0),
        "system_changed": bool(sys_diff),
        "system_diff": "\n".join(sys_diff),
        "added_tools": sorted(curr_tools - prev_tools),
        "removed_tools": sorted(prev_tools - curr_tools),
        "unchanged_message_count": common_prefix,
        "added_messages": added_messages,
        "removed_messages": removed_messages,
    }


def build_curl(row, headers=None):
    headers = headers or _parse_json(row.get("request_headers"))
    path = row.get("path") or "/v1/chat/completions"
    host = (headers.get("Host") or headers.get("host") or "127.0.0.1:8787").strip()
    url = f"http://{host}{path}"
    body = row.get("request_body") or "{}"
    lines = [
        f"curl -X {row.get('method') or 'POST'} {shlex.quote(url)}",
        f"-H {shlex.quote('Content-Type: application/json')}",
        f"-H {shlex.quote('Authorization: Bearer <API_KEY>')}",
    ]
    if headers.get("X-Reply-Strategy") or headers.get("x-reply-strategy"):
        strat = headers.get("X-Reply-Strategy") or headers.get("x-reply-strategy")
        lines.append(f"-H {shlex.quote(f'X-Reply-Strategy: {strat}')}")
    lines.append(f"-d {shlex.quote(body)}")
    return " \\\n  ".join(lines)
