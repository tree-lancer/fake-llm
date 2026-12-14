import json
import os
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from src.dashboard.view import render
from src.db.store import (
    capture,
    clear_captures,
    find_api_key,
    get_capture,
    get_previous_session_capture,
    history,
    list_session_turns,
    summary_stats,
)
from src.server.anthropic import messages as anthropic_messages
from src.server.google import gemini as google_gemini
from src.server.harnesses import list_harnesses
from src.server.inspector import inspect_capture
from src.server.openai import chat as openai_chat
from src.server.openai import responses as openai_responses
from src.server.protocol import derive_session_id, get_model, list_models, make_id
from src.server.proxy import forward_request, resolve_upstream
from src.server.sse import encode
from src.server.strategy import load_strategy


def bearer(headers):
    candidates = []
    for k in ("x-api-key", "X-Api-Key", "x-goog-api-key", "X-Goog-Api-Key"):
        if headers.get(k):
            candidates.append(headers[k].strip())
    value = headers.get("authorization") or headers.get("Authorization") or ""
    if value:
        if value.lower().startswith("bearer "):
            candidates.append(value[7:].strip())
        else:
            candidates.append(value.strip())
    return candidates[0] if candidates else ""


def resolve_api_key(headers):
    candidates = []
    for k in ("x-api-key", "X-Api-Key", "x-goog-api-key", "X-Goog-Api-Key"):
        if headers.get(k):
            candidates.append(headers[k].strip())
    value = headers.get("authorization") or headers.get("Authorization") or ""
    if value:
        if value.lower().startswith("bearer "):
            candidates.append(value[7:].strip())
        else:
            candidates.append(value.strip())
    for tok in candidates:
        found = find_api_key(tok)
        if found:
            return found
    if os.environ.get("ALLOW_ANY_KEY", "1") != "0":
        raw = candidates[0] if candidates else "anonymous"
        label = raw[:16] if len(raw) > 16 else (raw or "anonymous")
        return {"id": None, "name": label, "prefix": raw[:14]}
    return None


def resolve_strategy_name(headers, payload):
    for key in ("x-reply-strategy", "X-Reply-Strategy"):
        if headers.get(key):
            return headers[key].strip()
    if isinstance(payload, dict):
        meta = payload.get("metadata")
        if isinstance(meta, dict) and meta.get("reply_strategy"):
            return str(meta["reply_strategy"]).strip()
    return None


