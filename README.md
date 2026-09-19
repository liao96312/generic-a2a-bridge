# Generic A2A Bridge

**Language:** English | [简体中文](README.zh-CN.md)

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-compatible-009688?logo=fastapi&logoColor=white)
![A2A](https://img.shields.io/badge/A2A-Bridge-6C63FF)

A clean, reusable bridge template for exposing an agent through A2A-style HTTP endpoints. It can call an OpenAI-compatible `/chat/completions` service or a local Hermes-style `AIAgent`, while keeping config, auth, history, health checks, and systemd deployment simple.

## Features

- Standard A2A entry: `POST /tasks/send`
- Simple chat entry: `POST /chat`
- Agent card: `GET /.well-known/agent.json`
- Health check: `GET /health`
- Basic metrics: `GET /metrics`
- Session reset: `POST /reset`
- OpenAI-compatible chat completion backend
- Hermes-style local `AIAgent` backend
- Multi-session history by `sender`
- Optional Bearer Token auth
- Config file and environment-variable modes

## Architecture

```mermaid
flowchart LR
  Client["A2A / Chat Client"] --> API["Bridge HTTP API"]
  API --> Auth["Optional Bearer Auth"]
  Auth --> Runtime{"Runtime"}
  Runtime --> OpenAI["OpenAI-compatible API"]
  Runtime --> Hermes["Local Hermes Agent"]
  API --> History["Per-sender History"]
```

## Quick Start

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt

export A2A_RUNTIME=openai
export A2A_PORT=9001
export A2A_AGENT_SLUG=my-agent
export A2A_AGENT_NAME="My Agent"
export LLM_PROVIDER=openai-compatible
export LLM_BASE_URL="https://provider.example.com/v1"
export LLM_MODEL="model-id"
export LLM_API_KEY="replace-with-private-key"

python3 generic_a2a_bridge.py
```

## API Examples

Simple chat:

```bash
curl -X POST http://127.0.0.1:9001/chat \
  -H "Content-Type: application/json" \
  -d '{"sender":"demo","message":"Hello, introduce yourself."}'
```

Standard A2A call:

```bash
curl -X POST http://127.0.0.1:9001/tasks/send \
  -H "Content-Type: application/json" \
  -d '{
    "id": "task-1",
    "sender": {"id": "demo"},
    "message": {
      "parts": [{"type": "text", "text": "Hello"}]
    }
  }'
```

With auth:

```bash
curl -X POST http://127.0.0.1:9001/chat \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer replace-with-private-token" \
  -d '{"sender":"demo","message":"ping"}'
```

## Config File Mode

```bash
mkdir -p ~/.config/a2a-bridge
cp a2a-bridge.config.example.json ~/.config/a2a-bridge/config.json
```

Put real model URLs, model names, and secrets in your private `config.json` or private `.env` file. Environment variables override config-file values:

```bash
export A2A_CONFIG_PATH="$HOME/.config/a2a-bridge/config.json"
export LLM_MODEL="another-model"
python3 generic_a2a_bridge.py
```

## Run As A Service

```bash
mkdir -p ~/.config/systemd/user ~/.config/a2a-bridge
cp generic-a2a.service.example ~/.config/systemd/user/generic-a2a.service
cp a2a-bridge.config.example.json ~/.config/a2a-bridge/config.json
cp a2a-bridge.env.example ~/.config/a2a-bridge/a2a-bridge.env

systemctl --user daemon-reload
systemctl --user enable --now generic-a2a.service
systemctl --user status generic-a2a.service
```

## Extension Points

- Add another agent: copy the service file and change `A2A_AGENT_SLUG`, `A2A_AGENT_NAME`, port, and model config.
- Change model provider: update `LLM_BASE_URL`, `LLM_MODEL`, and `LLM_API_KEY`.
- Expose publicly: place it behind a reverse proxy and enable HTTPS, access control, and `A2A_AUTH_TOKEN`.
- Use a local Hermes-style agent: set `A2A_RUNTIME=hermes`, `AGENT_PROJECT_DIR`, and `AGENT_CONFIG_PATH`.

## Safety Notes

- `/health` and `/metrics` never return API keys.
- Logs only include agent, sender, character count, and history length.
- Conversation history defaults to `~/.a2a-bridge/history.json`.
- Daily memory summaries default to `~/.a2a-bridge/memory/`.
- Real secrets should stay in private config or private environment files.

## Verification

```bash
python -m py_compile generic_a2a_bridge.py
```

## Repository Layout

```text
generic_a2a_bridge.py            Bridge server and runtime adapters
a2a-bridge.config.example.json   Example JSON configuration
a2a-bridge.env.example           Example environment configuration
generic-a2a.service.example      systemd user-service template
```

## Status

This is a reusable, single-file bridge baseline for local or reverse-proxied deployments. Add production TLS and access control before exposing it publicly.
