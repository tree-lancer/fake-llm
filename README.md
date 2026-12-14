# What Was Sent To AI (`fakellm`)

A zero-dependency local LLM protocol microscope, transparent recording proxy, and deterministic multi-turn tool-call sandbox. Inspect exactly what AI coding agents and SDKs send over the wire—including system prompts, injected environment reminders, tool schemas, token budgets, and turn-over-turn context diffs.

---

## Core Capabilities

- **Multi-Protocol Emulation & Capture**:
  - **OpenAI**: `POST /v1/chat/completions`, `POST /v1/responses`, `GET /v1/models`
  - **Anthropic**: `POST /v1/messages`, `POST /v1/messages/count_tokens`
  - **Google Gemini**: `POST /v1beta/models/{model}:generateContent`, `POST /v1beta/models/{model}:streamGenerateContent`
  - Accepts `/...`, `/v1/...`, and `/v1/v1/...` path prefixes transparently across JSON and streaming SSE modes.
- **Zero-Friction Authentication**:
  - Reads credentials from `Authorization: Bearer`, `x-api-key`, and `x-goog-api-key`.
  - Matches full tokens, key names, or key prefixes, auto-enrolls `wws_<name>_...` tokens, and accepts any custom label by default (`ALLOW_ANY_KEY=1`) to tag traffic by client.
- **Protocol Inspector & Turn-over-Turn Diff Engine**:
  - Deconstructs requests into **Messages** (conversation timeline), **System** (system blocks & instructions), **Tools** (function declarations & JSON schemas with per-tool token counts), **Context Diff** (unified diff of system prompts, added/removed tools, and message delta across turns in the same `session_id`), and **Raw & cURL** (one-click reproducible `curl` commands).
- **Deterministic Reply Strategies & Tool-Loop Sandbox**:
  - `hello`: Fixed greeting for single-turn smoke capture.
  - `echo`: Echoes back the extracted user prompt.
  - `schema_stub`: Generates deterministic JSON conforming to `response_format`, `text.format`, or forced `tool_choice` schemas.
  - `tool_loop`: Autonomous multi-turn tool-call sandbox. Emits a schema-valid `tool_use` / `tool_calls` / `function_call` / `functionCall` on Turn 1 when tools are present, then summarizes the returned `tool_result` on Turn 2.
- **Transparent Recording Proxy (`--proxy`)**:
  - Relays requests to real upstream OpenAI, Anthropic, or Gemini APIs, streams SSE chunks to the client in real time, and reassembles the complete response and token usage into local SQLite.
- **1990s Retro Web Workbench**:
  - Server-rendered classic 90s UI (`/dashboard`) with zero external JS/CSS dependencies, session turn navigation, multi-dimensional filtering, and one-click JSONL export.

---

## Quick Start

Requires Python 3.11+ (stdlib only, zero third-party packages).

```bash
# 1. Start the background capture server (http://127.0.0.1:8787)
./run.sh up

# 2. Auto-configure local coding agents (Codex CLI, Pi Agent, Continue)
./run.sh connect all

# 3. View the Dashboard URL
./run.sh dashboard
```

Run `./run.sh` with no arguments to run the server in the foreground and stream live `[key][timestamp]<prompt>` logs to the terminal.

---

## Client Integration Matrix

Run `./run.sh connect list` to check local installation status and print ready-to-run commands for all supported harnesses:

