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

#### D. Generic OpenAI / Anthropic SDKs, Cursor, Continue, cURL

- **OpenAI Chat / Responses Compatible**:
  - Base URL: `http://127.0.0.1:8787/v1`
  - API Key: `local` (or any string you want displayed as the capture tag, e.g. `cursor`)
- **Anthropic Messages Compatible**:
  - Base URL: `http://127.0.0.1:8787`
  - API Key: `local`
- **Per-Request Reply Strategy Override**:
  - Pass header `X-Reply-Strategy: echo` (or `hello`, `schema_stub`) or body `"metadata": {"reply_strategy": "echo"}` to switch behavior per call.

---

## 3. Repository Architecture & Design Invariants

### Directory Layout

- `run.sh` / `src/cli.py`: CLI entrypoint (`up`, `down`, `status`, `connect`, `dashboard`, `history`, `api-key`). Zero third-party Python dependencies (runs on Python 3.11+ stdlib).
- `src/server/app.py`: `ThreadingHTTPServer` handling:
  - OpenAI: `POST /v1/chat/completions`, `POST /v1/responses`, `GET /v1/models`
  - Anthropic: `POST /v1/messages`, `POST /v1/messages/count_tokens`
  - Inspector REST API: `GET /api/captures`, `GET /api/captures/{id}`, `DELETE /api/captures`
  - Web UI: `GET /` and `GET /dashboard`
- `src/server/protocol.py`: Dynamic ID generation (`chatcmpl_`, `resp_`, `msg_`, `toolu_`, `call_`), CJK-aware token estimation, and automatic multi-turn `session_id` derivation & JSON sanitization.
- `src/server/inspector.py`: Canonical protocol deconstruction (extracting `system` blocks, `tools` schemas & token budgets, conversation `timeline`, sampling `params`, turn-over-turn `diff_captures`, and reproducible `curl` generation).
- `src/dashboard/view.py`: Server-rendered Inspector Dashboard.
- `src/db/store.py`: SQLite WAL storage (`data/capture.sqlite`) with automatic non-destructive schema migration (`ensure_capture_columns`).
- `src/reply-strategy/`: Pluggable mock strategies (`hello.py`, `echo.py`, `schema_stub.py`).

### Hard UI Constraint: 1990s Retro Aesthetic Only

- The Dashboard in `src/dashboard/view.py` intentionally uses a **1990s classic Web / Win95 aesthetic**:
  - `#003366` deep-blue desktop background, `#c0c0c0` / `#dcdcdc` silver panels, `ridge` / `inset` / `outset` / `groove` 3D bevel borders, `#000080` navy title bars, `Verdana` and `Courier New` 12px fonts, and `<table>` two-column layout with `table-layout: fixed`.
- **Do NOT** replace this with modern flat/rounded/glassmorphic CSS or external JS frameworks, and **do NOT** add `<meta http-equiv="refresh">` that wipes user filter inputs. All new UI controls must use classic `.btn` (`2px outset #fff`), `.btn-act` (`2px inset #808080`), and `.ctrl` / `.box` primitives.
