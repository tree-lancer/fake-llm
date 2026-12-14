# What Was Sent To AI

A zero-dependency local LLM protocol microscope, transparent recording proxy, and deterministic multi-turn tool-call sandbox for inspecting exactly what AI coding harnesses (Claude Code, Codex CLI, Pi Agent, Aider, OpenCode, Block Goose, Gemini CLI, OpenClaw, Continue, Cline/Roo, Cursor, and SDKs) send to OpenAI, Anthropic, and Google Gemini APIs.

## Quick Start (Zero-Friction)

```bash
# 1. Start background capture server (http://127.0.0.1:8787)
./run.sh up

# 2. List all supported harnesses or auto-configure local agents
./run.sh connect list
./run.sh connect all

# 3. Open the 90s Retro Protocol Inspector Dashboard
./run.sh dashboard
```

## Connect Any Coding Harness in One Line

- **Claude Code**:
  ```bash
  ANTHROPIC_BASE_URL="http://127.0.0.1:8787" ANTHROPIC_AUTH_TOKEN="claude" ANTHROPIC_API_KEY="claude" claude
  ```
- **OpenAI Codex CLI** (after `./run.sh connect codex`):
  ```bash
  codex -c model_provider=fakellm
  ```
- **Pi Coding Agent** (after `./run.sh connect pi`):
  ```bash
  pi --provider fakellm --model fake-model
  ```
- **Aider / OpenCode / Block Goose / Gemini CLI / OpenClaw**:
  ```bash
  ./run.sh connect aider      # or: opencode, goose, gemini, openclaw, continue, cline, cursor
  ```

## Advanced Modes: Multi-Turn Tool Sandbox & Transparent Proxy

- **Multi-Turn Tool Loop Sandbox (`tool_loop`)**: Automatically triggers schema-valid `tool_use` / `tool_calls` / `function_call` on Turn 1 and summarizes `tool_result` on Turn 2:
  ```bash
  ./run.sh up --strategy tool_loop
  ```
- **Transparent Recording Proxy (`--proxy`)**: Forward requests to real upstream OpenAI / Anthropic / Gemini endpoints (streaming SSE & JSON) while recording full context diffs locally:
  ```bash
  ./run.sh up --proxy https://api.openai.com/v1 --proxy-key "$OPENAI_API_KEY"
  ```
- **Export Captures to JSONL**:
  ```bash
  ./run.sh export -o captures.jsonl
  ```

See [AGENT.md](./AGENT.md) for the full 12+ client integration matrix, protocol capabilities, and architecture specification.