| Harness | Protocol | Launch / Configuration Command |
| :--- | :--- | :--- |
| **Claude Code** | Anthropic `/v1/messages` | `ANTHROPIC_BASE_URL="http://127.0.0.1:8787" ANTHROPIC_AUTH_TOKEN="claude" ANTHROPIC_API_KEY="claude" claude` |
| **OpenAI Codex CLI** | OpenAI `/v1/responses` | `./run.sh connect codex && codex -c model_provider=fakellm` |
| **Pi Coding Agent** | OpenAI `/v1/chat/completions` | `./run.sh connect pi && pi --provider fakellm --model fake-model` |
| **Aider** | OpenAI `/v1/chat/completions` | `OPENAI_API_BASE="http://127.0.0.1:8787/v1" OPENAI_API_KEY="aider" aider --model openai/gpt-4o` |
| **OpenCode** | OpenAI `/v1/chat/completions` | `OPENAI_BASE_URL="http://127.0.0.1:8787/v1" OPENAI_API_KEY="opencode" opencode` |
| **Block Goose** | OpenAI `/v1/chat/completions` | `GOOSE_PROVIDER="openai" OPENAI_HOST="http://127.0.0.1:8787" OPENAI_API_KEY="goose" goose` |
| **Google Gemini CLI** | Google `/v1beta/models/*` | `GOOGLE_GEMINI_BASE_URL="http://127.0.0.1:8787" GEMINI_API_KEY="gemini" gemini` |
| **OpenClaw** | OpenAI / Anthropic | `OPENAI_BASE_URL="http://127.0.0.1:8787/v1" OPENAI_API_KEY="openclaw" openclaw` |
| **Continue.dev** | OpenAI `/v1/chat/completions` | `./run.sh connect continue` (registers `FakeLLM Capture` in `~/.continue/config.json`) |
| **Cline / Roo Code** | OpenAI / Anthropic | Provider: `OpenAI Compatible`, Base URL: `http://127.0.0.1:8787/v1`, API Key: `cline` |
| **Cursor** | OpenAI `/v1/chat/completions` | Override OpenAI Base URL: `http://127.0.0.1:8787/v1`, API Key: `cursor` |
| **OpenAI SDKs** | OpenAI Chat & Responses | `OPENAI_BASE_URL="http://127.0.0.1:8787/v1" OPENAI_API_KEY="sdk"` |
| **Anthropic SDKs** | Anthropic `/v1/messages` | `ANTHROPIC_BASE_URL="http://127.0.0.1:8787" ANTHROPIC_API_KEY="sdk"` |

### Codex CLI Pure One-Liner (Without Editing `~/.codex/config.toml`)

```bash
OPENAI_API_KEY="codex" codex \
  -c 'model_provider="fakellm"' \
  -c 'model_providers.fakellm={name="FakeLLM",base_url="http://127.0.0.1:8787/v1",env_key="OPENAI_API_KEY",wire_api="responses"}'
```

---

## Reply Strategies & Proxy Mode

### 1. Switch Reply Strategy Globally or Per Request

Start the server with a specific strategy:

```bash
./run.sh down
./run.sh up --strategy tool_loop   # choices: hello, echo, schema_stub, tool_loop
```

Or override the strategy on individual requests via HTTP header or request body metadata:

```bash
curl -X POST http://127.0.0.1:8787/v1/chat/completions \
  -H "Authorization: Bearer demo" \
  -H "Content-Type: application/json" \
  -H "X-Reply-Strategy: echo" \
  -d '{"model":"gpt-4o","messages":[{"role":"user","content":"Ping!"}]}'
```

### 2. Custom Reply Strategy Plugin

Add a new file `src/reply-strategy/<name>.py` implementing `Strategy(ReplyStrategy)`:

```python
from common.base import ReplyStrategy

class Strategy(ReplyStrategy):
    name = "custom"

    def reply(self, api_key, message, context):
        # context contains: provider, endpoint, payload, session_id
        return f"Captured from {context['provider']}: {message}"
```

### 3. Transparent Upstream Recording Proxy

Record real multi-turn agent sessions against live upstream APIs without altering agent behavior:

```bash
# Forward all traffic to an upstream endpoint
./run.sh down
./run.sh up --proxy https://api.openai.com/v1 --proxy-key "$OPENAI_API_KEY"
```

Provider-specific upstream environment variables (`OPENAI_UPSTREAM_URL`, `OPENAI_UPSTREAM_KEY`, `ANTHROPIC_UPSTREAM_URL`, `ANTHROPIC_UPSTREAM_KEY`, `GEMINI_UPSTREAM_URL`, `GEMINI_UPSTREAM_KEY`) and per-request headers (`X-Upstream-Url`, `X-Upstream-Key`) are also supported.

