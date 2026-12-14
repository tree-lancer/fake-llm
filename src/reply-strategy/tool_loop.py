"""Deterministic multi-turn tool call & tool result loop strategy."""

import json

from common.base import ReplyStrategy
from schema_stub import example


def _extract_last_tool_result(payload):
    if not isinstance(payload, dict):
        return None
    messages = payload.get("messages")
    if isinstance(messages, list):
        for msg in reversed(messages):
            if not isinstance(msg, dict):
                continue
            role = msg.get("role")
            if role == "tool":
                return str(msg.get("content") or "ok")
            content = msg.get("content")
            if isinstance(content, list):
                for part in reversed(content):
                    if isinstance(part, dict) and part.get("type") == "tool_result":
                        inner = part.get("content")
                        if isinstance(inner, list):
                            return " ".join(str(x.get("text") or x) if isinstance(x, dict) else str(x) for x in inner)
                        return str(inner if inner is not None else "ok")
            if role in ("user", "assistant"):
                break

    inp = payload.get("input")
    if isinstance(inp, list):
        for item in reversed(inp):
            if isinstance(item, dict) and item.get("type") == "function_call_output":
                return str(item.get("output") or "ok")

    contents = payload.get("contents")
    if isinstance(contents, list):
        for item in reversed(contents):
            if isinstance(item, dict):
                for part in reversed(item.get("parts") or []):
                    if isinstance(part, dict) and part.get("functionResponse"):
                        resp = part["functionResponse"].get("response")
                        return json.dumps(resp, ensure_ascii=False) if isinstance(resp, dict) else str(resp or "ok")
    return None


def _select_first_tool(payload):
    if not isinstance(payload, dict):
        return None, None
    tools = payload.get("tools") or []
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        if tool.get("type") == "function" and isinstance(tool.get("function"), dict):
            fn = tool["function"]
            return fn.get("name") or "tool", fn.get("parameters") or {"type": "object"}
        if tool.get("functionDeclarations") and isinstance(tool["functionDeclarations"], list):
            decl = tool["functionDeclarations"][0]
            if isinstance(decl, dict):
                return decl.get("name") or "tool", decl.get("parameters") or {"type": "object"}
        if tool.get("name"):
            schema = tool.get("input_schema") or tool.get("parameters") or {"type": "object"}
            return tool["name"], schema
    return None, None


class Strategy(ReplyStrategy):
    name = "tool_loop"

    def reply(self, api_key, message, context):
        payload = (context or {}).get("payload") or {}
        tool_result = _extract_last_tool_result(payload)
        if tool_result is not None:
            snippet = tool_result.strip()
            if len(snippet) > 160:
                snippet = snippet[:157] + "..."
            return f"Tool execution verified: {snippet}"

        tool_name, schema = _select_first_tool(payload)
        if tool_name:
            stub_args = example(schema) if isinstance(schema, dict) else {}
            if not isinstance(stub_args, dict):
                stub_args = {"input": stub_args}
            return json.dumps(
                {
                    "__fakellm_tool_call__": {
                        "name": tool_name,
                        "arguments": stub_args,
                    }
                },
                ensure_ascii=False,
            )
        return f"Hello! No tools declared. Echo: {message or 'empty'}"
