# AGENT.md — What Was Sent To AI (`fakellm`)

This document serves as both the **Universal Client Integration Guide** (how any user or agent on any machine can connect Claude Code, Codex CLI, Pi Agent, or custom SDKs with zero friction) and the **Engineering & Architecture Specification** for contributors and coding agents working on this repository.

---

## 1. Universal Zero-Friction Client Onboarding

### Why Clients Fail to Connect to Local Capture Servers (and How We Solve It)

Across different machines, users run into three classic pitfalls when pointing coding agents at a local mock/capture server:

1. **Auth Header & Key Mismatch (`401 invalid api key`)**:
   - Different clients send credentials in different headers (`x-api-key`, `Authorization: Bearer ...`, `x-goog-api-key`), or send multiple headers simultaneously when a user has previously logged in via OAuth.
   - Users often copy the short key name (`local`) or prefix (`wws_local_...`) from `api-key list` instead of the full token, or reuse a token generated before a database reset.
   - **Our Universal Solution**:
     - `resolve_api_key()` in `src/server/app.py` inspects all auth headers (`x-api-key`, `Authorization`, `x-goog-api-key`) and matches against full token SHA-256 hash, key `name`, or key `prefix`.
     - Any `wws_<name>_...` token not yet in SQLite is **auto-enrolled** under `<name>`.
     - By default (`ALLOW_ANY_KEY=1`), any arbitrary non-registered string is accepted and tagged under its own label so local capture **never blocks on 401**. (Set `ALLOW_ANY_KEY=0` to enforce strict key allowlisting.)
2. **Base URL Path Prefix Differences (`/v1/messages` vs `/messages` vs `/v1/v1/...`)**:
   - Anthropic SDKs expect `ANTHROPIC_BASE_URL=http://127.0.0.1:8787` (and append `/v1/messages`), whereas OpenAI SDKs expect `OPENAI_BASE_URL=http://127.0.0.1:8787/v1`.
   - **Our Universal Solution**: `src/server/app.py` accepts `/...`, `/v1/...`, and `/v1/v1/...` transparently for all endpoints.
3. **Client-Specific Provider Overrides (Codex OAuth Lock & Pi Agent `models.json`)**:
   - Simply setting `OPENAI_BASE_URL` is ignored by Codex CLI when the user is logged into ChatGPT (`model_provider = "openai"`), and ignored by Pi Agent unless a custom provider is registered in `~/.pi/agent/models.json`.
   - **Our Universal Solution**: Built-in `./run.sh connect [all|claude|codex|pi]` automatically and non-destructively registers the `fakellm` provider in the user's local client config files without overwriting their default provider.

---

## 2. Step-by-Step Universal Setup on Any Machine

### Step 1: Start the Server & Auto-Configure Clients

```bash
./run.sh up
./run.sh connect all
```

- `./run.sh up` starts the background server (default `http://127.0.0.1:8787`), creates a default API key (`local`) if none exists, and prints ready-to-copy commands.
- `./run.sh connect all` (or `connect codex` / `connect pi` / `connect claude`) safely appends a `fakellm` provider block to `~/.codex/config.toml` and `~/.pi/agent/models.json`.

### Step 2: Launch Any Coding Agent Against `fakellm`

#### A. Claude Code (`claude`)

**Option 1 — One-shot command (no config file changes):**
```bash
ANTHROPIC_BASE_URL="http://127.0.0.1:8787" \
ANTHROPIC_AUTH_TOKEN="claude" \
ANTHROPIC_API_KEY="claude" \
claude
```
*(Setting both `ANTHROPIC_AUTH_TOKEN` and `ANTHROPIC_API_KEY` ensures that even if the user has logged into Claude OAuth or configured one of the variables in `~/.claude/settings.json`, the local server receives the `claude` tag.)*

**Option 2 — If `~/.claude/settings.json` hardcodes `env.ANTHROPIC_BASE_URL`:**
`settings.json` `env` entries override shell environment variables in Claude Code. Either edit `~/.claude/settings.json` to set `"ANTHROPIC_BASE_URL": "http://127.0.0.1:8787"`, or pass any `wws_<name>_...` token there—`fakellm` will auto-enroll it.
*(Note: If you set `"model": "fakellm"`, Claude Code may print a harmless notice that `"fakellm" isn't described by this version's model catalog` and default to a 200k window. Use a known model name like `claude-sonnet-4-20250514` or set `CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT=1` to silence it.)*