---

## CLI & HTTP API Reference

### CLI Commands (`./run.sh`)

```bash
./run.sh                                  # Run capture server in foreground
./run.sh up [--strategy <name>] [--proxy <url>] [--proxy-key <key>]
./run.sh down                             # Stop background server
./run.sh status                           # Check background server status and URL
./run.sh dashboard                        # Print Dashboard URL
./run.sh connect [list|all|<harness_id>]  # List harnesses or auto-configure client
./run.sh history [--key <k>] [--provider openai|anthropic|google] [--model <m>] [--session <s>] [--stream] [--contains <q>] [--limit <n>]
./run.sh export [--key <k>] [--provider <p>] [--session <s>] [--limit <n>] [-o captures.jsonl]
./run.sh api-key gen <name>               # Generate a new wws_<name>_... token
./run.sh api-key list                     # List registered API keys
./run.sh api-key rename <old> <new>       # Rename an API key and update history
./run.sh api-key delete <name>            # Delete an API key
```

### REST & Inspector Endpoints

| Method & Path | Description |
| :--- | :--- |
| `GET /dashboard` | 1990s Retro Protocol Inspector Web UI |
| `GET /health` | Health check (`{"ok": true}`) |
| `GET /api/captures` | List captured requests with aggregate token/latency stats and query filters |
| `GET /api/captures/{id}` | Full capture record, canonical inspection breakdown, context diff, and session turns |
| `DELETE /api/captures` | Clear all captured records |
| `GET /api/export` | Download filtered captures as `captures.jsonl` (`application/x-ndjson`) |
| `GET /api/harnesses` | JSON catalog of supported coding harnesses and local binary detection |
| `GET /v1/models` | OpenAI/Anthropic compatible model catalog |
| `POST /v1/chat/completions` | OpenAI Chat Completions (JSON & SSE, `tool_calls`) |
| `POST /v1/responses` | OpenAI Responses API (JSON & SSE, `function_call`) |
| `POST /v1/messages` | Anthropic Messages API (JSON & SSE, `tool_use`) |
| `POST /v1/messages/count_tokens` | Anthropic token estimation endpoint |
| `POST /v1beta/models/{model}:generateContent` | Google Gemini non-streaming generation (`functionCall`) |
| `POST /v1beta/models/{model}:streamGenerateContent` | Google Gemini streaming generation |

---

## Project Structure & Testing

```text
.
├── run.sh                      # CLI wrapper & bash completion
├── AGENT.md                    # Deep-dive client onboarding & architecture guide
├── src/
│   ├── cli.py                  # Command-line interface & process manager
│   ├── config/config.example   # Default environment variables (HOST, PORT, DB_PATH, REPLY_STRATEGY)
│   ├── dashboard/view.py       # 1990s retro server-rendered Inspector UI
│   ├── db/store.py             # SQLite WAL persistence & automatic schema migration
│   ├── reply-strategy/         # Pluggable reply strategies (hello, echo, schema_stub, tool_loop)
│   └── server/
│       ├── app.py              # ThreadingHTTPServer router & endpoint handlers
│       ├── harnesses.py        # 13+ client harness catalog & non-destructive config patchers
│       ├── inspector.py        # Canonical prompt/tool/timeline deconstruction & context diff engine
│       ├── protocol.py         # ID generator, CJK-aware token estimator & session tracker
│       ├── proxy.py            # Transparent upstream HTTP/SSE relay & transcript reassembler
│       ├── sse.py              # Server-Sent Events encoder
│       ├── anthropic/          # Anthropic /v1/messages & count_tokens implementation
│       ├── google/             # Google Gemini generateContent implementation
│       └── openai/             # OpenAI /v1/chat/completions & /v1/responses implementation
└── tests/
    └── test_structured_replies.py
```

Run the test suite:

```bash
python3 -m unittest discover -s tests -v
```

See [AGENT.md](./AGENT.md) for detailed client troubleshooting and architectural invariants.
