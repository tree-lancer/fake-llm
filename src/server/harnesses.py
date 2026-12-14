"""Extensible catalog of AI coding harnesses, CLI agents, IDE extensions, and SDKs."""

import json
import re
import shutil
from pathlib import Path


HARNESS_CATALOG = (
    {
        "id": "claude",
        "name": "Claude Code",
        "category": "CLI Agent",
        "protocol": "anthropic (/v1/messages)",
        "binary": "claude",
        "auto_setup": False,
        "config_path": "~/.claude/settings.json",
        "command_template": 'ANTHROPIC_BASE_URL="{root}" ANTHROPIC_AUTH_TOKEN="claude" ANTHROPIC_API_KEY="claude" claude',
        "notes": "Supports streaming SSE, count_tokens, and multi-turn tool use.",
    },
    {
        "id": "codex",
        "name": "OpenAI Codex CLI",
        "category": "CLI Agent",
        "protocol": "openai (/v1/responses)",
        "binary": "codex",
        "auto_setup": True,
        "config_path": "~/.codex/config.toml",
        "command_template": "codex -c model_provider=fakellm",
        "notes": "Requires custom model_provider to bypass ChatGPT OAuth lock.",
    },
    {
        "id": "pi",
        "name": "Pi Coding Agent",
        "category": "CLI Agent",
        "protocol": "openai (/v1/chat/completions)",
        "binary": "pi",
        "auto_setup": True,
        "config_path": "~/.pi/agent/models.json",
        "command_template": "pi --provider fakellm --model fake-model",
        "notes": "Registers 'fakellm' provider in ~/.pi/agent/models.json.",
    },
    {
        "id": "aider",
        "name": "Aider",
        "category": "CLI Agent",
        "protocol": "openai (/v1/chat/completions)",
        "binary": "aider",
        "auto_setup": False,
        "config_path": "~/.aider.conf.yml",
        "command_template": 'OPENAI_API_BASE="{v1}" OPENAI_API_KEY="aider" aider --model openai/gpt-4o',
        "notes": "Uses LiteLLM openai/ prefix with OPENAI_API_BASE.",
    },
    {
        "id": "opencode",
        "name": "OpenCode",
        "category": "CLI Agent",
        "protocol": "openai (/v1/chat/completions)",
        "binary": "opencode",
        "auto_setup": False,
        "config_path": "~/.config/opencode/opencode.json",
        "command_template": 'OPENAI_BASE_URL="{v1}" OPENAI_API_KEY="opencode" opencode',
        "notes": "OpenAI-compatible provider endpoint.",
    },
    {
        "id": "goose",
        "name": "Block Goose",
        "category": "CLI Agent",
        "protocol": "openai (/v1/chat/completions)",
        "binary": "goose",
        "auto_setup": False,
        "config_path": "~/.config/goose/config.yaml",
        "command_template": 'GOOSE_PROVIDER="openai" OPENAI_HOST="{root}" OPENAI_API_KEY="goose" goose',
        "notes": "Supports OpenAI and Anthropic provider backends.",
    },
    {
        "id": "gemini",
        "name": "Google Gemini CLI",
        "category": "CLI Agent",
        "protocol": "google (/v1beta/models/*:generateContent)",
        "binary": "gemini",
        "auto_setup": False,
        "config_path": "~/.gemini/settings.json",
        "command_template": 'GOOGLE_GEMINI_BASE_URL="{root}" GEMINI_API_KEY="gemini" gemini',
        "notes": "Supports native Gemini generateContent and streamGenerateContent.",
    },
    {
        "id": "openclaw",
        "name": "OpenClaw",
        "category": "CLI Agent",
        "protocol": "openai / anthropic",
        "binary": "openclaw",
        "auto_setup": False,
        "config_path": "~/.openclaw/openclaw.json",
        "command_template": 'OPENAI_BASE_URL="{v1}" OPENAI_API_KEY="openclaw" openclaw',
        "notes": "Compatible with OpenAI and Anthropic endpoints.",
    },
    {
        "id": "continue",
        "name": "Continue.dev",
        "category": "IDE Extension",
        "protocol": "openai (/v1/chat/completions)",
        "binary": None,
        "auto_setup": True,
        "config_path": "~/.continue/config.json",
        "command_template": 'Set apiBase="{v1}" and apiKey="continue" in ~/.continue/config.json',
        "notes": "VS Code / JetBrains extension.",
    },
    {
        "id": "cline",
        "name": "Cline / Roo Code",
        "category": "IDE Extension",
        "protocol": "openai / anthropic",
        "binary": None,
        "auto_setup": False,
        "config_path": "VS Code Settings",
        "command_template": 'Provider: "OpenAI Compatible", Base URL: "{v1}", API Key: "cline"',
        "notes": "Also supports Anthropic provider with Base URL '{root}'.",
    },
    {
        "id": "cursor",
        "name": "Cursor",
        "category": "IDE",
        "protocol": "openai (/v1/chat/completions)",
        "binary": "cursor",
        "auto_setup": False,
        "config_path": "Cursor Settings > Models",
        "command_template": 'Override OpenAI Base URL: "{v1}", API Key: "cursor"',
        "notes": "Note: Cursor cloud proxy requires public tunnel unless local mode is used.",
    },
    {
        "id": "openai-sdk",
        "name": "OpenAI Python / TS SDK",
        "category": "SDK",
        "protocol": "openai (/v1/chat/completions, /v1/responses)",
        "binary": None,
        "auto_setup": False,
        "config_path": "Environment Variables",
        "command_template": 'OPENAI_BASE_URL="{v1}" OPENAI_API_KEY="sdk"',
        "notes": "Drop-in compatible with LangChain, LlamaIndex, AutoGen, CrewAI.",
    },
    {
        "id": "anthropic-sdk",
        "name": "Anthropic Python / TS SDK",
        "category": "SDK",
        "protocol": "anthropic (/v1/messages)",
        "binary": None,
        "auto_setup": False,
        "config_path": "Environment Variables",
        "command_template": 'ANTHROPIC_BASE_URL="{root}" ANTHROPIC_API_KEY="sdk"',
        "notes": "Drop-in compatible with Anthropic Messages & count_tokens.",
    },
)