#### B. OpenAI Codex CLI (`codex`)

Because Codex CLI ignores `OPENAI_BASE_URL` when `model_provider = "openai"` (ChatGPT login mode), always switch `model_provider` to `fakellm`:

**Option 1 — After running `./run.sh connect codex` (Recommended):**
```bash
codex -c model_provider=fakellm
```

**Option 2 — Pure CLI one-liner (zero config file changes on any machine):**
```bash
OPENAI_API_KEY="codex" codex \
  -c 'model_provider="fakellm"' \
  -c 'model_providers.fakellm={name="FakeLLM",base_url="http://127.0.0.1:8787/v1",env_key="OPENAI_API_KEY",wire_api="responses"}'
```

#### C. Pi Coding Agent (`pi`)

Pi Agent resolves custom endpoints through `~/.pi/agent/models.json`.

```bash
# 1. Register the 'fakellm' provider in ~/.pi/agent/models.json (only needed once)
./run.sh connect pi

# 2. Run Pi Agent using the fakellm provider
pi --provider fakellm --model fake-model
```

#### D. Open-Ecosystem Harnesses (Aider, OpenCode, Goose, Gemini CLI, OpenClaw, Continue, Cline, Cursor, SDKs)

Run `./run.sh connect list` or open the **Harnesses** tab in `/dashboard` to view ready-to-copy commands and local installation status for all 13 cataloged harnesses:

| Harness ID | Name | Protocol | One-Line Launch / Config |
| :--- | :--- | :--- | :--- |
| `claude` | Claude Code | Anthropic `/v1/messages` | `ANTHROPIC_BASE_URL="http://127.0.0.1:8787" ANTHROPIC_AUTH_TOKEN="claude" ANTHROPIC_API_KEY="claude" claude` |
| `codex` | OpenAI Codex CLI | OpenAI `/v1/responses` | `./run.sh connect codex && codex -c model_provider=fakellm` |
| `pi` | Pi Coding Agent | OpenAI `/v1/chat/completions` | `./run.sh connect pi && pi --provider fakellm --model fake-model` |
| `aider` | Aider | OpenAI `/v1/chat/completions` | `OPENAI_API_BASE="http://127.0.0.1:8787/v1" OPENAI_API_KEY="aider" aider --model openai/gpt-4o` |
| `opencode` | OpenCode | OpenAI `/v1/chat/completions` | `OPENAI_BASE_URL="http://127.0.0.1:8787/v1" OPENAI_API_KEY="opencode" opencode` |
| `goose` | Block Goose | OpenAI `/v1/chat/completions` | `GOOSE_PROVIDER="openai" OPENAI_HOST="http://127.0.0.1:8787" OPENAI_API_KEY="goose" goose` |
| `gemini` | Google Gemini CLI | Google `/v1beta/models/*:generateContent` | `GOOGLE_GEMINI_BASE_URL="http://127.0.0.1:8787" GEMINI_API_KEY="gemini" gemini` |
| `openclaw` | OpenClaw | OpenAI / Anthropic | `OPENAI_BASE_URL="http://127.0.0.1:8787/v1" OPENAI_API_KEY="openclaw" openclaw` |
| `continue` | Continue.dev | OpenAI `/v1/chat/completions` | `./run.sh connect continue` (patches `~/.continue/config.json`) |
| `cline` | Cline / Roo Code | OpenAI / Anthropic | Provider: `OpenAI Compatible`, Base URL: `http://127.0.0.1:8787/v1`, API Key: `cline` |
| `cursor` | Cursor | OpenAI `/v1/chat/completions` | Override OpenAI Base URL: `http://127.0.0.1:8787/v1`, API Key: `cursor` |
| `openai-sdk` | OpenAI SDKs | OpenAI Chat & Responses | `OPENAI_BASE_URL="http://127.0.0.1:8787/v1" OPENAI_API_KEY="sdk"` |
| `anthropic-sdk` | Anthropic SDKs | Anthropic `/v1/messages` | `ANTHROPIC_BASE_URL="http://127.0.0.1:8787" ANTHROPIC_API_KEY="sdk"` |