class Handler(BaseHTTPRequestHandler):
    server_version = "wwsai/0.2"

    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = {k: v[0] for k, v in parse_qs(parsed.query).items() if v}
        if path in ("/", "/dashboard"):
            self.send_html(render(query))
            return
        if path == "/health":
            self.send_json({"ok": True})
            return
        if path == "/api/harnesses":
            host_hdr = (self.headers.get("Host") or "127.0.0.1:8787").strip()
            self.send_json({"harnesses": list_harnesses(f"http://{host_hdr}")})
            return
        if path == "/api/export":
            rows = history(
                limit=int(query.get("limit", "500")),
                key=query.get("key"),
                provider=query.get("provider"),
                model=query.get("model"),
                session_id=query.get("session"),
                stream=(query["stream"] == "1") if "stream" in query else None,
                contains=query.get("q"),
            )
            lines = [json.dumps(r, ensure_ascii=False) for r in reversed(rows)]
            body = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
            self.send_response(200)
            self.send_header("content-type", "application/x-ndjson; charset=utf-8")
            self.send_header("content-disposition", 'attachment; filename="captures.jsonl"')
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/captures":
            rows = history(
                limit=int(query.get("limit", "100")),
                key=query.get("key"),
                provider=query.get("provider"),
                model=query.get("model"),
                session_id=query.get("session"),
                stream=(query["stream"] == "1") if "stream" in query else None,
                contains=query.get("q"),
            )
            self.send_json({"stats": summary_stats(), "captures": rows})
            return
        if path.startswith("/api/captures/"):
            cid = path[len("/api/captures/") :].strip("/")
            if not cid.isdigit():
                self.send_json({"error": "invalid capture id"}, 400)
                return
            row = get_capture(int(cid))
            if not row:
                self.send_json({"error": "not found"}, 404)
                return
            prev = get_previous_session_capture(row)
            self.send_json(
                {
                    "capture": row,
                    "inspection": inspect_capture(row, prev),
                    "session_turns": list_session_turns(row.get("session_id")),
                }
            )
            return
        if path in ("/v1/models", "/models", "/v1/v1/models"):
            self.send_json(list_models())
            return
        if path.startswith("/v1/models/") or path.startswith("/models/") or path.startswith("/v1/v1/models/"):
            for prefix in ("/v1/v1/models/", "/v1/models/", "/models/"):
                if path.startswith(prefix):
                    model_id = unquote(path[len(prefix) :])
                    self.send_json(get_model(model_id))
                    return
        self.send_json({"error": "not found"}, 404)

    def do_DELETE(self):
        path = urlparse(self.path).path
        if path == "/api/captures":
            deleted = clear_captures()
            self.send_json({"deleted": deleted})
            return
        self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        started = time.perf_counter()
        path = urlparse(self.path).path
        raw = self.rfile.read(int(self.headers.get("content-length", "0") or "0")).decode("utf-8", "replace")
        payload = parse_json(raw)
        request_id = make_id("req")
        api_key = resolve_api_key(self.headers)
        if not api_key:
            self.send_json({"error": {"message": "invalid api key", "type": "auth_error"}}, 401, request_id=request_id)
            return
        headers = {k: v for k, v in self.headers.items()}
        session_id = derive_session_id(payload, headers)
        model = str(payload.get("model") or "fake-model")
        is_stream = payload.get("stream") is True
        strategy = load_strategy(resolve_strategy_name(headers, payload))

        if path in ("/v1/messages/count_tokens", "/messages/count_tokens", "/v1/v1/messages/count_tokens"):
            response = anthropic_messages.count_tokens(payload)
            latency_ms = (time.perf_counter() - started) * 1000.0
            created_at = capture(
                api_key,
                "anthropic",
                "messages.count_tokens",
                "POST",
                path,
                headers,
                raw,
                response,
                strategy.name,
                request_id=request_id,
                session_id=session_id,
                model=model,
                status_code=200,
                stream=False,
                input_tokens=response.get("input_tokens", 0),
                output_tokens=0,
                latency_ms=latency_ms,
            )
            capture_log(api_key, created_at, anthropic_messages.extract_message(payload))
            self.send_json(response, request_id=request_id, session_id=session_id)
            return

        if path in ("/v1/responses", "/responses", "/v1/v1/responses"):
            message = openai_responses.extract_message(payload)
            up_url, up_key = resolve_upstream("openai", headers)
            if up_url:
                status_code, resp_obj, in_tok, out_tok = forward_request(
                    self, "openai", "responses", path, headers, raw, payload, up_url, up_key, request_id=request_id, session_id=session_id
                )
                latency_ms = (time.perf_counter() - started) * 1000.0
                created_at = capture(
                    api_key, "openai", "responses", "POST", path, headers, raw, resp_obj, f"proxy:{up_url}",
                    request_id=request_id, session_id=session_id, model=model, status_code=status_code,
                    stream=is_stream, input_tokens=in_tok, output_tokens=out_tok, latency_ms=latency_ms,
                )
                capture_log(api_key, created_at, message)
                return
            text = strategy.reply(api_key, message, {"provider": "openai", "endpoint": "responses", "payload": payload, "session_id": session_id})
            response = openai_responses.response(payload, text)
            usage = response.get("usage") or {}
            latency_ms = (time.perf_counter() - started) * 1000.0
            created_at = capture(
                api_key,
                "openai",
                "responses",
                "POST",
                path,
                headers,
                raw,
                response,
                strategy.name,
                request_id=response.get("id", request_id),
                session_id=session_id,
                model=model,
                status_code=200,
                stream=is_stream,
                input_tokens=usage.get("input_tokens", 0),
                output_tokens=usage.get("output_tokens", 0),
                latency_ms=latency_ms,
            )
            capture_log(api_key, created_at, message)
            if is_stream:
                self.send_sse(openai_responses.stream_events(payload, text, full_response=response), request_id=request_id, session_id=session_id)
            else:
                self.send_json(response, request_id=request_id, session_id=session_id)
            return

        if path in ("/v1/chat/completions", "/chat/completions", "/v1/v1/chat/completions"):
            message = openai_chat.extract_message(payload)
            up_url, up_key = resolve_upstream("openai", headers)
            if up_url:
                status_code, resp_obj, in_tok, out_tok = forward_request(
                    self, "openai", "chat.completions", path, headers, raw, payload, up_url, up_key, request_id=request_id, session_id=session_id
                )
                latency_ms = (time.perf_counter() - started) * 1000.0
                created_at = capture(
                    api_key, "openai", "chat.completions", "POST", path, headers, raw, resp_obj, f"proxy:{up_url}",
                    request_id=request_id, session_id=session_id, model=model, status_code=status_code,
                    stream=is_stream, input_tokens=in_tok, output_tokens=out_tok, latency_ms=latency_ms,
                )
                capture_log(api_key, created_at, message)
                return
            text = strategy.reply(api_key, message, {"provider": "openai", "endpoint": "chat.completions", "payload": payload, "session_id": session_id})
            response = openai_chat.response(payload, text)
            usage = response.get("usage") or {}
            latency_ms = (time.perf_counter() - started) * 1000.0
            created_at = capture(
                api_key,
                "openai",
                "chat.completions",
                "POST",
                path,
                headers,
                raw,
                response,
                strategy.name,
                request_id=response.get("id", request_id),
                session_id=session_id,
                model=model,
                status_code=200,
                stream=is_stream,
                input_tokens=usage.get("prompt_tokens", 0),
                output_tokens=usage.get("completion_tokens", 0),
                latency_ms=latency_ms,
            )
            capture_log(api_key, created_at, message)
            if is_stream:
                self.send_sse(openai_chat.stream_events(payload, text, full_response=response), done=True, request_id=request_id, session_id=session_id)
            else:
                self.send_json(response, request_id=request_id, session_id=session_id)
            return

        if path in ("/v1/messages", "/messages", "/v1/v1/messages"):
            message = anthropic_messages.extract_message(payload)
            up_url, up_key = resolve_upstream("anthropic", headers)
            if up_url:
                status_code, resp_obj, in_tok, out_tok = forward_request(
                    self, "anthropic", "messages", path, headers, raw, payload, up_url, up_key, request_id=request_id, session_id=session_id
                )
                latency_ms = (time.perf_counter() - started) * 1000.0
                created_at = capture(
                    api_key, "anthropic", "messages", "POST", path, headers, raw, resp_obj, f"proxy:{up_url}",
                    request_id=request_id, session_id=session_id, model=model, status_code=status_code,
                    stream=is_stream, input_tokens=in_tok, output_tokens=out_tok, latency_ms=latency_ms,
                )
                capture_log(api_key, created_at, message)
                return
            text = strategy.reply(api_key, message, {"provider": "anthropic", "endpoint": "messages", "payload": payload, "session_id": session_id})
            response = anthropic_messages.response(payload, text)
            usage = response.get("usage") or {}
            latency_ms = (time.perf_counter() - started) * 1000.0
            created_at = capture(
                api_key,
                "anthropic",
                "messages",
                "POST",
                path,
                headers,
                raw,
                response,
                strategy.name,
                request_id=response.get("id", request_id),
                session_id=session_id,
                model=model,
                status_code=200,
                stream=is_stream,
                input_tokens=usage.get("input_tokens", 0),
                output_tokens=usage.get("output_tokens", 0),
                latency_ms=latency_ms,
            )
            capture_log(api_key, created_at, message)
            if is_stream:
                self.send_sse(anthropic_messages.stream_events(payload, text, full_response=response), request_id=request_id, session_id=session_id)
            else:
                self.send_json(response, request_id=request_id, session_id=session_id)
            return

        gemini_match = re.match(r"^(?:/v1beta|/v1)?/models/([^/:]+):(generateContent|streamGenerateContent)$", path)
        if gemini_match:
            gem_model, gem_action = gemini_match.group(1), gemini_match.group(2)
            gem_stream = gem_action == "streamGenerateContent"
            message = google_gemini.extract_message(payload)
            up_url, up_key = resolve_upstream("google", headers)
            if up_url:
                status_code, resp_obj, in_tok, out_tok = forward_request(
                    self, "google", gem_action, self.path, headers, raw, payload, up_url, up_key, request_id=request_id, session_id=session_id
                )
                latency_ms = (time.perf_counter() - started) * 1000.0
                created_at = capture(
                    api_key, "google", gem_action, "POST", path, headers, raw, resp_obj, f"proxy:{up_url}",
                    request_id=request_id, session_id=session_id, model=gem_model, status_code=status_code,
                    stream=gem_stream, input_tokens=in_tok, output_tokens=out_tok, latency_ms=latency_ms,
                )
                capture_log(api_key, created_at, message)
                return
            text = strategy.reply(api_key, message, {"provider": "google", "endpoint": gem_action, "payload": payload, "session_id": session_id})
            response = google_gemini.response(payload, text, model=gem_model)
            usage = response.get("usageMetadata") or {}
            latency_ms = (time.perf_counter() - started) * 1000.0
            created_at = capture(
                api_key,
                "google",
                gem_action,
                "POST",
                path,
                headers,
                raw,
                response,
                strategy.name,
                request_id=response.get("responseId", request_id),
                session_id=session_id,
                model=gem_model,
                status_code=200,
                stream=gem_stream,
                input_tokens=usage.get("promptTokenCount", 0),
                output_tokens=usage.get("candidatesTokenCount", 0),
                latency_ms=latency_ms,
            )
            capture_log(api_key, created_at, message)
            if gem_stream:
                self.send_sse(google_gemini.stream_events(payload, text, model=gem_model, full_response=response), request_id=request_id, session_id=session_id)
            else:
                self.send_json(response, request_id=request_id, session_id=session_id)
            return

        self.send_json({"error": "not found"}, 404, request_id=request_id)

    def send_json(self, obj, status=200, *, request_id=None, session_id=None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json; charset=utf-8")
        if request_id:
            self.send_header("x-request-id", request_id)
            self.send_header("request-id", request_id)
        if session_id:
            self.send_header("x-session-id", session_id)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_html(self, text, status=200):
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "text/html; charset=utf-8")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_sse(self, events, status=200, done=False, *, request_id=None, session_id=None):
        self.send_response(status)
        self.send_header("content-type", "text/event-stream; charset=utf-8")
        self.send_header("cache-control", "no-cache")
        self.send_header("connection", "close")
        if request_id:
            self.send_header("x-request-id", request_id)
            self.send_header("request-id", request_id)
        if session_id:
            self.send_header("x-session-id", session_id)
        self.end_headers()
        for event, data in events:
            self.wfile.write(encode(event, data))
            self.wfile.flush()
        if done:
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()


def parse_json(raw):
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}


def capture_log(api_key, created_at, message):
    value = re.sub(r"\s+", " ", message or "").strip()
    if len(value) > 500:
        value = value[:497] + "..."
    print(f'[{api_key["name"]}][{created_at}]<{value}>', flush=True)


def main():
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8787"))
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"Base Url: http://{host}:{port}/v1", flush=True)
    print("Create API key: ./run.sh api-key gen <name>", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
