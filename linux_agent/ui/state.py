"""In-process session manager and host telemetry for the desktop UI backend."""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import socket
import sys
import time
import uuid
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator

from dotenv import load_dotenv
from mcp.types import Tool

from ..agent.client import (
    WRITE_TOOL_NAMES,
    AgentSettings,
    GroqLLM,
    LLMError,
    MCPAgent,
    ToolApproval,
    open_stdio_session,
)
from ..audit import AuditLog
from ..config import ROOT, Config, load_config
from ..security import truncate_bytes
from .secrets import SecretStore, SecretStoreError
from .store import SessionStore

load_dotenv(ROOT / ".env")

APP_VERSION = "0.2.0"
DEFAULT_APPROVAL_TIMEOUT = 120.0
APPROVAL_TIMEOUT_MIN = 5.0
APPROVAL_TIMEOUT_MAX = 900.0
MAX_MESSAGE_CHARS = 8000
WRITE_CONFIRMATION_PHRASE = "ENABLE WRITE ACCESS"
EVENT_PAGE_SIZE = 150
EVENT_MEMORY_LIMIT = 900
EVENT_MEMORY_TRIM = 600
MAX_MESSAGE_PREVIEW = 140
DEFAULT_DB_PATH = ROOT / "data" / "ui.sqlite3"

PROVIDERS: dict[str, dict[str, Any]] = {
    "groq": {
        "label": "Groq",
        "env_var": "GROQ_API_KEY",
        "base_url": None,
        "models": [
            "openai/gpt-oss-20b",
            "openai/gpt-oss-120b",
            "llama-3.3-70b-versatile",
            "llama-3.1-8b-instant",
        ],
    },
    "openai": {
        "label": "OpenAI",
        "env_var": "OPENAI_API_KEY",
        "base_url": "https://api.openai.com/v1",
        "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1"],
    },
}

_SESSION_LOG_DIR = ROOT / "logs" / "sessions"


