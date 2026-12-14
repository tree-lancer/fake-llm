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

    def test_inspector_and_retro_dashboard_with_context_diff(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict("os.environ", {"DB_PATH": f"{tmp}/inspect.sqlite", "REPLY_STRATEGY": "echo"}):
                token = store.create_api_key("dev")
                server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
                host, port = server.server_address
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    turn1_payload = {
                        "model": "claude-sonnet-4-20250514",
                        "system": "You are a retro assistant.",
                        "tools": [{"name": "bash", "description": "Run shell", "input_schema": {"type": "object", "properties": {"cmd": {"type": "string"}}}}],
                        "messages": [{"role": "user", "content": "Hello turn 1"}],
                    }
                    turn2_payload = {
                        "model": "claude-sonnet-4-20250514",
                        "system": "You are a retro assistant v2.",
                        "tools": [
                            {"name": "bash", "description": "Run shell", "input_schema": {"type": "object", "properties": {"cmd": {"type": "string"}}}},
                            {"name": "read_file", "description": "Read file", "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}}},
                        ],
                        "messages": [
                            {"role": "user", "content": "Hello turn 1"},
                            {"role": "assistant", "content": "Hello turn 1"},
                            {"role": "user", "content": "Follow up turn 2"},
                        ],
                    }
                    for pl in (turn1_payload, turn2_payload):
                        req = urllib.request.Request(
                            f"http://{host}:{port}/v1/messages",
                            data=json.dumps(pl).encode("utf-8"),
                            headers={"x-api-key": token, "Content-Type": "application/json"},
                            method="POST",
                        )
                        urllib.request.urlopen(req, timeout=5).read()

                    with urllib.request.urlopen(f"http://{host}:{port}/api/captures", timeout=5) as resp:
                        api_list = json.loads(resp.read().decode("utf-8"))
                        self.assertEqual(api_list["stats"]["total_captures"], 2)
                        self.assertEqual(api_list["stats"]["total_sessions"], 1)
                        turn2_id = api_list["captures"][0]["id"]

                    with urllib.request.urlopen(f"http://{host}:{port}/api/captures/{turn2_id}", timeout=5) as resp:
                        detail = json.loads(resp.read().decode("utf-8"))
                        insp = detail["inspection"]
                        self.assertEqual(len(insp["system_blocks"]), 1)
                        self.assertEqual(len(insp["tools"]), 2)
                        self.assertEqual(len(insp["timeline"]), 3)
                        self.assertTrue(insp["diff"]["system_changed"])
                        self.assertEqual(insp["diff"]["added_tools"], ["read_file"])
                        self.assertEqual(insp["diff"]["unchanged_message_count"], 1)
                        self.assertEqual(len(insp["diff"]["added_messages"]), 2)
                        self.assertIn("curl -X POST", insp["curl"])

                    for tab in ("messages", "system", "tools", "diff", "raw"):
                        with urllib.request.urlopen(f"http://{host}:{port}/dashboard?id={turn2_id}&tab={tab}", timeout=5) as resp:
                            html_text = resp.read().decode("utf-8")
                            self.assertIn("background:#003366", html_text)
                            self.assertIn("border:4px ridge #fff", html_text)
                            self.assertIn(f"Capture #{turn2_id}", html_text)
                            self.assertNotIn('http-equiv="refresh"', html_text)
                            self.assertNotIn("Auto refresh is", html_text)
                finally:
                    server.shutdown()
                    server.server_close()

    def test_duplicate_api_key_error_handling(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict("os.environ", {"DB_PATH": f"{tmp}/keys.sqlite"}):
                from src.cli import main as cli_main
                import io
                import contextlib

                self.assertEqual(cli_main(["api-key", "gen", "dup"]), 0)
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    code = cli_main(["api-key", "gen", "dup"])
                self.assertEqual(code, 1)
                self.assertIn("already exists", err.getvalue())

                self.assertEqual(cli_main(["api-key", "gen", "other"]), 0)
                err2 = io.StringIO()
                with contextlib.redirect_stderr(err2):
                    code2 = cli_main(["api-key", "rename", "other", "dup"])
                self.assertEqual(code2, 1)
                self.assertIn("already exists", err2.getvalue())

                self.assertIsNotNone(store.find_api_key("dup"))
                item = [k for k in store.list_api_keys() if k["name"] == "dup"][0]
                self.assertIsNotNone(store.find_api_key(item["prefix"]))
                auto_key = store.find_api_key("wws_cc_MrMaXTyjr9bJxYBLrtuDT28xL58HxO50x6taHb5SivU")
                self.assertIsNotNone(auto_key)
                self.assertEqual(auto_key["name"], "cc")

                noisy_meta = {"metadata": {"user_id": '{"device_id":"569a","session_id":"2759828d-e546-4a45-bc55-1688064895a0","cc_entrypoint":"cli"}'}}
                cleaned_sid = derive_session_id(noisy_meta)
                self.assertLessEqual(len(cleaned_sid), 28)
                self.assertNotIn("{", cleaned_sid)

    def test_tool_loop_strategy_across_all_protocols(self):
        strat = load_strategy("tool_loop")
        # 1. Anthropic Messages Turn 1 (Tool Use) & Turn 2 (Tool Result -> Final Answer)
        anth_t1 = {
            "model": "claude-sonnet-4-20250514",
            "tools": [{"name": "read_file", "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}],
            "messages": [{"role": "user", "content": "Read README"}],
        }
        r1 = strat.reply(None, "Read README", {"endpoint": "messages", "payload": anth_t1})
        msg1 = anthropic_messages.response(anth_t1, r1)
        self.assertEqual(msg1["stop_reason"], "tool_use")
        self.assertEqual(msg1["content"][0]["type"], "tool_use")
        self.assertEqual(msg1["content"][0]["name"], "read_file")
        self.assertEqual(msg1["content"][0]["input"], {"path": "example"})

        anth_t2 = {
            **anth_t1,
            "messages": [
                {"role": "user", "content": "Read README"},
                {"role": "assistant", "content": msg1["content"]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": msg1["content"][0]["id"], "content": "file contents here"}]},
            ],
        }
        r2 = strat.reply(None, "", {"endpoint": "messages", "payload": anth_t2})
        msg2 = anthropic_messages.response(anth_t2, r2)
        self.assertEqual(msg2["stop_reason"], "end_turn")
        self.assertIn("Tool execution verified: file contents here", msg2["content"][0]["text"])

        # 2. OpenAI Responses Turn 1 (function_call) & Streaming
        resp_t1 = {
            "model": "gpt-4o",
            "tools": [{"type": "function", "name": "exec_cmd", "parameters": {"type": "object", "properties": {"cmd": {"type": "string"}}, "required": ["cmd"]}}],
            "input": [{"role": "user", "content": "run pwd"}],
        }
        rr1 = strat.reply(None, "run pwd", {"endpoint": "responses", "payload": resp_t1})
        ro1 = openai_responses.response(resp_t1, rr1)
        self.assertEqual(ro1["output"][0]["type"], "function_call")
        self.assertEqual(ro1["output"][0]["name"], "exec_cmd")
        ev_names = [e for e, _ in openai_responses.stream_events(resp_t1, rr1, full_response=ro1)]
        self.assertIn("response.function_call_arguments.delta", ev_names)
        self.assertIn("response.function_call_arguments.done", ev_names)

    def test_gemini_protocol_and_transparent_proxy_and_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            proxy_db = f"{tmp}/proxy.sqlite"

            class MockUpstreamHandler(Handler):
                def do_POST(self):
                    raw = self.rfile.read(int(self.headers.get("content-length", "0") or "0")).decode("utf-8", "replace")
                    pl = json.loads(raw or "{}")
                    events = openai_chat.stream_events(pl, openai_chat.extract_message(pl))
                    self.send_sse(events, done=True, request_id="req_up")

            upstream_srv = ThreadingHTTPServer(("127.0.0.1", 0), MockUpstreamHandler)
            up_host, up_port = upstream_srv.server_address
            threading.Thread(target=upstream_srv.serve_forever, daemon=True).start()

            with patch.dict("os.environ", {"DB_PATH": proxy_db, "REPLY_STRATEGY": "hello"}):
                proxy_srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
                pr_host, pr_port = proxy_srv.server_address
                threading.Thread(target=proxy_srv.serve_forever, daemon=True).start()
                try:
                    # 1. Native Google Gemini generateContent
                    gem_payload = {
                        "systemInstruction": {"parts": [{"text": "Be concise"}]},
                        "tools": [{"functionDeclarations": [{"name": "search", "description": "Search web", "parameters": {"type": "object"}}]}],
                        "contents": [{"role": "user", "parts": [{"text": "Hello Gemini"}]}],
                    }
                    gem_req = urllib.request.Request(
                        f"http://{pr_host}:{pr_port}/v1beta/models/gemini-2.5-pro:generateContent",
                        data=json.dumps(gem_payload).encode("utf-8"),
                        headers={"x-goog-api-key": "gemini-cli", "Content-Type": "application/json", "X-Reply-Strategy": "echo"},
                        method="POST",
                    )
                    with urllib.request.urlopen(gem_req, timeout=5) as resp:
                        gem_body = json.loads(resp.read().decode("utf-8"))
                        self.assertEqual(gem_body["candidates"][0]["content"]["parts"][0]["text"], "Hello Gemini")
                        self.assertGreater(gem_body["usageMetadata"]["totalTokenCount"], 0)

                    # 2. Transparent Proxy via X-Upstream-Url (streaming SSE)
                    proxy_req = urllib.request.Request(
                        f"http://{pr_host}:{pr_port}/v1/chat/completions",
                        data=json.dumps({"model": "gpt-4o", "stream": True, "messages": [{"role": "user", "content": "proxied stream text"}]}).encode("utf-8"),
                        headers={
                            "Authorization": "Bearer proxy-test",
                            "Content-Type": "application/json",
                            "X-Upstream-Url": f"http://{up_host}:{up_port}/v1",
                            "X-Upstream-Key": "upstream-secret",
                        },
                        method="POST",
                    )
                    with urllib.request.urlopen(proxy_req, timeout=5) as resp:
                        sse_raw = resp.read().decode("utf-8")
                        self.assertIn("data: [DONE]", sse_raw)

                    # Verify proxy recorded the reassembled stream in proxy_db
                    with urllib.request.urlopen(f"http://{pr_host}:{pr_port}/api/captures", timeout=5) as resp:
                        caps = json.loads(resp.read().decode("utf-8"))["captures"]
                        self.assertEqual(len(caps), 2)
                        self.assertTrue(caps[0]["strategy"].startswith("proxy:"))
                        resp_saved = json.loads(caps[0]["response_body"])
                        self.assertEqual(resp_saved["choices"][0]["message"]["content"], "proxied stream text")

                    # 3. Harnesses API & Dashboard tab & JSONL export
                    with urllib.request.urlopen(f"http://{pr_host}:{pr_port}/api/harnesses", timeout=5) as resp:
                        harnesses = json.loads(resp.read().decode("utf-8"))["harnesses"]
                        self.assertGreaterEqual(len(harnesses), 12)
                    with urllib.request.urlopen(f"http://{pr_host}:{pr_port}/dashboard?tab=harnesses", timeout=5) as resp:
                        html_h = resp.read().decode("utf-8")
                        self.assertIn("Supported Harnesses", html_h)
                    with urllib.request.urlopen(f"http://{pr_host}:{pr_port}/api/export", timeout=5) as resp:
                        jsonl_lines = resp.read().decode("utf-8").strip().splitlines()
                        self.assertEqual(len(jsonl_lines), 2)
                finally:
                    proxy_srv.shutdown()
                    proxy_srv.server_close()
                    upstream_srv.shutdown()
                    upstream_srv.server_close()



if __name__ == "__main__":
    unittest.main()