def list_harnesses(base_url="http://127.0.0.1:8787"):
    root = base_url.rstrip("/")
    if root.endswith("/v1"):
        root = root[:-3]
    v1 = f"{root}/v1"
    result = []
    for item in HARNESS_CATALOG:
        binary = item["binary"]
        installed = bool(shutil.which(binary)) if binary else None
        result.append(
            {
                **item,
                "installed": installed,
                "command": item["command_template"].format(root=root, v1=v1),
            }
        )
    return result


def get_harness(harness_id, base_url="http://127.0.0.1:8787"):
    for item in list_harnesses(base_url):
        if item["id"] == harness_id:
            return item
    return None


def configure_codex(base_url="http://127.0.0.1:8787", key_name="codex"):
    root = base_url.rstrip("/")
    v1 = root if root.endswith("/v1") else f"{root}/v1"
    cfg_path = Path.home() / ".codex" / "config.toml"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    text = cfg_path.read_text(encoding="utf-8", errors="replace") if cfg_path.exists() else ""
    block = f'\n[model_providers.fakellm]\nname = "FakeLLM"\nbase_url = "{v1}"\nwire_api = "responses"\n'
    if "[model_providers.fakellm]" not in text:
        text = text.rstrip() + "\n" + block
        cfg_path.write_text(text, encoding="utf-8")
    return cfg_path


def configure_pi(base_url="http://127.0.0.1:8787", key_name="pi"):
    root = base_url.rstrip("/")
    v1 = root if root.endswith("/v1") else f"{root}/v1"
    models_path = Path.home() / ".pi" / "agent" / "models.json"
    models_path.parent.mkdir(parents=True, exist_ok=True)
    data = {"providers": {}}
    if models_path.exists():
        raw = models_path.read_text(encoding="utf-8", errors="replace")
        cleaned = re.sub(r"^\s*//.*$", "", raw, flags=re.MULTILINE).strip()
        try:
            parsed = json.loads(cleaned or "{}")
            if isinstance(parsed, dict):
                data = parsed
        except Exception:
            pass
    providers = data.setdefault("providers", {})
    providers["fakellm"] = {
        "baseUrl": v1,
        "apiKey": key_name,
        "api": "openai-completions",
        "models": [
            {"id": "fake-model", "name": "FakeLLM Capture"},
            {"id": "gpt-4o", "name": "FakeLLM GPT-4o"},
            {"id": "claude-sonnet-4-20250514", "name": "FakeLLM Claude Sonnet"},
        ],
    }
    models_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return models_path


def configure_continue(base_url="http://127.0.0.1:8787", key_name="continue"):
    root = base_url.rstrip("/")
    v1 = root if root.endswith("/v1") else f"{root}/v1"
    cfg_path = Path.home() / ".continue" / "config.json"
    if not cfg_path.parent.exists():
        return None
    data = {}
    if cfg_path.exists():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8", errors="replace") or "{}")
        except Exception:
            data = {}
    models = data.setdefault("models", [])
    if not any(isinstance(m, dict) and m.get("title") == "FakeLLM Capture" for m in models):
        models.append(
            {
                "title": "FakeLLM Capture",
                "provider": "openai",
                "model": "gpt-4o",
                "apiBase": v1,
                "apiKey": key_name,
            }
        )
        cfg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return cfg_path


def connect_harness(harness_id, base_url="http://127.0.0.1:8787", key_name=None):
    info = get_harness(harness_id, base_url)
    if not info:
        return None
    kname = key_name or harness_id
    configured_path = None
    if harness_id == "codex":
        configured_path = configure_codex(base_url, kname)
    elif harness_id == "pi":
        configured_path = configure_pi(base_url, kname)
    elif harness_id == "continue":
        configured_path = configure_continue(base_url, kname)
    return {
        **info,
        "configured_path": str(configured_path) if configured_path else None,
    }