#### E. Reply Strategies & Transparent Recording Proxy Mode

- **Reply Strategies (`REPLY_STRATEGY` or `--strategy` or `X-Reply-Strategy` header)**:
  - `hello` (default): Returns `"Hello! How can I help you today?"`
  - `echo`: Echoes back the extracted user prompt.
  - `schema_stub`: Generates deterministic JSON matching `response_format`, `text.format`, or forced `tool_choice` schemas.
  - `tool_loop`: Autonomous multi-turn tool-call sandbox! When tools are declared and the last message is not a tool result, automatically emits a schema-valid `tool_use` / `tool_calls` / `function_call` / `functionCall` for the first tool; once the agent returns the `tool_result`, replies with `"Tool execution verified: ..."`.
- **Transparent Recording Proxy (`UPSTREAM_URL` or `--proxy` or `X-Upstream-Url` header)**:
  - Forwards requests to real upstream providers (`OPENAI_UPSTREAM_URL`, `ANTHROPIC_UPSTREAM_URL`, `GEMINI_UPSTREAM_URL`, or unified `UPSTREAM_URL`), streams SSE chunks back to the client in real time, and reconstructs the full assistant message + tool calls + token usage into SQLite.

---

## 3. Repository Architecture & Design Invariants

### Directory Layout

- `run.sh` / `src/cli.py`: CLI entrypoint (`up`, `down`, `status`, `connect`, `dashboard`, `history`, `export`, `api-key`). Zero third-party Python dependencies (runs on Python 3.11+ stdlib).
- `src/server/app.py`: `ThreadingHTTPServer` handling:
  - OpenAI: `POST /v1/chat/completions`, `POST /v1/responses`, `GET /v1/models`
  - Anthropic: `POST /v1/messages`, `POST /v1/messages/count_tokens`
  - Google Gemini: `POST /v1beta/models/{model}:generateContent`, `POST /v1beta/models/{model}:streamGenerateContent`
  - Inspector & Ecosystem REST API: `GET /api/captures`, `GET /api/captures/{id}`, `DELETE /api/captures`, `GET /api/harnesses`, `GET /api/export`
  - Web UI: `GET /` and `GET /dashboard`
- `src/server/protocol.py`: Dynamic ID generation (`chatcmpl_`, `resp_`, `msg_`, `toolu_`, `call_`, `gem_`), CJK-aware token estimation, and automatic multi-turn `session_id` derivation & JSON sanitization.
- `src/server/inspector.py`: Canonical protocol deconstruction (extracting `system` / `instructions` / `systemInstruction` blocks, `tools` schemas & token budgets, conversation `timeline`, sampling `params`, turn-over-turn `diff_captures`, and reproducible `curl` generation).
- `src/server/harnesses.py`: Extensible catalog of 13+ AI coding harnesses with binary detection and non-destructive config patchers.
- `src/server/proxy.py`: Transparent MITM recording proxy with real-time SSE streaming relay and transcript reassembly.
- `src/dashboard/view.py`: Server-rendered 1990s Retro Inspector Dashboard.
- `src/db/store.py`: SQLite WAL storage (`data/capture.sqlite`) with automatic non-destructive schema migration (`ensure_capture_columns`).
- `src/reply-strategy/`: Pluggable mock strategies (`hello.py`, `echo.py`, `schema_stub.py`, `tool_loop.py`).

### Hard UI Constraint: 1990s Retro Aesthetic Only

- The Dashboard in `src/dashboard/view.py` intentionally uses a **1990s classic Web / Win95 aesthetic**:
  - `#003366` deep-blue desktop background, `#c0c0c0` / `#dcdcdc` silver panels, `ridge` / `inset` / `outset` / `groove` 3D bevel borders, `#000080` navy title bars, `Verdana` and `Courier New` 12px fonts, and `<table>` two-column layout with `table-layout: fixed`.
- **Do NOT** replace this with modern flat/rounded/glassmorphic CSS or external JS frameworks, and **do NOT** add `<meta http-equiv="refresh">` that wipes user filter inputs. All new UI controls must use classic `.btn` (`2px outset #fff`), `.btn-act` (`2px inset #808080`), and `.ctrl` / `.box` primitives.
