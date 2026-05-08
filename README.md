# 通用 A2A Bridge 模板

这是一版干净、可复用的 A2A 桥接模板。仓库内只保留占位符，不包含真实服务器地址、账号、密码、API key、机器人 token 或私有配置。

## 文件

- `generic_a2a_bridge.py`：通用 A2A 服务主程序
- `a2a-bridge.config.example.json`：集中配置示例，适合复制成私有配置
- `a2a-bridge.env.example`：环境变量示例，适合 systemd 的 `EnvironmentFile`
- `generic-a2a.service.example`：systemd user service 示例
- `requirements.txt`：最小 Python 依赖

## 能力

- 标准 A2A：`POST /tasks/send`
- 简单聊天：`POST /chat`
- Agent Card：`GET /.well-known/agent.json`
- 健康检查：`GET /health`
- 基础指标：`GET /metrics`
- 清空某个会话：`POST /reset`
- 支持 OpenAI-compatible `/chat/completions`
- 支持 Hermes-style 本地 `AIAgent`
- 支持按 `sender` 保存多会话历史
- 支持可选 Bearer Token 鉴权
- 支持配置文件和环境变量双模式

## 最快启动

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

## 简单调用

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

如果启用了 `A2A_AUTH_TOKEN`：

```bash
curl -X POST http://127.0.0.1:9001/chat \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer replace-with-private-token" \
  -d '{"sender":"demo","message":"ping"}'
```

## 配置文件方式

复制示例文件：

```bash
mkdir -p ~/.config/a2a-bridge
cp a2a-bridge.config.example.json ~/.config/a2a-bridge/config.json
```

然后把真实模型地址、模型名和密钥写入你的私有 `config.json` 或私有 `.env` 文件。不要把真实密钥提交到 GitHub。

环境变量优先级高于配置文件，适合临时覆盖：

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

- 新增一个 agent：复制 service 文件，改 `A2A_AGENT_SLUG`、`A2A_AGENT_NAME`、端口和私有模型配置。
- 换模型供应商：只改 `LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY`。
- 加公网访问：建议放在反向代理后面，并启用 HTTPS、访问控制和 `A2A_AUTH_TOKEN`。
- 接本地 Hermes-style agent：设置 `A2A_RUNTIME=hermes`，并配置 `AGENT_PROJECT_DIR` 和 `AGENT_CONFIG_PATH`。

## 安全说明

- `/health` 和 `/metrics` 不返回 API key。
- 日志只打印 agent、sender、字符数和历史长度。
- 会话历史默认保存在 `~/.a2a-bridge/history.json`。
- 每日简要交流记录默认保存在 `~/.a2a-bridge/memory/`。
- 真实密钥只放在私有配置或私有环境变量文件里。
