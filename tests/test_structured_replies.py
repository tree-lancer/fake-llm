import json
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.request
from http.server import ThreadingHTTPServer

from src.db import store
from src.server.anthropic import messages as anthropic_messages
from src.server.app import Handler, bearer
from src.server.openai import chat as openai_chat
from src.server.openai import responses as openai_responses
from src.server.protocol import derive_session_id, estimate_payload_tokens, get_model, list_models, make_id
from src.server.sse import encode
from src.server.strategy import load_strategy


class StructuredRepliesTest(unittest.TestCase):
    def test_anthropic_api_key_header(self):
        self.assertEqual(bearer({"x-api-key": "mock-key"}), "mock-key")
        self.assertEqual(bearer({"Authorization": "Bearer mock-key"}), "mock-key")

    def test_forced_tool_reply(self):
        payload = {"model": "fake", "tools": [{"name": "respond"}], "tool_choice": {"type": "tool", "name": "respond"}}
        message = anthropic_messages.response(payload, '{"answer": 1}')
        self.assertTrue(message["id"].startswith("msg_"))
        self.assertEqual(message["content"][0]["type"], "tool_use")
        self.assertTrue(message["content"][0]["id"].startswith("toolu_"))
        self.assertEqual(message["content"][0]["input"], {"answer": 1})
        self.assertGreater(message["usage"]["input_tokens"], 0)
        self.assertGreater(message["usage"]["output_tokens"], 0)

    def test_anthropic_streaming_text_and_tool_use(self):
        text_payload = {"model": "claude-sonnet-4-20250514", "messages": [{"role": "user", "content": "hi"}]}
        text_events = anthropic_messages.stream_events(text_payload, "Hello world from stream!")
        names = [ev for ev, _ in text_events]
        self.assertEqual(names[0], "message_start")
        self.assertIn("content_block_start", names)
        self.assertIn("content_block_delta", names)
        self.assertIn("content_block_stop", names)
        self.assertIn("message_delta", names)
        self.assertEqual(names[-1], "message_stop")

        tool_payload = {
            "model": "claude-sonnet-4-20250514",
            "tools": [{"name": "run_bash"}],
            "tool_choice": {"type": "tool", "name": "run_bash"},
        }
        tool_events = anthropic_messages.stream_events(tool_payload, '{"cmd": "ls -la"}')
        deltas = [data["delta"] for ev, data in tool_events if ev == "content_block_delta"]
        self.assertTrue(all(d["type"] == "input_json_delta" for d in deltas))
        reconstructed = "".join(d["partial_json"] for d in deltas)
        self.assertEqual(json.loads(reconstructed), {"cmd": "ls -la"})

    def test_openai_chat_sse_and_tool_calls(self):
        payload = {
            "model": "gpt-4o",
            "messages": [{"role": "user", "content": "call weather"}],
            "tools": [{"type": "function", "function": {"name": "get_weather", "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}],
            "tool_choice": {"type": "function", "function": {"name": "get_weather"}},
            "stream_options": {"include_usage": True},
        }
        answer = load_strategy("schema_stub").reply(None, "", {"endpoint": "chat.completions", "payload": payload})
        full = openai_chat.response(payload, answer)
        self.assertTrue(full["id"].startswith("chatcmpl_"))
        self.assertEqual(full["choices"][0]["finish_reason"], "tool_calls")
        tc = full["choices"][0]["message"]["tool_calls"][0]
        self.assertTrue(tc["id"].startswith("call_"))
        self.assertEqual(tc["function"]["name"], "get_weather")
        self.assertEqual(json.loads(tc["function"]["arguments"]), {"city": "example"})

        events = openai_chat.stream_events(payload, answer, full_response=full)
        for ev_name, data in events:
            self.assertIsNone(ev_name)
            raw = encode(ev_name, data).decode("utf-8")
            self.assertTrue(raw.startswith("data: "))
            self.assertNotIn("event:", raw)
        self.assertIn("usage", events[-1][1])

    def test_schema_stub(self):
        schema = {"type": "object", "properties": {"value": {"type": "array", "prefixItems": [{"type": "integer"}, {"type": "string"}]}}, "required": ["value"]}
        answer = load_strategy("schema_stub").reply(None, "", {"endpoint": "chat.completions", "payload": {"response_format": {"json_schema": {"schema": schema}}}})
        self.assertEqual(json.loads(answer), {"value": [1, "example"]})

    def test_dynamic_ids_tokens_and_sessions(self):
        id1 = make_id("chatcmpl")
        id2 = make_id("chatcmpl")
        self.assertNotEqual(id1, id2)
        p1 = {"system": "You are helpful", "messages": [{"role": "user", "content": "Hello there"}]}
        p2 = {"system": "You are helpful", "messages": [{"role": "user", "content": "Hello there"}, {"role": "assistant", "content": "Hi"}, {"role": "user", "content": "Next turn"}]}
        self.assertEqual(derive_session_id(p1), derive_session_id(p2))
        self.assertEqual(derive_session_id(p1, {"X-Session-Id": "custom-sess"}), "custom-sess")
        self.assertGreater(estimate_payload_tokens(p2), estimate_payload_tokens(p1))
        self.assertEqual(list_models()["object"], "list")
        self.assertEqual(get_model("gpt-4o")["id"], "gpt-4o")

    def test_sqlite_schema_migration_and_metadata_capture(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_file = f"{tmp}/legacy.sqlite"
            conn = sqlite3.connect(db_file)
            conn.executescript(
                """
                create table api_keys (
                    id integer primary key autoincrement,
                    name text not null unique,
                    prefix text not null,
                    key_hash text not null,
                    created_at text not null
                );
                create table captures (
                    id integer primary key autoincrement,
                    api_key_id integer,
                    api_key_name text,
                    provider text not null,
                    endpoint text not null,
                    method text not null,
                    path text not null,
                    request_headers text not null,
                    request_body text not null,
                    response_body text not null,
                    strategy text not null,
                    created_at text not null
                );
                """
            )
            conn.commit()
            conn.close()

            with patch.dict("os.environ", {"DB_PATH": db_file}):
                key = {"id": 1, "name": "migrated"}
                store.capture(
                    key,
                    "anthropic",
                    "messages",
                    "POST",
                    "/v1/messages",
                    {},
                    '{"messages":[]}',
                    {"id": "msg_123"},
                    "echo",
                    request_id="msg_123",
                    session_id="ses_abc",
                    model="claude-sonnet-4-20250514",
                    status_code=200,
                    stream=True,
                    input_tokens=12,
                    output_tokens=8,
                    latency_ms=3.45,
                )
                rows = store.history(model="claude-sonnet-4-20250514", session_id="ses_abc", stream=True)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["request_id"], "msg_123")
                self.assertEqual(rows[0]["input_tokens"], 12)
                self.assertEqual(rows[0]["output_tokens"], 8)
                self.assertEqual(rows[0]["stream"], 1)

    def test_per_request_strategy_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict("os.environ", {"DB_PATH": f"{tmp}/cap.sqlite", "REPLY_STRATEGY": "hello"}):
                token = store.create_api_key("test")
                server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
                host, port = server.server_address
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    req = urllib.request.Request(
                        f"http://{host}:{port}/v1/chat/completions",
                        data=json.dumps({"model": "gpt-4o", "messages": [{"role": "user", "content": "echo this back"}]}).encode("utf-8"),
                        headers={
                            "Authorization": f"Bearer {token}",
                            "Content-Type": "application/json",
                            "X-Reply-Strategy": "echo",
                        },
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        body = json.loads(resp.read().decode("utf-8"))
                        self.assertEqual(body["choices"][0]["message"]["content"], "echo this back")
                        self.assertTrue(resp.headers.get("x-request-id"))
                        self.assertTrue(resp.headers.get("x-session-id"))
                finally:
                    server.shutdown()
                    server.server_close()


if __name__ == "__main__":
    unittest.main()
