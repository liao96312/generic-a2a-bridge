# 通用 A2A Bridge 模板

**语言：** [English](README.md) | 简体中文

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-compatible-009688?logo=fastapi&logoColor=white)
![A2A](https://img.shields.io/badge/A2A-Bridge-6C63FF)

一个干净、可复用的 A2A 桥接模板，用于把 Agent 暴露成 A2A 风格的 HTTP 服务。它可以调用 OpenAI-compatible `/chat/completions` 服务，也可以接本地 Hermes-style `AIAgent`，同时保留配置、鉴权、历史记录、健康检查和 systemd 部署能力。

## 核心能力

- 标准 A2A 入口：`POST /tasks/send`
- 简单聊天入口：`POST /chat`
- Agent Card：`GET /.well-known/agent.json`
- 健康检查：`GET /health`
- 基础指标：`GET /metrics`
- 清空会话：`POST /reset`
- OpenAI-compatible chat completion 后端
- Hermes-style 本地 `AIAgent` 后端
- 按 `sender` 保存多会话历史
- 可选 Bearer Token 鉴权
- 支持配置文件和环境变量两种模式

## 系统架构

```mermaid
flowchart LR
  Client["A2A / Chat 客户端"] --> API["Bridge HTTP API"]
  API --> Auth["可选 Bearer 鉴权"]
  Auth --> Runtime{"运行时"}
  Runtime --> OpenAI["OpenAI-compatible API"]
  Runtime --> Hermes["本地 Hermes Agent"]
  API --> History["按 sender 隔离的历史"]
```

## 快速启动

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

## 调用示例

简单聊天：

```bash
curl -X POST http://127.0.0.1:9001/chat \
  -H "Content-Type: application/json" \
  -d '{"sender":"demo","message":"你好，请介绍一下你自己"}'
```

标准 A2A 调用：

```bash
curl -X POST http://127.0.0.1:9001/tasks/send \
  -H "Content-Type: application/json" \
  -d '{
    "id": "task-1",
    "sender": {"id": "demo"},
    "message": {
      "parts": [{"type": "text", "text": "你好"}]
    }
  }'
```

启用鉴权后：

```bash
curl -X POST http://127.0.0.1:9001/chat \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer replace-with-private-token" \
  -d '{"sender":"demo","message":"ping"}'
```

## 配置文件方式

```bash
mkdir -p ~/.config/a2a-bridge
cp a2a-bridge.config.example.json ~/.config/a2a-bridge/config.json
```

把真实模型地址、模型名和密钥写入私有 `config.json` 或私有 `.env` 文件。环境变量优先级高于配置文件：

```bash
export A2A_CONFIG_PATH="$HOME/.config/a2a-bridge/config.json"
export LLM_MODEL="another-model"
python3 generic_a2a_bridge.py
```

## 部署成服务

```bash
mkdir -p ~/.config/systemd/user ~/.config/a2a-bridge
cp generic-a2a.service.example ~/.config/systemd/user/generic-a2a.service
cp a2a-bridge.config.example.json ~/.config/a2a-bridge/config.json
cp a2a-bridge.env.example ~/.config/a2a-bridge/a2a-bridge.env

systemctl --user daemon-reload
systemctl --user enable --now generic-a2a.service
systemctl --user status generic-a2a.service
```

## 扩展方式

- 新增一个 agent：复制 service 文件，改 `A2A_AGENT_SLUG`、`A2A_AGENT_NAME`、端口和模型配置。
- 更换模型供应商：只改 `LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY`。
- 加公网访问：建议放在反向代理后面，并启用 HTTPS、访问控制和 `A2A_AUTH_TOKEN`。
- 接本地 Hermes-style agent：设置 `A2A_RUNTIME=hermes`，并配置 `AGENT_PROJECT_DIR` 和 `AGENT_CONFIG_PATH`。

## 安全说明

- `/health` 和 `/metrics` 不返回 API key。
- 日志只记录 agent、sender、字符数和历史长度。
- 会话历史默认保存在 `~/.a2a-bridge/history.json`。
- 每日简要记忆默认保存在 `~/.a2a-bridge/memory/`。
- 真实密钥只放在私有配置或私有环境变量文件里。

## 验证

```bash
python -m py_compile generic_a2a_bridge.py
```

## 目录结构

```text
generic_a2a_bridge.py            Bridge 服务与运行时适配
a2a-bridge.config.example.json   JSON 配置示例
a2a-bridge.env.example           环境变量示例
generic-a2a.service.example      systemd 用户服务模板
```

## 当前状态

这是一个可复用的单文件 Bridge 基线，适合本地运行或放在反向代理之后；公网暴露前应补齐生产级 TLS 和访问控制。
