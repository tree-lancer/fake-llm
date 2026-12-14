import json
import os
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer

from src.db.store import create_api_key, history
from src.server.app import Handler


def post(url, token, payload):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


def post_text(url, token, payload):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.read().decode("utf-8")


def get_json(url, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["DB_PATH"] = f"{tmp}/capture.sqlite"
        os.environ["REPLY_STRATEGY"] = "hello"
        token = create_api_key("smoke")
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        host, port = server.server_address
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            models = get_json(f"http://{host}:{port}/v1/models", token)
            assert models["object"] == "list" and len(models["data"]) > 0
            a = post(f"http://{host}:{port}/v1/responses", token, {"model": "gpt-4o", "input": "ping"})
            b = post(f"http://{host}:{port}/v1/messages", token, {"model": "claude-sonnet-4-20250514", "messages": [{"role": "user", "content": "pong"}]})
            c = post_text(f"http://{host}:{port}/v1/responses", token, {"model": "gpt-4o", "input": "stream ping", "stream": True})
            d = post_text(f"http://{host}:{port}/v1/chat/completions", token, {"model": "gpt-4o", "messages": [{"role": "user", "content": "chat stream"}], "stream": True})
            e = post_text(f"http://{host}:{port}/v1/messages", token, {"model": "claude-sonnet-4-20250514", "messages": [{"role": "user", "content": "anthropic stream"}], "stream": True})
            f = post(f"http://{host}:{port}/v1/messages/count_tokens", token, {"model": "claude-sonnet-4-20250514", "messages": [{"role": "user", "content": "count me"}]})
            rows = history(limit=10)
            assert a["output"][0]["content"][0]["text"] == "Hello"
            assert a["id"].startswith("resp_") and a["usage"]["total_tokens"] > 0
            assert b["content"][0]["text"] == "Hello"
            assert b["id"].startswith("msg_") and b["usage"]["input_tokens"] > 0
            assert "event: response.completed" in c
            assert "event: " not in d and "data: [DONE]" in d
            assert "event: message_start" in e and "event: content_block_delta" in e and "event: message_stop" in e
            assert f["input_tokens"] > 0
            assert len(rows) == 6
            assert rows[0]["api_key_name"] == "smoke"
            assert rows[0]["latency_ms"] >= 0
            print("ok")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    main()