class UIError(Exception):
    """An expected API error with an HTTP status code."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _text_of(result: Any) -> str:
    parts: list[str] = []
    for item in getattr(result, "content", []) or []:
        text = getattr(item, "text", None)
        if text:
            parts.append(text)
    if not parts:
        structured = getattr(result, "structuredContent", None)
        if structured is not None:
            parts.append(json.dumps(structured, indent=2, ensure_ascii=False))
    return "\n".join(parts) or "(empty tool result)"


def _tool_is_mutating(tool: Tool) -> bool:
    if tool.name in WRITE_TOOL_NAMES:
        return True
    annotations = tool.annotations
    if annotations is not None and annotations.readOnlyHint is not None:
        return not annotations.readOnlyHint
    return True


def serialize_tool(tool: Tool) -> dict[str, Any]:
    read_only = bool(tool.annotations and tool.annotations.readOnlyHint)
    mutating = _tool_is_mutating(tool)
    return {
        "name": tool.name,
        "description": tool.description or "",
        "read_only": read_only,
        "mutating": mutating,
        "write_tool": tool.name in WRITE_TOOL_NAMES,
        "requires_approval": mutating,
    }


def _to_bytes(value: str, unit: str) -> float:
    multipliers = {
        "b": 1,
        "kib": 1024,
        "mib": 1024**2,
        "gib": 1024**3,
        "tib": 1024**4,
    }
    try:
        return float(value) * multipliers.get(unit.lower(), 1)
    except ValueError:
        return 0.0


def parse_system_overview(text: str) -> dict[str, Any]:
    info: dict[str, str] = {}
    for line in text.splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            info[key.strip().lower()] = value.strip()

    result: dict[str, Any] = {
        "hostname": info.get("host", socket.gethostname()),
        "os": info.get("os", "Linux"),
        "kernel": info.get("kernel", ""),
        "python": info.get("python", ""),
        "user": info.get("user", ""),
        "uptime": info.get("uptime", ""),
        "systemd": info.get("systemd", "unknown"),
        "load": [],
        "cpu_cores": 0,
        "memory": None,
    }

    load_match = re.search(r"\(1m, 5m, 15m\):\s*([\d.]+),\s*([\d.]+),\s*([\d.]+)", text)
    if not load_match:
        load_match = re.search(r"Load[^:]*:\s*([\d.]+),\s*([\d.]+),\s*([\d.]+)", text)
    if load_match:
        result["load"] = [float(load_match.group(i)) for i in (1, 2, 3)]

    cpu_match = re.search(r"CPU:\s*(\d+)", text)
    if cpu_match:
        result["cpu_cores"] = int(cpu_match.group(1))

    mem_match = re.search(
        r"Memory:\s*([\d.]+)\s*(\w+)\s+used of\s+([\d.]+)\s*(\w+)\s*\(([\d.]+)\s*(\w+)\s+available\)",
        text,
    )
    if mem_match:
        used, used_unit, total, total_unit, avail, avail_unit = mem_match.groups()
        used_b = _to_bytes(used, used_unit)
        total_b = _to_bytes(total, total_unit)
        percent = round((used_b / total_b) * 100) if total_b else 0
        result["memory"] = {
            "used": f"{used} {used_unit}",
            "total": f"{total} {total_unit}",
            "available": f"{avail} {avail_unit}",
            "percent": max(0, min(100, percent)),
        }

    boot_match = re.search(r"booted ([^)]+)\)", info.get("uptime", ""))
    result["booted"] = boot_match.group(1).strip() if boot_match else ""
    return result


def parse_disk_root(text: str) -> dict[str, Any] | None:
    for line in text.splitlines()[1:]:
        tokens = line.split()
        if len(tokens) >= 7 and tokens[-1] == "/":
            try:
                percent = int(tokens[5].rstrip("%"))
            except ValueError:
                percent = 0
            return {
                "filesystem": tokens[0],
                "type": tokens[1],
                "size": tokens[2],
                "used": tokens[3],
                "available": tokens[4],
                "percent": max(0, min(100, percent)),
                "mount": tokens[-1],
            }
    return None


def parse_nginx_parameters(text: str, cfg: Config) -> list[dict[str, Any]]:
    parameters: list[dict[str, Any]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.upper().startswith("PARAMETER"):
            continue
        parts = stripped.split(None, 3)
        if len(parts) < 3:
            continue
        name, context, value = parts[0], parts[1], parts[2]
        allowed_text = parts[3].strip() if len(parts) > 3 else ""
        spec = cfg.nginx_parameters.get(name)
        parameters.append(
            {
                "name": name,
                "context": spec.context if spec else context,
                "value": value,
                "allowed": allowed_text,
                "pattern": spec.pattern if spec else "",
                "description": spec.description if spec else "",
            }
        )
    return parameters


def parse_service_status(text: str) -> dict[str, Any]:
    state = "unknown"
    sub_state = ""
    match = re.search(r"Active:\s+([A-Za-z-]+)(?:\s+\(([^)]+)\))?", text)
    if match:
        state = match.group(1)
        sub_state = match.group(2) or ""
    return {
        "state": state,
        "sub_state": sub_state,
        "active": state == "active",
        "detail": next((line.strip() for line in text.splitlines() if line.strip().startswith("Active:")), ""),
    }


def parse_failed_units(text: str) -> tuple[int, str]:
    stripped = text.strip()
    if not stripped or stripped.lower().startswith("no failed units"):
        return 0, ""
    lines = [line for line in stripped.splitlines() if line.strip()]
    return len(lines), "\n".join(lines[:6])


def rewrite_policy_allow_write(path: Path, enable: bool) -> None:
    """Update only the ``allow_write`` value in the ``[security]`` section."""
    text = path.read_text(encoding="utf-8")
    section_re = re.compile(r"(?ms)^\[security\][^\n]*\n(.*?)(?=^\[|\Z)")
    flag_re = re.compile(r"(?m)^(\s*allow_write\s*=\s*)(true|false)(\s*(?:#.*)?)$")

    def replace_body(match: re.Match[str]) -> str:
        header = match.group(0)[: match.start(1) - match.start(0)]
        body = match.group(1)
        new_body, count = flag_re.subn(
            lambda m: f"{m.group(1)}{'true' if enable else 'false'}{m.group(3)}",
            body,
            count=1,
        )
        if count != 1:
            raise ValueError("policy [security] section has no allow_write boolean")
        return header + new_body

    new_text, count = section_re.subn(replace_body, text, count=1)
    if count != 1:
        raise ValueError("policy file has no [security] section")
    if new_text == text:
        return
    temp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    temp.write_text(new_text, encoding="utf-8")
    temp.replace(path)


def _status_label(event: dict[str, Any]) -> str:
    kind = str(event.get("type", ""))
    if kind == "turn_cancelled":
        return "Cancelled"
    if kind == "error":
        return "Error"
    return kind


def build_markdown_export(session: dict[str, Any], events: list[dict[str, Any]]) -> str:
    lines = [
        f"# {session.get('title') or 'Conversation'}",
        "",
        f"- Session: `{session.get('id')}`",
        f"- Created: {session.get('created_at')}",
        f"- Updated: {session.get('updated_at')}",
        f"- Messages: {session.get('message_count', 0)}",
        f"- Events: {len(events)}",
        "",
        "---",
        "",
    ]
    for event in events:
        kind = event.get("type")
        ts = event.get("ts", "")
        if kind == "user_message":
            lines += [f"## User · {ts}", "", str(event.get("content", "")), ""]
        elif kind == "assistant_message":
            label = "Assistant" if event.get("final", True) else "Assistant (working)"
            lines += [f"## {label} · {ts}", "", str(event.get("content", "")), ""]
        elif kind == "tool_started":
            args = json.dumps(event.get("args") or {}, ensure_ascii=False, indent=2)
            lines += [
                f"### Tool `{event.get('tool', 'unknown')}` · {ts}",
                "",
                "Arguments:",
                "",
                "```json",
                args,
                "```",
                "",
            ]
        elif kind == "tool_result":
            status = "error" if event.get("is_error") else "ok"
            if event.get("denied"):
                status = "denied"
            lines += [
                f"Tool result `{event.get('tool', 'unknown')}` ({status}):",
                "",
                "```text",
                str(event.get("output", "")),
                "```",
                "",
            ]
        elif kind == "approval_requested":
            lines += [
                f"Approval requested for `{event.get('tool', 'unknown')}` (id `{event.get('approval_id', '')}`) · {ts}",
                "",
            ]
        elif kind == "approval_resolved":
            verdict = "approved" if event.get("allowed") else "denied"
            lines += [
                f"Approval {verdict} for `{event.get('tool', 'unknown')}`: {event.get('reason', '')}",
                "",
            ]
        elif kind == "turn_cancelled":
            lines += [f"**Turn cancelled** · {ts}", "", str(event.get("message", "")), ""]
        elif kind == "error":
            lines += [f"**Error** · {ts}", "", str(event.get("message", "")), ""]
    return "\n".join(lines).rstrip() + "\n"


def build_json_export(session: dict[str, Any], events: list[dict[str, Any]]) -> str:
    payload = {
        "exported_at": now_iso(),
        "session": session,
        "events": events,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


@dataclass
class PendingApproval:
    id: str
    call_id: str
    tool: str
    args: dict[str, Any]
    future: asyncio.Future[ToolApproval]
    created_at: float
    expires_at: float


class BackendState:
    """Everything shared by the local UI API."""

    def __init__(
        self,
        config: Config | None = None,
        approval_timeout: float | None = None,
        *,
        store_path: Path | str | None = None,
        store: SessionStore | None = None,
        secrets_store: SecretStore | None = None,
    ) -> None:
        self.config = config or load_config()
        self.audit = AuditLog(self.config.audit_log)
        self._explicit_timeout = approval_timeout
        env_timeout = os.environ.get("LINUX_AGENT_APPROVAL_TIMEOUT")
        if approval_timeout is not None:
            self.approval_timeout = float(approval_timeout)
        elif env_timeout:
            try:
                self.approval_timeout = float(env_timeout)
            except ValueError:
                self.approval_timeout = DEFAULT_APPROVAL_TIMEOUT
        else:
            self.approval_timeout = DEFAULT_APPROVAL_TIMEOUT
        self._timeout_locked_by_ctor = approval_timeout is not None or bool(env_timeout)
        self.provider = "groq"
        self.model = str(self.config.agent_settings.get("model", PROVIDERS["groq"]["models"][0]))
        self.temperature = float(self.config.agent_settings.get("temperature", 0.1))
        self.store_path = Path(store_path) if store_path is not None else DEFAULT_DB_PATH
        self.store: SessionStore | None = store
        if self.store is None and store_path is not None:
            self.store = SessionStore(self.store_path)
        self.secrets = secrets_store or SecretStore()
        self.sessions: dict[str, ManagedSession] = {}
        self.tool_catalog: list[dict[str, Any]] = []
        self.host: dict[str, Any] = {
            "hostname": socket.gethostname(),
            "os": "Loading...",
            "kernel": "",
            "python": "",
            "user": "",
            "uptime": "",
            "systemd": "unknown",
            "load": [],
            "cpu_cores": os.cpu_count() or 0,
            "memory": None,
            "disk": None,
            "nginx": {"unit": self.config.nginx_unit, "state": "unknown", "active": False},
            "nginx_parameters": [],
            "failed_units": 0,
            "failed_preview": "",
            "warnings": [],
            "collected_at": None,
        }
        self._catalog_stack: AsyncExitStack | None = None
        self._catalog_session: Any = None
        self._catalog_lock = asyncio.Lock()
        self.started = False
        if self.store is not None:
            self._load_settings()

    # ------------------------------------------------------------------ setup
    def _server_env(self) -> dict[str, str]:
        env = dict(os.environ)
        env["LINUX_AGENT_POLICY"] = str(self.config.path)
        return env

    def _ensure_store(self) -> SessionStore:
        if self.store is None:
            self.store = SessionStore(self.store_path)
            self._load_settings()
        return self.store

    def _load_settings(self) -> None:
        if self.store is None:
            return
        saved = self.store.all_settings()
        provider = saved.get("provider")
        if isinstance(provider, str) and provider in PROVIDERS:
            self.provider = provider
        model = saved.get("model")
        if isinstance(model, str) and model.strip():
            self.model = model.strip()
        if not self._timeout_locked_by_ctor:
            timeout = saved.get("approval_timeout_seconds")
            if isinstance(timeout, (int, float)) and APPROVAL_TIMEOUT_MIN <= float(timeout) <= APPROVAL_TIMEOUT_MAX:
                self.approval_timeout = float(timeout)

    def _persist_settings(self) -> None:
        if self.store is None:
            return
        self.store.set_setting("provider", self.provider)
        self.store.set_setting("model", self.model)
        self.store.set_setting("approval_timeout_seconds", self.approval_timeout)

    async def _start_catalog(self) -> None:
        stack, session = await open_stdio_session(
            sys.executable,
            [str(ROOT / "server.py")],
            cwd=str(ROOT),
            env=self._server_env(),
        )
        self._catalog_stack = stack
        self._catalog_session = session
        try:
            result = await session.list_tools()
            self.tool_catalog = [serialize_tool(tool) for tool in result.tools]
            await self.refresh_host()
        except Exception:
            with suppress(Exception):
                await stack.aclose()
            self._catalog_stack = None
            self._catalog_session = None
            raise

    async def _close_catalog(self) -> None:
        if self._catalog_stack is not None:
            with suppress(Exception):
                await asyncio.wait_for(self._catalog_stack.aclose(), timeout=5)
        self._catalog_stack = None
        self._catalog_session = None

    async def start(self) -> None:
        if self.started:
            return
        self._ensure_store()
        self.restore_sessions()
        await self._start_catalog()
        self.started = True

    async def shutdown(self) -> None:
        if not self.started and self._catalog_stack is None:
            return
        for session in list(self.sessions.values()):
            with suppress(Exception):
                await asyncio.wait_for(session.close(), timeout=5)
        self.sessions.clear()
        await self._close_catalog()
        self.started = False

    def close_store(self) -> None:
        if self.store is not None:
            self.store.close()

    # ---------------------------------------------------------------- catalog
    def policy_summary(self) -> dict[str, Any]:
        cfg = self.config
        settings = cfg.agent_settings
        return {
            "write_enabled": cfg.allow_write,
            "allowed_units": sorted(cfg.allowed_units),
            "allowed_actions": sorted(cfg.allowed_actions),
            "use_sudo": cfg.use_sudo,
            "policy_file": str(cfg.path),
            "audit_log": str(cfg.audit_log),
            "model": self.model,
            "provider": self.provider,
            "max_steps": int(settings.get("max_steps", 8)),
            "temperature": self.temperature,
            "approval_timeout_seconds": self.approval_timeout,
            "nginx_parameters": {
                name: {
                    "context": spec.context,
                    "pattern": spec.pattern,
                    "description": spec.description,
                }
                for name, spec in sorted(cfg.nginx_parameters.items())
            },
        }

    # --------------------------------------------------------------- settings
    def settings_payload(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "approval_timeout_seconds": self.approval_timeout,
            "approval_timeout_range": {
                "min": APPROVAL_TIMEOUT_MIN,
                "max": APPROVAL_TIMEOUT_MAX,
            },
            "providers": [
                {
                    "id": provider_id,
                    "label": spec["label"],
                    "models": list(spec["models"]),
                    "env_var": spec["env_var"],
                    "base_url": spec.get("base_url"),
                }
                for provider_id, spec in PROVIDERS.items()
            ],
            "api_keys": {
                provider_id: self.secrets.status(provider_id) for provider_id in PROVIDERS
            },
            "write_confirmation_phrase": WRITE_CONFIRMATION_PHRASE,
            "write_enabled": self.config.allow_write,
        }

    def update_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        provider = self.provider
        model = self.model
        if "provider" in payload:
            provider = str(payload.get("provider") or "").strip().lower()
            if provider not in PROVIDERS:
                raise UIError(400, f"Unknown provider {provider!r}.")
            if provider != self.provider and "model" not in payload:
                model = PROVIDERS[provider]["models"][0]
        if "model" in payload:
            model = str(payload.get("model") or "").strip()
            if not model or len(model) > 120 or not re.fullmatch(r"[A-Za-z0-9._:/-]+", model):
                raise UIError(400, "Model must be a non-empty name (letters, digits, . _ : / -).")
            if model not in PROVIDERS[provider]["models"]:
                raise UIError(400, f"Model {model!r} is not available for provider {provider!r}.")
        timeout = self.approval_timeout
        if "approval_timeout_seconds" in payload:
            try:
                timeout = float(payload["approval_timeout_seconds"])
            except (TypeError, ValueError) as exc:
                raise UIError(400, "approval_timeout_seconds must be a number.") from exc
            if not APPROVAL_TIMEOUT_MIN <= timeout <= APPROVAL_TIMEOUT_MAX:
                raise UIError(
                    400,
                    f"Approval timeout must be between {int(APPROVAL_TIMEOUT_MIN)} and "
                    f"{int(APPROVAL_TIMEOUT_MAX)} seconds.",
                )
        self.provider = provider
        self.model = model
        self.approval_timeout = timeout
        self._timeout_locked_by_ctor = False
        self._persist_settings()
        for session in list(self.sessions.values()):
            session.apply_runtime_settings()
        self.audit.record(
            "ui_settings_updated",
            provider=self.provider,
            model=self.model,
            approval_timeout_seconds=self.approval_timeout,
        )
        return self.settings_payload()

    def set_api_key(self, provider: str, api_key: str) -> dict[str, Any]:
        provider = (provider or "").strip().lower()
        if provider not in PROVIDERS:
            raise UIError(400, f"Unknown provider {provider!r}.")
        secret = (api_key or "").strip()
        if not secret or len(secret) < 8 or len(secret) > 512 or any(ch.isspace() for ch in secret):
            raise UIError(400, "API key must be 8-512 characters without whitespace.")
        try:
            self.secrets.set(provider, secret)
        except SecretStoreError as exc:
            raise UIError(503, str(exc)) from exc
        self.audit.record("api_key_stored_in_keyring", provider=provider)
        for session in list(self.sessions.values()):
            session.apply_runtime_settings()
        return self.settings_payload()

    def delete_api_key(self, provider: str) -> dict[str, Any]:
        provider = (provider or "").strip().lower()
        if provider not in PROVIDERS:
            raise UIError(400, f"Unknown provider {provider!r}.")
        try:
            self.secrets.delete(provider)
        except SecretStoreError as exc:
            raise UIError(503, str(exc)) from exc
        self.audit.record("api_key_removed_from_keyring", provider=provider)
        for session in list(self.sessions.values()):
            session.apply_runtime_settings()
        return self.settings_payload()

    async def set_write_gate(self, enable: bool, confirmation: str = "") -> dict[str, Any]:
        if enable:
            if confirmation != WRITE_CONFIRMATION_PHRASE:
                raise UIError(
                    400,
                    f"Enabling write access requires the exact confirmation phrase: "
                    f"{WRITE_CONFIRMATION_PHRASE}",
                )
            if any(session.running for session in self.sessions.values()):
                raise UIError(409, "Stop all running turns before changing the write gate.")
        env_raw = os.environ.get("LINUX_AGENT_ALLOW_WRITE")
        if env_raw is not None and env_raw.strip():
            env_enabled = env_raw.strip().lower() in {"1", "true", "yes", "on"}
            if env_enabled != bool(enable):
                raise UIError(
                    409,
                    "LINUX_AGENT_ALLOW_WRITE overrides the policy file; change that environment "
                    "variable outside the UI instead.",
                )
        if self.config.allow_write == bool(enable):
            return {"ok": True, "policy": self.policy_summary(), "settings": self.settings_payload()}
        try:
            rewrite_policy_allow_write(self.config.path, enable)
            new_config = load_config(self.config.path)
        except (OSError, ValueError) as exc:
            raise UIError(500, f"Could not update policy file: {exc}") from exc
        if new_config.allow_write != bool(enable):
            raise UIError(409, "Policy file changed but effective allow_write did not; check environment overrides.")
        self.config = new_config
        self.audit.record(
            "write_gate_changed",
            enabled=bool(enable),
            confirmation_used=bool(enable and confirmation == WRITE_CONFIRMATION_PHRASE),
            policy_file=str(new_config.path),
        )
        if self.started:
            for session in list(self.sessions.values()):
                with suppress(Exception):
                    await asyncio.wait_for(session.stop_runtime(), timeout=5)
            await self._close_catalog()
            await self._start_catalog()
        return {"ok": True, "policy": self.policy_summary(), "settings": self.settings_payload()}

    async def _call_catalog(self, name: str, arguments: dict[str, Any] | None = None) -> str:
        if self._catalog_session is None:
            raise RuntimeError("MCP catalog session is not connected")
        result = await asyncio.wait_for(
            self._catalog_session.call_tool(name, arguments or {}),
            timeout=20,
        )
        text = _text_of(result)
        if getattr(result, "isError", False):
            raise RuntimeError(text)
        return text

    async def refresh_host(self) -> dict[str, Any]:
        async with self._catalog_lock:
            warnings: list[str] = []
            cfg = self.config
            overview_text = ""
            disk_text = ""
            nginx_params_text = ""
            nginx_status_text = ""
            failed_text = ""

            async def safe_call(name: str, arguments: dict[str, Any] | None = None) -> str:
                try:
                    return await self._call_catalog(name, arguments)
                except Exception as exc:
                    warnings.append(f"{name}: {type(exc).__name__}: {exc}")
                    return ""

            overview_text = await safe_call("system_overview")
            disk_text = await safe_call("disk_usage")
            nginx_params_text = await safe_call("nginx_list_parameters")
            nginx_status_text = await safe_call("service_status", {"name": cfg.nginx_unit})
            failed_text = await safe_call("failed_units")

            overview = parse_system_overview(overview_text) if overview_text else parse_system_overview("")
            disk = parse_disk_root(disk_text) if disk_text else None
            nginx_params = parse_nginx_parameters(nginx_params_text, cfg) if nginx_params_text else []
            nginx_status = parse_service_status(nginx_status_text)
            failed_count, failed_preview = parse_failed_units(failed_text)

            snapshot = {
                **overview,
                "disk": disk,
                "nginx": {
                    "unit": cfg.nginx_unit,
                    **nginx_status,
                },
                "nginx_parameters": nginx_params,
                "failed_units": failed_count,
                "failed_preview": failed_preview,
                "warnings": warnings,
                "collected_at": now_iso(),
            }
            self.host = snapshot
            return snapshot

    # ---------------------------------------------------------------- sessions
    def create_session_object(self) -> "ManagedSession":
        session_id = uuid.uuid4().hex[:12]
        return ManagedSession(self, session_id)

    def persist_session(self, session: "ManagedSession") -> None:
        if self.store is None:
            return
        self.store.upsert_session(
            {
                "id": session.id,
                "title": session.title,
                "created_at": session.created_at,
                "updated_at": session.updated_at,
                "pinned": session.pinned,
                "deleted_at": session.deleted_at,
                "message_count": session.message_count,
                "last_preview": session.last_preview[:MAX_MESSAGE_PREVIEW],
                "last_seq": session.seq,
            }
        )
        session.persisted = True

    def _session_from_row(self, row: dict[str, Any]) -> "ManagedSession":
        session = ManagedSession(
            self,
            row["id"],
            created_at=row["created_at"],
            title=row["title"],
            pinned=bool(row.get("pinned")),
            deleted_at=row.get("deleted_at"),
        )
        session.updated_at = row.get("updated_at") or row["created_at"]
        session.message_count = int(row.get("message_count") or 0)
        session.last_preview = str(row.get("last_preview") or "")
        if self.store is not None:
            session.events = self.store.get_latest_events(session.id, EVENT_MEMORY_TRIM)
            counts = self.store.count_events(session.id)
            last_user = self.store.last_user_message(session.id)
        else:
            session.events = []
            counts = 0
            last_user = None
        max_seq = max((int(event.get("seq", 0)) for event in session.events), default=0)
        session.seq = max(int(row.get("last_seq") or 0), max_seq)
        if last_user is not None and session.seq < int(last_user.get("seq", 0)):
            session.seq = int(last_user.get("seq", 0))
        session.event_total_hint = counts
        session.persisted = True
        return session

    def restore_sessions(self) -> None:
        if self.store is None:
            return
        for row in self.store.list_sessions(include_deleted=False, limit=2000):
            if row["id"] in self.sessions:
                continue
            self.sessions[row["id"]] = self._session_from_row(row)

    async def new_session(self) -> "ManagedSession":
        session = self.create_session_object()
        self.sessions[session.id] = session
        self.persist_session(session)
        return session

    def get_session(self, session_id: str) -> "ManagedSession":
        session = self.sessions.get(session_id)
        if session is None:
            raise UIError(404, "Conversation not found.")
        return session

    async def delete_session(self, session_id: str, *, hard: bool = False) -> None:
        session = self.sessions.pop(session_id, None)
        row = self.store.get_session(session_id) if self.store is not None else None
        if session is None and row is None:
            raise UIError(404, "Conversation not found.")
        if self.store is not None:
            if hard:
                self.store.hard_delete(session_id)
            else:
                if row is None and session is not None:
                    self.persist_session(session)
                self.store.soft_delete(session_id, now_iso())
        if session is not None:
            await session.close()

    async def restore_session(self, session_id: str) -> dict[str, Any]:
        if self.store is None:
            raise UIError(404, "Conversation not found.")
        row = self.store.get_session(session_id)
        if row is None:
            raise UIError(404, "Conversation not found.")
        if row["deleted_at"] is None:
            raise UIError(409, "Conversation is not deleted.")
        self.store.restore(session_id)
        row = self.store.get_session(session_id) or row
        row["deleted_at"] = None
        session = self._session_from_row(row)
        self.sessions[session.id] = session
        return session.summary()

    def update_session(
        self,
        session_id: str,
        *,
        title: str | None = None,
        pinned: bool | None = None,
    ) -> dict[str, Any]:
        session = self.get_session(session_id)
        if title is not None:
            clean = " ".join(str(title).split())
            if not clean:
                raise UIError(400, "Title must not be empty.")
            if len(clean) > 120:
                raise UIError(400, "Title is too long (max 120 characters).")
            session.title = clean
        if pinned is not None:
            session.pinned = bool(pinned)
        self.persist_session(session)
        return session.summary()

    def _summary_from_row(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "running": False,
            "pinned": bool(row.get("pinned")),
            "deleted_at": row.get("deleted_at"),
            "message_count": int(row.get("message_count") or 0),
            "last_preview": truncate_bytes(str(row.get("last_preview") or ""), MAX_MESSAGE_PREVIEW).replace(
                "\n", " "
            ),
            "pending_approval": False,
            "llm_available": bool(self.secrets.get(self.provider)),
            "llm_error": None,
        }

    def session_summaries(
        self,
        *,
        query: str | None = None,
        include_deleted: bool = False,
    ) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        seen: set[str] = set()
        needle = (query or "").strip().lower()
        if self.store is not None:
            for row in self.store.list_sessions(
                include_deleted=include_deleted, query=query, limit=2000
            ):
                seen.add(row["id"])
                if row.get("deleted_at") is not None:
                    result.append(self._summary_from_row(row))
                    continue
                live = self.sessions.get(row["id"])
                result.append(live.summary() if live is not None else self._summary_from_row(row))
        for session in self.sessions.values():
            if session.id in seen or session.deleted_at is not None:
                continue
            if needle:
                haystack = f"{session.title} {session.last_preview}".lower()
                if needle not in haystack:
                    continue
            result.append(session.summary())
        result.sort(key=lambda item: (bool(item.get("pinned")), str(item.get("updated_at", ""))), reverse=True)
        return result

    def bootstrap_payload(self) -> dict[str, Any]:
        return {
            "app": {
                "name": "Linux Agent",
                "version": APP_VERSION,
                "backend": "starlette",
            },
            "host": self.host,
            "policy": self.policy_summary(),
            "tools": self.tool_catalog,
            "sessions": self.session_summaries(),
            "settings": self.settings_payload(),
        }

    # ------------------------------------------------------------------- audit
    def read_audit(
        self,
        *,
        limit: int = 300,
        offset: int = 0,
        event: str | None = None,
        tool: str | None = None,
        ok: str | None = None,
        query: str | None = None,
    ) -> dict[str, Any]:
        path = self.config.audit_log
        lines: list[str] = []
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    line = line.strip()
                    if line:
                        lines.append(line)
        except OSError:
            lines = []

        entries: list[dict[str, Any]] = []
        for line in reversed(lines[-5000:]):
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event and str(entry.get("event", "")) != event:
                continue
            if tool and str(entry.get("tool", "")) != tool:
                continue
            if ok in {"true", "false"}:
                value = entry.get("ok")
                if value is None:
                    value = entry.get("allowed")
                if str(bool(value)).lower() != ok:
                    continue
            if query:
                needle = query.lower()
                haystack = json.dumps(entry, ensure_ascii=False).lower()
                if needle not in haystack:
                    continue
            entries.append(entry)

        total = len(entries)
        limit = max(1, min(int(limit), 1000))
        offset = max(0, int(offset))
        return {
            "entries": entries[offset : offset + limit],
            "total": total,
            "path": str(path),
        }


class ManagedSession:
    """One chat conversation with its own MCP stdio process and event stream."""

    def __init__(
        self,
        state: BackendState,
        session_id: str,
        *,
        created_at: str | None = None,
        title: str = "New conversation",
        pinned: bool = False,
        deleted_at: str | None = None,
    ) -> None:
        self.state = state
        self.id = session_id
        self.created_at = created_at or now_iso()
        self.updated_at = self.created_at
        self.title = title
        self.pinned = bool(pinned)
        self.deleted_at = deleted_at
        self.events: list[dict[str, Any]] = []
        self.seq = 0
        self.message_count = 0
        self.last_preview = ""
        self.persisted = False
        self.event_total_hint = 0
        self.subscribers: set[asyncio.Queue[dict[str, Any] | None]] = set()
        self.running = False
        self.cancel_requested = False
        self.stack: AsyncExitStack | None = None
        self.mcp_session: Any = None
        self.agent: MCPAgent | None = None
        self.llm: GroqLLM | None = None
        self.llm_error: str | None = None
        self.task: asyncio.Task[None] | None = None
        self.pending_approvals: dict[str, PendingApproval] = {}
        self.session_log = AuditLog(_SESSION_LOG_DIR / f"ui-{self.id}.jsonl")
        self._start_lock = asyncio.Lock()

    # ------------------------------------------------------------------- setup
    def _agent_settings(self) -> AgentSettings:
        cfg = self.state.config
        raw = cfg.agent_settings
        system_prompt = (
            "You are Linux Agent, a careful Linux system administrator assistant running "
            "inside a desktop app. Use the MCP tools to inspect the host before making claims. "
            "For any configuration change: inspect first, use dry_run=true, explain the diff, "
            "and only apply after explicit approval. Never invent command output. Mutating tools "
            "are allow-listed and audited. Answer concisely in Markdown.\n\n"
            f"Host: {socket.gethostname()}. "
            f"Write tools enabled: {'yes' if cfg.allow_write else 'no'}. "
            f"Allow-listed service units: {', '.join(sorted(cfg.allowed_units)) or '(none)'}. "
            f"Managed nginx parameters: {', '.join(sorted(cfg.nginx_parameters))}."
        )
        return AgentSettings(
            model=self.state.model,
            max_steps=int(raw.get("max_steps", 8)),
            max_tool_output_chars=int(raw.get("max_tool_output_chars", 12000)),
            temperature=self.state.temperature,
            auto_approve=False,
            show_tool_output=True,
            system_prompt=system_prompt,
        )

    def _make_llm(self) -> GroqLLM:
        provider = self.state.provider
        spec = PROVIDERS.get(provider)
        if spec is None:
            raise LLMError(f"Unknown model provider {provider!r}.")
        api_key = self.state.secrets.get(provider)
        if not api_key:
            raise LLMError(
                f"{spec['env_var']} is not configured. Save it to the OS keyring in "
                "Settings or export it in the environment."
            )
        return GroqLLM(
            self.state.model,
            self.state.temperature,
            api_key=api_key,
            base_url=spec.get("base_url"),
        )

    def refresh_llm(self) -> None:
        try:
            llm = self._make_llm()
        except LLMError as exc:
            self.llm = None
            self.llm_error = str(exc)
            if self.agent is not None:
                self.agent.llm = None  # type: ignore[assignment]
            return
        self.llm = llm
        self.llm_error = None
        if self.agent is not None:
            self.agent.llm = llm

    def apply_runtime_settings(self) -> None:
        if self.agent is not None:
            self.agent.settings.model = self.state.model
            self.agent.settings.temperature = self.state.temperature
        if self.agent is not None or self.stack is not None:
            self.refresh_llm()

    async def start(self) -> None:
        if self.agent is not None:
            return
        async with self._start_lock:
            if self.agent is not None:
                return
            env = self.state._server_env()
            stack, mcp_session = await open_stdio_session(
                sys.executable,
                [str(ROOT / "server.py")],
                cwd=str(ROOT),
                env=env,
            )
            self.stack = stack
            self.mcp_session = mcp_session
            try:
                agent = MCPAgent(
                    mcp_session,
                    llm=None,  # type: ignore[arg-type]
                    settings=self._agent_settings(),
                    approval=self._approval_callback,
                    printer=lambda _text: None,
                    session_log=self.session_log,
                    observer=self._observer,
                )
                await agent.load_tools()
                history = self._history_events(200)
                if history:
                    agent.load_history(history)
                self.agent = agent
                self.refresh_llm()
                self.session_log.record(
                    "session_start",
                    source="desktop-ui",
                    session_id=self.id,
                    model=agent.settings.model,
                    provider=self.state.provider,
                    write_enabled=self.state.config.allow_write,
                    auto_approve=False,
                )
            except Exception:
                await self.stop_runtime()
                raise

    async def ensure_started(self) -> None:
        if self.agent is None:
            try:
                await self.start()
            except UIError:
                raise
            except Exception as exc:
                raise UIError(503, f"Could not start agent session: {type(exc).__name__}: {exc}") from exc

    async def stop_runtime(self) -> None:
        self.running = False
        self.cancel_requested = False
        if self.task is not None and not self.task.done():
            self.task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await self.task
        self.task = None
        for pending in list(self.pending_approvals.values()):
            if not pending.future.done():
                pending.future.cancel()
        self.pending_approvals.clear()
        if self.stack is not None:
            with suppress(Exception):
                await asyncio.wait_for(self.stack.aclose(), timeout=5)
        self.stack = None
        self.mcp_session = None
        self.agent = None
        self.llm = None
        self.llm_error = None

    async def close(self) -> None:
        await self.stop_runtime()

    # ------------------------------------------------------------------ events
    async def emit(self, event_type: str, **payload: Any) -> dict[str, Any]:
        self.seq += 1
        event = {
            "seq": self.seq,
            "type": event_type,
            "ts": now_iso(),
            **payload,
        }
        self.events.append(event)
        if len(self.events) > EVENT_MEMORY_LIMIT:
            self.events = self.events[-EVENT_MEMORY_TRIM:]
        self.updated_at = event["ts"]
        if event_type == "user_message":
            self.message_count += 1
            self.last_preview = str(payload.get("content", ""))
        elif event_type == "assistant_message" and payload.get("final", True):
            self.message_count += 1
            self.last_preview = str(payload.get("content", ""))
        if self.state.store is not None:
            if not self.persisted:
                self.state.persist_session(self)
            self.state.store.append_event(
                self.id,
                event,
                message_count=self.message_count,
                last_preview=self.last_preview[:MAX_MESSAGE_PREVIEW].replace("\n", " "),
                title=self.title,
            )
        for queue in list(self.subscribers):
            queue.put_nowait(event)
        return event

    async def iter_events(self, after: int = 0) -> AsyncIterator[dict[str, Any] | None]:
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self.subscribers.add(queue)
        try:
            replay = list(self.events)
            if self.state.store is not None:
                oldest = replay[0]["seq"] if replay else None
                if oldest is None or after < oldest - 1:
                    persisted = self.state.store.get_events(self.id, after=after)
                    if persisted:
                        replay = persisted
                    elif replay:
                        replay = [event for event in replay if int(event.get("seq", 0)) > after]
            for event in replay:
                if int(event.get("seq", 0)) > after:
                    queue.put_nowait(event)
            while True:
                try:
                    yield await asyncio.wait_for(queue.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield None
        finally:
            self.subscribers.discard(queue)

    def _history_events(self, limit: int = 200) -> list[dict[str, Any]]:
        if self.state.store is not None:
            return self.state.store.get_latest_events(self.id, limit)
        return list(self.events[-limit:])

    async def _observer(self, event: str, payload: dict[str, Any]) -> None:
        await self.emit(event, **payload)

    # ---------------------------------------------------------------- approvals
    async def _preview_write(self, tool: Tool, arguments: dict[str, Any]) -> str:
        if self.agent is None or tool.name not in WRITE_TOOL_NAMES:
            return ""
        preview_args = dict(arguments)
        preview_args["dry_run"] = True
        try:
            result = await asyncio.wait_for(
                self.agent.session.call_tool(tool.name, preview_args),
                timeout=30,
            )
            text = _text_of(result)
            if getattr(result, "isError", False):
                return f"Preview could not be generated:\n{text}"
            return truncate_bytes(text, 16000)
        except Exception as exc:
            return f"Preview unavailable: {type(exc).__name__}: {exc}"

    async def _approval_callback(self, tool: Tool, arguments: dict[str, Any]) -> ToolApproval:
        call_id = getattr(self.agent, "current_tool_call_id", None) or ""
        preview = await self._preview_write(tool, arguments)
        approval_id = secrets.token_urlsafe(18)
        loop = asyncio.get_running_loop()
        future: asyncio.Future[ToolApproval] = loop.create_future()
        created = time.time()
        expires = created + self.state.approval_timeout
        pending = PendingApproval(
            id=approval_id,
            call_id=call_id,
            tool=tool.name,
            args=arguments,
            future=future,
            created_at=created,
            expires_at=expires,
        )
        self.pending_approvals[approval_id] = pending
        await self.emit(
            "approval_requested",
            approval_id=approval_id,
            call_id=call_id,
            tool=tool.name,
            description=tool.description or "",
            args=arguments,
            preview=preview,
            mutating=True,
            expires_at=int(expires * 1000),
            timeout_seconds=self.state.approval_timeout,
        )
        self.session_log.record(
            "approval_requested",
            approval_id=approval_id,
            tool=tool.name,
            args=arguments,
        )
        try:
            return await asyncio.wait_for(future, timeout=self.state.approval_timeout)
        except asyncio.TimeoutError:
            self.pending_approvals.pop(approval_id, None)
            reason = f"approval timed out after {int(self.state.approval_timeout)}s"
            await self._resolve_approval_events(pending, False, False, reason)
            return ToolApproval(False, reason)
        except asyncio.CancelledError:
            self.pending_approvals.pop(approval_id, None)
            raise

    async def _resolve_approval_events(
        self,
        pending: PendingApproval,
        allowed: bool,
        always: bool,
        reason: str,
    ) -> None:
        await self.emit(
            "approval_resolved",
            approval_id=pending.id,
            call_id=pending.call_id,
            tool=pending.tool,
            allowed=allowed,
            always=always,
            reason=reason,
        )
        self.state.audit.record(
            "approval_decision",
            session_id=self.id,
            approval_id=pending.id,
            tool=pending.tool,
            args=pending.args,
            allowed=allowed,
            always=always,
            reason=reason,
        )
        self.session_log.record(
            "approval_decision",
            approval_id=pending.id,
            tool=pending.tool,
            args=pending.args,
            allowed=allowed,
            always=always,
            reason=reason,
        )

    async def decide_approval(self, approval_id: str, allowed: bool, always: bool = False) -> dict[str, Any]:
        pending = self.pending_approvals.get(approval_id)
        if pending is None:
            raise UIError(404, "Approval request was not found or has already been resolved.")
        if pending.future.done():
            self.pending_approvals.pop(approval_id, None)
            raise UIError(409, "Approval request has already been resolved.")
        if time.time() > pending.expires_at:
            self.pending_approvals.pop(approval_id, None)
            pending.future.set_result(ToolApproval(False, "approval expired"))
            await self._resolve_approval_events(pending, False, False, "expired")
            raise UIError(410, "Approval request has expired. The agent will not apply the change.")
        always = bool(always) and bool(allowed)
        if allowed:
            reason = "approved for this session" if always else "approved once"
        else:
            reason = "denied by user"
        self.pending_approvals.pop(approval_id, None)
        pending.future.set_result(ToolApproval(allowed, reason, always=always))
        await self._resolve_approval_events(pending, allowed, always, reason)
        return {
            "ok": True,
            "approval_id": approval_id,
            "allowed": allowed,
            "always": always,
            "reason": reason,
        }

    # ------------------------------------------------------------------ messages
    def summary(self) -> dict[str, Any]:
        if self.llm is not None:
            llm_available = True
        elif self.agent is not None:
            llm_available = False
        else:
            llm_available = bool(self.state.secrets.get(self.state.provider))
        return {
            "id": self.id,
            "title": self.title,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "running": self.running,
            "pinned": self.pinned,
            "deleted_at": self.deleted_at,
            "message_count": self.message_count,
            "last_preview": truncate_bytes(self.last_preview, MAX_MESSAGE_PREVIEW).replace("\n", " "),
            "pending_approval": bool(self.pending_approvals),
            "llm_available": llm_available,
            "llm_error": self.llm_error,
        }

    def detail(self) -> dict[str, Any]:
        events = [dict(event) for event in self.events]
        oldest = int(events[0]["seq"]) if events else None
        total = len(events)
        has_older = False
        if self.state.store is not None:
            total = self.state.store.count_events(self.id)
            min_seq = self.state.store.min_event_seq(self.id)
            has_older = min_seq is not None and (oldest is None or min_seq < oldest)
        return {
            **self.summary(),
            "events": events,
            "has_older": has_older,
            "oldest_seq": oldest,
            "event_count": total,
            "agent_settings": {
                "model": self.state.model,
                "max_steps": (
                    self.agent.settings.max_steps
                    if self.agent is not None
                    else int(self.state.config.agent_settings.get("max_steps", 8))
                ),
                "provider": self.state.provider,
            },
        }

    def load_event_page(self, before_seq: int, limit: int = EVENT_PAGE_SIZE) -> dict[str, Any]:
        limit = max(1, min(int(limit), 500))
        before_seq = max(1, int(before_seq))
        if self.state.store is not None:
            events = self.state.store.get_events(self.id, before=before_seq, limit=limit)
            min_seq = self.state.store.min_event_seq(self.id)
            has_older = bool(events) and min_seq is not None and min_seq < int(events[0]["seq"])
        else:
            older = [event for event in self.events if int(event.get("seq", 0)) < before_seq]
            events = older[-limit:]
            has_older = bool(older) and len(older) > len(events) or (
                bool(events) and any(int(e["seq"]) < int(events[0]["seq"]) for e in self.events)
            )
        return {
            "events": events,
            "has_older": has_older,
            "oldest_seq": int(events[0]["seq"]) if events else None,
            "before_seq": before_seq,
        }

    def _all_events(self) -> list[dict[str, Any]]:
        if self.state.store is not None:
            return self.state.store.get_events(self.id)
        return [dict(event) for event in self.events]

    def export_data(self, fmt: str) -> tuple[str, str, str]:
        fmt = (fmt or "markdown").lower()
        events = self._all_events()
        summary = self.summary()
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", self.title).strip("-")[:48] or self.id
        if fmt in {"md", "markdown"}:
            return (
                build_markdown_export(summary, events),
                "text/markdown; charset=utf-8",
                f"{slug}-{self.id}.md",
            )
        if fmt == "json":
            return (
                build_json_export(summary, events),
                "application/json; charset=utf-8",
                f"{slug}-{self.id}.json",
            )
        raise UIError(400, "Export format must be 'markdown' or 'json'.")

    def _restore_context(self, *, exclude_user_seq: int | None = None) -> None:
        if self.agent is None:
            return
        history = self._history_events(200)
        if exclude_user_seq is not None:
            history = [
                event
                for event in history
                if not (
                    event.get("type") == "user_message"
                    and int(event.get("seq", 0)) == exclude_user_seq
                )
            ]
        self.agent.load_history(history)

    def _refresh_counts_from_store(self) -> None:
        if self.state.store is None:
            count = 0
            preview = ""
            for event in self.events:
                if event.get("type") == "user_message":
                    count += 1
                    preview = str(event.get("content", ""))
                elif event.get("type") == "assistant_message" and event.get("final", True):
                    count += 1
                    preview = str(event.get("content", ""))
            self.message_count = count
            self.last_preview = preview
            return
        row = self.state.store.get_session(self.id)
        if row is not None:
            self.message_count = int(row.get("message_count") or 0)
            self.last_preview = str(row.get("last_preview") or "")

    def _last_user_message(self) -> dict[str, Any] | None:
        if self.state.store is not None:
            return self.state.store.last_user_message(self.id)
        for event in reversed(self.events):
            if event.get("type") == "user_message":
                return dict(event)
        return None

    def _ensure_llm_ready(self) -> None:
        if self.agent is None:
            raise UIError(503, "Agent session is not ready.")
        if self.llm is None or getattr(self.agent, "llm", None) is None:
            raise UIError(503, self.llm_error or "Language model is not configured.")

    async def send_message(self, content: str) -> dict[str, Any]:
        text = (content or "").strip()
        if not text:
            raise UIError(400, "Message must not be empty.")
        if len(text) > MAX_MESSAGE_CHARS:
            raise UIError(413, f"Message is too long (max {MAX_MESSAGE_CHARS} characters).")
        if self.running:
            raise UIError(409, "The agent is still working on the previous message.")
        await self.ensure_started()
        self._ensure_llm_ready()

        if self.message_count == 0:
            title = " ".join(text.split())[:64]
            self.title = title + ("..." if len(title) >= 64 else "")
        self.cancel_requested = False
        self.running = True
        await self.emit("user_message", content=text)
        self.session_log.record("user_message", content=text)
        self.task = asyncio.create_task(self._run_turn(text), name=f"ui-turn-{self.id}")
        return self.summary()

    async def _run_turn(self, text: str) -> None:
        ok = True
        cancelled = False
        try:
            assert self.agent is not None
            await self.agent.run_turn(text)
        except asyncio.CancelledError:
            ok = False
            cancelled = True
            with suppress(Exception):
                await self.emit("turn_cancelled", message="Turn cancelled by user.")
            raise
        except LLMError as exc:
            ok = False
            await self.emit("error", message=f"Agent error: {exc}")
        except Exception as exc:  # keep the session alive and show the error
            ok = False
            await self.emit("error", message=f"Unexpected error: {type(exc).__name__}: {exc}")
        finally:
            cancelled = cancelled or self.cancel_requested
            self.running = False
            self.cancel_requested = False
            self.task = None
            with suppress(Exception):
                await self.emit("turn_finished", ok=ok and not cancelled, cancelled=cancelled)
            self.session_log.record("turn_finished", ok=ok and not cancelled, cancelled=cancelled)

    async def cancel(self) -> dict[str, Any]:
        if not self.running or self.task is None or self.task.done():
            return {"ok": True, "cancelled": False, "session": self.summary()}
        self.cancel_requested = True
        pending = list(self.pending_approvals.values())
        self.pending_approvals.clear()
        task = self.task
        task.cancel()
        for item in pending:
            if not item.future.done():
                item.future.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await task
        self.task = None
        self.running = False
        for item in pending:
            with suppress(Exception):
                await self._resolve_approval_events(item, False, False, "cancelled")
        self.session_log.record("turn_cancelled", source="user")
        self.state.audit.record("turn_cancelled", session_id=self.id)
        return {"ok": True, "cancelled": True, "session": self.summary()}

    async def retry_last(self) -> dict[str, Any]:
        if self.running:
            raise UIError(409, "Stop the running turn before retrying.")
        await self.ensure_started()
        self._ensure_llm_ready()
        last = self._last_user_message()
        if last is None:
            raise UIError(400, "There is no user message to retry.")
        text = str(last.get("content", "")).strip()
        seq = int(last.get("seq", 0))
        if self.state.store is not None:
            self.state.store.delete_events_from(self.id, seq)
        self.events = [event for event in self.events if int(event.get("seq", 0)) < seq]
        self._refresh_counts_from_store()
        self._restore_context()
        return await self.send_message(text)

    async def regenerate_last(self) -> dict[str, Any]:
        if self.running:
            raise UIError(409, "Stop the running turn before regenerating.")
        await self.ensure_started()
        self._ensure_llm_ready()
        last = self._last_user_message()
        if last is None:
            raise UIError(400, "There is no user message to regenerate from.")
        text = str(last.get("content", "")).strip()
        seq = int(last.get("seq", 0))
        if self.state.store is not None:
            self.state.store.delete_events_after(self.id, seq)
            self.events = [event for event in self.events if int(event.get("seq", 0)) <= seq]
            if not any(int(event.get("seq", 0)) == seq for event in self.events):
                self.events = self.state.store.get_latest_events(self.id, EVENT_MEMORY_TRIM)
        else:
            self.events = [event for event in self.events if int(event.get("seq", 0)) <= seq]
        self._refresh_counts_from_store()
        self._restore_context(exclude_user_seq=seq)
        self.cancel_requested = False
        self.running = True
        self.task = asyncio.create_task(self._run_turn(text), name=f"ui-turn-{self.id}")
        return self.summary()
