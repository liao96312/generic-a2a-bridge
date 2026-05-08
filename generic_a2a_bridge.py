#!/usr/bin/env python3
"""
Generic A2A bridge.

Endpoints:
- GET  /                         Endpoint summary
- GET  /health                   Readiness and model summary
- GET  /.well-known/agent.json   A2A agent card
- POST /tasks/send               Standard A2A task send
- POST /chat                     Simple chat: {"message": "...", "sender": "..."}
- POST /reset                    Clear one sender's conversation history

Runtime modes:
- A2A_RUNTIME=openai   Calls an OpenAI-compatible chat/completions endpoint.
- A2A_RUNTIME=hermes   Calls a local Hermes-style AIAgent from AGENT_PROJECT_DIR.

No secrets are stored in this file. Configure credentials with environment
variables or a private runtime config file.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from aiohttp import web


HOME = Path(os.path.expanduser("~"))
DEFAULT_CONFIG_PATH = HOME / ".config" / "a2a-bridge" / "config.json"
CONFIG_PATH = Path(os.getenv("A2A_CONFIG_PATH", str(DEFAULT_CONFIG_PATH)))


def load_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        return {}
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        print(f"[A2A] warning: failed to load config {CONFIG_PATH}: {exc}", flush=True)
        return {}


CONFIG = load_config()


def cfg(*path: str, default: Any = None) -> Any:
    current: Any = CONFIG
    for key in path:
        if not isinstance(current, dict) or key not in current:
            return default
        current = current[key]
    return current


def env_str(name: str, *path: str, default: str = "") -> str:
    value = os.getenv(name)
    if value is None:
        value = cfg(*path, default=default)
    return str(value) if value is not None else default


def env_int(name: str, *path: str, default: int) -> int:
    raw = env_str(name, *path, default=str(default))
    try:
        return int(raw)
    except (TypeError, ValueError):
        print(f"[A2A] warning: invalid integer for {name}: {raw!r}; using {default}", flush=True)
        return default


def env_bool(name: str, *path: str, default: bool = False) -> bool:
    raw = env_str(name, *path, default=str(default)).strip().lower()
    return raw in {"1", "true", "yes", "on"}


def env_path(name: str, *path: str, default: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(env_str(name, *path, default=default))))


A2A_HOME = env_path("A2A_HOME", "storage", "home", default=str(HOME / ".a2a-bridge"))
HISTORY_PATH = env_path("A2A_HISTORY_PATH", "storage", "history_path", default=str(A2A_HOME / "history.json"))
MEMORY_DIR = env_path("A2A_MEMORY_DIR", "storage", "memory_dir", default=str(A2A_HOME / "memory"))

AGENT_SLUG = env_str("A2A_AGENT_SLUG", "agent", "slug", default="generic-a2a")
AGENT_NAME = env_str("A2A_AGENT_NAME", "agent", "name", default="Generic A2A Agent")
AGENT_DESCRIPTION = env_str(
    "A2A_AGENT_DESCRIPTION",
    "agent",
    "description",
    default="A generic A2A bridge for chat-capable agents.",
)
AGENT_VERSION = env_str("A2A_AGENT_VERSION", "agent", "version", default="1.1.0")
PUBLIC_URL = env_str("A2A_PUBLIC_URL", "server", "public_url", default="")
HOST = env_str("A2A_HOST", "server", "host", default="0.0.0.0")
PORT = env_int("A2A_PORT", "server", "port", default=9001)
MAX_HISTORY_MESSAGES = env_int("A2A_MAX_HISTORY_MESSAGES", "storage", "max_history_messages", default=100)
MAX_ITERATIONS = env_int("A2A_MAX_ITERATIONS", "runtime", "max_iterations", default=50)
REQUEST_TIMEOUT_SECONDS = env_int("A2A_REQUEST_TIMEOUT_SECONDS", "runtime", "request_timeout_seconds", default=180)
CLIENT_MAX_SIZE_MB = env_int("A2A_CLIENT_MAX_SIZE_MB", "server", "client_max_size_mb", default=2)
CORS_ORIGIN = env_str("A2A_CORS_ORIGIN", "server", "cors_origin", default="*")
AUTH_TOKEN = env_str("A2A_AUTH_TOKEN", "security", "auth_token", default="")
AUTH_PROTECT_READS = env_bool("A2A_AUTH_PROTECT_READS", "security", "protect_reads", default=False)

HISTORY_LOCK = threading.RLock()
MEMORY_LOCK = threading.Lock()
STARTED_AT = datetime.now(timezone.utc)
METRICS_LOCK = threading.Lock()
METRICS = {
    "requests": 0,
    "successes": 0,
    "failures": 0,
    "last_success_at": "",
    "last_failure_at": "",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def load_history() -> dict[str, list[dict[str, str]]]:
    if not HISTORY_PATH.exists():
        return {}
    try:
        data = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        print(f"[A2A] warning: failed to load history: {exc}", flush=True)
        return {}


def save_history(history: dict[str, list[dict[str, str]]]) -> None:
    with HISTORY_LOCK:
        HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = HISTORY_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(HISTORY_PATH)


def persist_exchange(partner_id: str, incoming: str, outgoing: str) -> None:
    try:
        MEMORY_DIR.mkdir(parents=True, exist_ok=True)
        mem_file = MEMORY_DIR / f"{datetime.now().strftime('%Y-%m-%d')}.md"
        with MEMORY_LOCK:
            with mem_file.open("a", encoding="utf-8") as f:
                f.write(f"- A2A <-> {partner_id}\n")
                f.write(f"  - received: {incoming[:500]}\n")
                f.write(f"  - replied: {outgoing[:500]}\n\n")
    except Exception as exc:
        print(f"[A2A] warning: failed to persist exchange: {exc}", flush=True)


def json_error(message: str, status: int = 400, **extra: Any) -> web.Response:
    return web.json_response({"ok": False, "error": message, **extra}, status=status)


def record_metric(name: str) -> None:
    with METRICS_LOCK:
        if name in METRICS and isinstance(METRICS[name], int):
            METRICS[name] += 1
        if name == "successes":
            METRICS["last_success_at"] = utc_now()
        if name == "failures":
            METRICS["last_failure_at"] = utc_now()


def safe_model_summary(summary: dict[str, str]) -> dict[str, str]:
    hidden = {"api_key", "token", "secret", "password"}
    return {key: value for key, value in summary.items() if key.lower() not in hidden}


def is_authorized(request: web.Request) -> bool:
    if not AUTH_TOKEN:
        return True
    header = request.headers.get("Authorization", "")
    if header == f"Bearer {AUTH_TOKEN}":
        return True
    if request.headers.get("X-A2A-Token", "") == AUTH_TOKEN:
        return True
    return False


def extract_text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                value = item.get("text") or item.get("content") or ""
                if value:
                    parts.append(str(value))
        return "\n".join(parts).strip()
    return ""


def extract_user_text(body: dict[str, Any]) -> str:
    if isinstance(body.get("text"), str):
        return body["text"].strip()
    if isinstance(body.get("prompt"), str):
        return body["prompt"].strip()
    if isinstance(body.get("input"), str):
        return body["input"].strip()
    if isinstance(body.get("input"), dict):
        text = extract_text_from_content(body["input"].get("content"))
        if text:
            return text
    params = body.get("params") if isinstance(body.get("params"), dict) else {}
    if isinstance(params.get("message"), str):
        return params["message"].strip()
    if isinstance(params.get("text"), str):
        return params["text"].strip()

    message = body.get("message")
    if isinstance(message, str):
        return message.strip()
    if isinstance(message, dict):
        if isinstance(message.get("parts"), list):
            parts = [
                p.get("text", "")
                for p in message["parts"]
                if isinstance(p, dict) and p.get("type") in ("text", None)
            ]
            return "\n".join(str(p) for p in parts if p).strip()
        return extract_text_from_content(message.get("content"))

    messages = body.get("messages")
    if isinstance(messages, list):
        for item in reversed(messages):
            if isinstance(item, dict) and item.get("role") in ("user", None):
                text = extract_text_from_content(item.get("content"))
                if text:
                    return text
    return ""


def sender_id(body: dict[str, Any]) -> str:
    sender = body.get("sender")
    if isinstance(sender, str) and sender.strip():
        return sender.strip()
    if isinstance(sender, dict):
        for key in ("id", "name", "user", "userid"):
            value = sender.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()

    metadata = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}
    for key in ("conversation_id", "conversationId", "thread_id", "threadId", "sender_id", "senderId"):
        value = metadata.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "default"


def memory_context(body: dict[str, Any]) -> str:
    if isinstance(body.get("memory_context"), str):
        return body["memory_context"].strip()
    metadata = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}
    value = metadata.get("memory_context") or metadata.get("memoryContext")
    return value.strip() if isinstance(value, str) else ""


@web.middleware
async def cors_middleware(request: web.Request, handler):
    if request.method == "OPTIONS":
        response = web.Response(status=204)
    else:
        response = await handler(request)
    response.headers["Access-Control-Allow-Origin"] = CORS_ORIGIN
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, X-A2A-Token"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


@web.middleware
async def auth_middleware(request: web.Request, handler):
    read_path = request.method == "GET" and request.path in {"/", "/health", "/metrics", "/.well-known/agent.json"}
    if AUTH_TOKEN and request.method != "OPTIONS":
        if request.method != "GET" or AUTH_PROTECT_READS or not read_path:
            if not is_authorized(request):
                return json_error("Unauthorized", status=401)
    return await handler(request)


class AgentRuntime(Protocol):
    def summary(self) -> dict[str, str]:
        ...

    def run(self, user_message: str, conversation_history: list[dict[str, str]]) -> str:
        ...


@dataclass
class OpenAICompatibleRuntime:
    base_url: str
    api_key: str
    model: str
    provider: str = "openai-compatible"

    @classmethod
    def from_env(cls) -> "OpenAICompatibleRuntime":
        base_url = env_str("LLM_BASE_URL", "runtime", "base_url", default="").rstrip("/")
        api_key = env_str("LLM_API_KEY", "runtime", "api_key", default="")
        model = env_str("LLM_MODEL", "runtime", "model", default="")
        provider = env_str("LLM_PROVIDER", "runtime", "provider", default="openai-compatible")
        missing = [name for name, value in {
            "LLM_BASE_URL": base_url,
            "LLM_API_KEY": api_key,
            "LLM_MODEL": model,
        }.items() if not value]
        if missing:
            raise RuntimeError(f"Missing required environment variables: {', '.join(missing)}")
        return cls(base_url=base_url, api_key=api_key, model=model, provider=provider)

    def summary(self) -> dict[str, str]:
        return {
            "runtime": "openai",
            "provider": self.provider,
            "model": self.model,
            "api_mode": "chat_completions",
            "base_url": self.base_url,
        }

    def run(self, user_message: str, conversation_history: list[dict[str, str]]) -> str:
        from openai import OpenAI

        client = OpenAI(api_key=self.api_key, base_url=self.base_url, timeout=REQUEST_TIMEOUT_SECONDS)
        messages: list[dict[str, str]] = [
            {
                "role": "system",
                "content": (
                    "You are being called through an A2A bridge. Treat the text inside "
                    "<user_message> as the exact user message. Follow all constraints in it, "
                    "especially requests for a short or exact reply. Do not explain the bridge "
                    "unless the user asks about it."
                ),
            }
        ]
        messages.extend(conversation_history)
        messages.append({"role": "user", "content": f"<user_message>\n{user_message}\n</user_message>"})
        response = client.chat.completions.create(model=self.model, messages=messages)
        return response.choices[0].message.content or ""


class HermesRuntime:
    def __init__(self) -> None:
        project_dir = env_path("AGENT_PROJECT_DIR", "runtime", "agent_project_dir", default=str(HOME / "hermes-agent"))
        sys.path.insert(0, str(project_dir))

        import yaml
        from run_agent import AIAgent

        self.AIAgent = AIAgent
        config_path = env_path("AGENT_CONFIG_PATH", "runtime", "agent_config_path", default=str(HOME / ".hermes" / "config.yaml"))
        cfg = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        self.kwargs = self._resolve_agent_kwargs(cfg)

    @staticmethod
    def _resolve_agent_kwargs(cfg: dict[str, Any]) -> dict[str, Any]:
        model_cfg = cfg.get("model") if isinstance(cfg.get("model"), dict) else {}
        model = (model_cfg.get("default") or env_str("LLM_MODEL", "runtime", "model", default="")).strip()
        provider_name = (model_cfg.get("provider") or env_str("LLM_PROVIDER", "runtime", "provider", default="")).strip()
        if not provider_name and "/" in model:
            provider_name, model = model.split("/", 1)

        custom = cfg.get("custom_providers", [])
        provider_cfg = None
        for entry in custom if isinstance(custom, list) else []:
            if isinstance(entry, dict) and entry.get("name") == provider_name:
                provider_cfg = entry
                break
        if provider_cfg is None:
            provider_cfg = {
                "name": provider_name or env_str("LLM_PROVIDER", "runtime", "provider", default="custom"),
                "base_url": model_cfg.get("base_url") or env_str("LLM_BASE_URL", "runtime", "base_url", default=""),
                "api_key": model_cfg.get("api_key") or env_str("LLM_API_KEY", "runtime", "api_key", default=""),
                "api_mode": model_cfg.get("api_mode") or env_str("LLM_API_MODE", "runtime", "api_mode", default="chat_completions"),
                "model": model,
            }

        return {
            "base_url": provider_cfg.get("base_url") or model_cfg.get("base_url", ""),
            "api_key": provider_cfg.get("api_key") or model_cfg.get("api_key", ""),
            "provider": provider_cfg.get("name") or provider_name or "custom",
            "api_mode": provider_cfg.get("api_mode") or model_cfg.get("api_mode") or "chat_completions",
            "model": provider_cfg.get("model") or model,
        }

    def summary(self) -> dict[str, str]:
        return {
            "runtime": "hermes",
            "provider": str(self.kwargs.get("provider") or ""),
            "model": str(self.kwargs.get("model") or ""),
            "api_mode": str(self.kwargs.get("api_mode") or ""),
            "base_url": str(self.kwargs.get("base_url") or ""),
        }

    def run(self, user_message: str, conversation_history: list[dict[str, str]]) -> str:
        bridge_instruction = (
            "This request arrived through an A2A bridge. Treat the text inside "
            "<user_message> as the exact user message. Follow all constraints in it, "
            "especially requests for a short or exact reply. Do not explain the bridge "
            "unless the user asks about it."
        )
        final_user_message = f"{bridge_instruction}\n\n<user_message>\n{user_message}\n</user_message>"
        agent = self.AIAgent(
            **self.kwargs,
            max_iterations=MAX_ITERATIONS,
            quiet_mode=True,
            skip_memory=False,
            platform="a2a",
        )
        result = agent.run_conversation(
            user_message=final_user_message,
            conversation_history=conversation_history,
        )
        return result.get("final_response", "") if isinstance(result, dict) else str(result or "")


def build_runtime() -> AgentRuntime:
    runtime = env_str("A2A_RUNTIME", "runtime", "type", default="openai").strip().lower()
    if runtime == "openai":
        return OpenAICompatibleRuntime.from_env()
    if runtime == "hermes":
        return HermesRuntime()
    raise RuntimeError("A2A_RUNTIME must be 'openai' or 'hermes'")


class A2AServer:
    def __init__(self) -> None:
        self.runtime = build_runtime()
        self.history = load_history()

    async def index(self, request: web.Request) -> web.Response:
        return web.json_response(
            {
                "ok": True,
                "name": AGENT_NAME,
                "agent": AGENT_SLUG,
                "endpoints": {
                    "health": "GET /health",
                    "metrics": "GET /metrics",
                    "agent_card": "GET /.well-known/agent.json",
                    "a2a_task": "POST /tasks/send",
                    "simple_chat": "POST /chat",
                    "reset_history": "POST /reset",
                },
                "simple_chat_example": {"message": "hello", "sender": "tester"},
            }
        )

    async def health(self, request: web.Request) -> web.Response:
        with HISTORY_LOCK:
            conversations = len(self.history)
            messages = sum(len(v) for v in self.history.values() if isinstance(v, list))
        return web.json_response(
            {
                "ok": True,
                "agent": AGENT_SLUG,
                "name": AGENT_NAME,
                "version": AGENT_VERSION,
                "started_at": STARTED_AT.isoformat().replace("+00:00", "Z"),
                "now": utc_now(),
                "model": safe_model_summary(self.runtime.summary()),
                "history": {
                    "conversations": conversations,
                    "messages": messages,
                    "path": str(HISTORY_PATH),
                },
                "config": {
                    "path": str(CONFIG_PATH),
                    "loaded": bool(CONFIG),
                    "auth_enabled": bool(AUTH_TOKEN),
                },
            }
        )

    async def metrics(self, request: web.Request) -> web.Response:
        with METRICS_LOCK:
            metrics = dict(METRICS)
        with HISTORY_LOCK:
            metrics["history_conversations"] = len(self.history)
            metrics["history_messages"] = sum(len(v) for v in self.history.values() if isinstance(v, list))
        return web.json_response({"ok": True, "agent": AGENT_SLUG, "metrics": metrics})

    async def agent_json(self, request: web.Request) -> web.Response:
        host = request.headers.get("Host", f"127.0.0.1:{PORT}")
        base_url = PUBLIC_URL.rstrip("/") if PUBLIC_URL else f"http://{host}"
        return web.json_response(
            {
                "name": AGENT_SLUG,
                "description": AGENT_DESCRIPTION,
                "url": f"{base_url}/",
                "version": AGENT_VERSION,
                "capabilities": {"streaming": False, "pushNotifications": False},
                "defaultInputModes": ["text"],
                "defaultOutputModes": ["text"],
                "skills": [
                    {
                        "id": "chat",
                        "name": AGENT_NAME,
                        "description": "General conversation through the configured runtime.",
                        "tags": ["chat", "tools", "a2a"],
                    }
                ],
            }
        )

    async def tasks_send(self, request: web.Request) -> web.Response:
        started = time.monotonic()
        record_metric("requests")
        try:
            body = await request.json()
        except json.JSONDecodeError as exc:
            record_metric("failures")
            return json_error(f"Invalid JSON: {exc}")
        if not isinstance(body, dict):
            record_metric("failures")
            return json_error("JSON body must be an object")

        text = extract_user_text(body)
        if not text:
            record_metric("failures")
            return json_error("No text content found. Use message/text/prompt or A2A message.parts[].text.")

        task_id = body.get("id") or str(uuid.uuid4())
        partner_id = sender_id(body)
        try:
            reply = await self._run_async(
                partner_id,
                text,
                memory_ctx=memory_context(body),
                reset=bool(body.get("reset")),
            )
        except Exception as exc:
            import traceback

            traceback.print_exc()
            record_metric("failures")
            return web.json_response(
                {
                    "id": task_id,
                    "status": {"state": "failed"},
                    "error": str(exc),
                    "metadata": {"agent": AGENT_SLUG, "createdAt": utc_now()},
                },
                status=500,
            )

        record_metric("successes")
        return web.json_response(
            {
                "id": task_id,
                "status": {"state": "completed"},
                "artifacts": [{"parts": [{"type": "text", "text": reply or "(empty response)"}]}],
                "metadata": {
                    "agent": AGENT_SLUG,
                    "sender": partner_id,
                    "createdAt": utc_now(),
                    "durationMs": round((time.monotonic() - started) * 1000),
                },
            }
        )

    async def chat(self, request: web.Request) -> web.Response:
        started = time.monotonic()
        record_metric("requests")
        try:
            body = await request.json()
        except json.JSONDecodeError as exc:
            record_metric("failures")
            return json_error(f"Invalid JSON: {exc}")
        if not isinstance(body, dict):
            record_metric("failures")
            return json_error("JSON body must be an object")

        text = extract_user_text(body)
        if not text:
            record_metric("failures")
            return json_error("No message found. Example: {'message': 'hello', 'sender': 'me'}")

        partner_id = sender_id(body)
        try:
            reply = await self._run_async(
                partner_id,
                text,
                memory_ctx=memory_context(body),
                reset=bool(body.get("reset")),
            )
        except Exception as exc:
            import traceback

            traceback.print_exc()
            record_metric("failures")
            return json_error(str(exc), status=500, agent=AGENT_SLUG)

        record_metric("successes")
        return web.json_response(
            {
                "ok": True,
                "agent": AGENT_SLUG,
                "sender": partner_id,
                "reply": reply,
                "model": safe_model_summary(self.runtime.summary()),
                "created_at": utc_now(),
                "duration_ms": round((time.monotonic() - started) * 1000),
            }
        )

    async def reset(self, request: web.Request) -> web.Response:
        try:
            body = await request.json() if request.can_read_body else {}
        except json.JSONDecodeError as exc:
            return json_error(f"Invalid JSON: {exc}")
        if not isinstance(body, dict):
            body = {}
        partner_id = sender_id(body)
        with HISTORY_LOCK:
            removed = len(self.history.get(partner_id, []))
            self.history.pop(partner_id, None)
            save_history(self.history)
        return web.json_response(
            {"ok": True, "agent": AGENT_SLUG, "sender": partner_id, "removed_messages": removed}
        )

    async def _run_async(
        self,
        partner_id: str,
        user_message: str,
        memory_ctx: str = "",
        reset: bool = False,
    ) -> str:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            self._run_sync,
            partner_id,
            user_message,
            memory_ctx,
            reset,
        )

    def _run_sync(self, partner_id: str, user_message: str, memory_ctx: str, reset: bool) -> str:
        with HISTORY_LOCK:
            if reset:
                self.history.pop(partner_id, None)
            conversation_history = list(self.history.get(partner_id, []))

        final_message = user_message
        if memory_ctx:
            final_message = f"Context summary:\n{memory_ctx}\n\nUser message:\n{user_message}"

        print(
            f"[A2A] request agent={AGENT_SLUG} sender={partner_id} "
            f"chars={len(user_message)} history={len(conversation_history)}",
            flush=True,
        )
        reply = self.runtime.run(final_message, conversation_history)

        conversation_history.append({"role": "user", "content": user_message})
        if reply:
            conversation_history.append({"role": "assistant", "content": reply})
        conversation_history = conversation_history[-MAX_HISTORY_MESSAGES:]

        with HISTORY_LOCK:
            self.history[partner_id] = conversation_history
            save_history(self.history)
        persist_exchange(partner_id, user_message, reply)
        print(f"[A2A] response agent={AGENT_SLUG} sender={partner_id} chars={len(reply)}", flush=True)
        return reply

    def build_app(self) -> web.Application:
        app = web.Application(
            middlewares=[cors_middleware, auth_middleware],
            client_max_size=CLIENT_MAX_SIZE_MB * 1024 * 1024,
        )
        app.router.add_get("/", self.index)
        app.router.add_get("/health", self.health)
        app.router.add_get("/metrics", self.metrics)
        app.router.add_get("/.well-known/agent.json", self.agent_json)
        app.router.add_post("/tasks/send", self.tasks_send)
        app.router.add_post("/chat", self.chat)
        app.router.add_post("/reset", self.reset)
        app.router.add_options("/{tail:.*}", lambda request: web.Response(status=204))
        return app


if __name__ == "__main__":
    server = A2AServer()
    app = server.build_app()
    model = server.runtime.summary()
    print(
        f"[A2A] starting {AGENT_SLUG} on http://{HOST}:{PORT} "
        f"runtime={model.get('runtime')} model={model.get('provider')}/{model.get('model')}",
        flush=True,
    )
    web.run_app(app, host=HOST, port=PORT)
