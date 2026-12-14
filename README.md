# What Was Sent To AI

A zero-dependency local LLM capture server and protocol inspector for seeing exactly what coding agents (Claude Code, Codex CLI, Pi Agent, Cursor, SDKs) send to OpenAI and Anthropic APIs—including hidden system prompts, MCP/tool schemas, token budgets, and turn-over-turn context diffs.

## Quick Start (Zero-Friction)

```bash
# 1. Start background capture server (http://127.0.0.1:8787)
./run.sh up

# 2. Auto-configure local coding agents (Codex CLI & Pi Agent)
./run.sh connect all

# 3. Open the 90s Retro Protocol Inspector Dashboard
./run.sh dashboard
```

## Connect Your Coding Agent in One Line

- **Claude Code**:
  ```bash
  ANTHROPIC_BASE_URL="http://127.0.0.1:8787" ANTHROPIC_AUTH_TOKEN="claude" ANTHROPIC_API_KEY="claude" claude
  ```
- **Codex CLI** (after `./run.sh connect codex`):
  ```bash
  codex -c model_provider=fakellm
  ```
- **Pi Agent** (after `./run.sh connect pi`):
  ```bash
  pi --provider fakellm --model fake-model
  ```

See [AGENT.md](./AGENT.md) for the full universal integration guide across machines, troubleshooting, and architecture details.
