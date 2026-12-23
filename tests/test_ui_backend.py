from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from mcp.types import Tool, ToolAnnotations
from starlette.testclient import TestClient

from linux_agent.agent.client import AgentSettings, ToolApproval
from linux_agent.audit import AuditLog
from linux_agent.ui.app import create_app
from linux_agent.ui.state import (
    BackendState,
    PendingApproval,
    UIError,
    parse_disk_root,
    parse_failed_units,
    parse_nginx_parameters,
    parse_service_status,
    parse_system_overview,
)


WRITE_TOOL = Tool(
    name="nginx_set_parameter",
    description="Safely change one allowed nginx parameter.",
    inputSchema={"type": "object"},
    annotations=ToolAnnotations(readOnlyHint=False),
)


class FakeMcpSession:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    async def call_tool(self, name: str, arguments: dict):
        self.calls.append((name, dict(arguments)))
        text = (
            f"DRY RUN: {arguments.get('parameter')} = {arguments.get('value')}\n"
            "--- /etc/nginx/conf.d/99-linux-agent.conf (current: absent)\n"
            "+++ /etc/nginx/conf.d/99-linux-agent.conf (proposed)\n"
            "+keepalive_timeout 65;"
        )
        return SimpleNamespace(isError=False, content=[SimpleNamespace(text=text)])


class FakeAgent:
    def __init__(self, mcp_session: FakeMcpSession) -> None:
        self.settings = AgentSettings()
        self.session = mcp_session
        self.current_tool_call_id = "call-1"


def make_session(tmp: str, timeout: float = 5.0):
    state = BackendState(approval_timeout=timeout)
    state.audit = AuditLog(Path(tmp) / "audit.jsonl")
    session = state.create_session_object()
    session.session_log = AuditLog(Path(tmp) / "session.jsonl")
    fake_mcp = FakeMcpSession()
    session.agent = FakeAgent(fake_mcp)  # type: ignore[assignment]
    state.sessions[session.id] = session
    return state, session, fake_mcp


async def wait_for_event(session, event_type: str, timeout: float = 2.0) -> dict:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        for event in session.events:
            if event["type"] == event_type:
                return event
        await asyncio.sleep(0.01)
    raise AssertionError(f"event {event_type} was not emitted")


class ApprovalFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_approval_request_preview_and_approve_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state, session, fake_mcp = make_session(tmp)
            task = asyncio.create_task(
                session._approval_callback(
                    WRITE_TOOL,
                    {"parameter": "keepalive_timeout", "value": "65", "dry_run": False},
                )
            )
            requested = await wait_for_event(session, "approval_requested")
            self.assertEqual(requested["tool"], "nginx_set_parameter")
            self.assertIn("DRY RUN", requested["preview"])
            self.assertEqual(requested["call_id"], "call-1")
            self.assertTrue(requested["mutating"])
            self.assertEqual(requested["args"]["dry_run"], False)
            # Preview is always executed with dry_run=True.
            self.assertEqual(fake_mcp.calls[0][1]["dry_run"], True)

            decision = await session.decide_approval(requested["approval_id"], allowed=True, always=False)
            self.assertTrue(decision["allowed"])
            self.assertFalse(decision["always"])
            self.assertEqual(decision["reason"], "approved once")
            result = await asyncio.wait_for(task, 1)
            self.assertEqual(result, ToolApproval(True, "approved once", always=False))

            resolved = await wait_for_event(session, "approval_resolved")
            self.assertTrue(resolved["allowed"])
            self.assertFalse(resolved["always"])

            audit_lines = [json.loads(line) for line in (Path(tmp) / "audit.jsonl").read_text().splitlines()]
            events = [entry["event"] for entry in audit_lines]
            self.assertIn("approval_decision", events)
            decision_entry = next(entry for entry in audit_lines if entry["event"] == "approval_decision")
            self.assertTrue(decision_entry["allowed"])
            self.assertEqual(decision_entry["reason"], "approved once")

    async def test_approval_for_session_sets_always(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _state, session, _fake = make_session(tmp)
            task = asyncio.create_task(
                session._approval_callback(
                    WRITE_TOOL,
                    {"parameter": "keepalive_timeout", "value": "65", "dry_run": False},
                )
            )
            requested = await wait_for_event(session, "approval_requested")
            await session.decide_approval(requested["approval_id"], allowed=True, always=True)
            result = await asyncio.wait_for(task, 1)
            self.assertTrue(result.allowed)
            self.assertTrue(result.always)
            self.assertEqual(result.reason, "approved for this session")

    async def test_deny_ignores_always_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _state, session, _fake = make_session(tmp)
            task = asyncio.create_task(
                session._approval_callback(
                    WRITE_TOOL,
                    {"parameter": "keepalive_timeout", "value": "65", "dry_run": False},
                )
            )
            requested = await wait_for_event(session, "approval_requested")
            result_payload = await session.decide_approval(requested["approval_id"], allowed=False, always=True)
            self.assertFalse(result_payload["allowed"])
            self.assertFalse(result_payload["always"])
            result = await asyncio.wait_for(task, 1)
            self.assertFalse(result.allowed)
            self.assertEqual(result.reason, "denied by user")
            self.assertFalse(session.pending_approvals)

    async def test_double_decision_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _state, session, _fake = make_session(tmp)
            task = asyncio.create_task(
                session._approval_callback(
                    WRITE_TOOL,
                    {"parameter": "keepalive_timeout", "value": "65", "dry_run": False},
                )
            )
            requested = await wait_for_event(session, "approval_requested")
            await session.decide_approval(requested["approval_id"], allowed=False)
            with self.assertRaises(UIError) as ctx:
                await session.decide_approval(requested["approval_id"], allowed=True)
            self.assertEqual(ctx.exception.status_code, 404)
            await asyncio.wait_for(task, 1)

    async def test_expired_request_is_denied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _state, session, _fake = make_session(tmp)
            loop = asyncio.get_running_loop()
            pending = PendingApproval(
                id="expired-approval",
                call_id="call-9",
                tool="nginx_set_parameter",
                args={"parameter": "gzip", "value": "off", "dry_run": False},
                future=loop.create_future(),
                created_at=0.0,
                expires_at=0.0,
            )
            session.pending_approvals[pending.id] = pending
            with self.assertRaises(UIError) as ctx:
                await session.decide_approval(pending.id, allowed=True)
            self.assertEqual(ctx.exception.status_code, 410)
            self.assertEqual(pending.future.result(), ToolApproval(False, "approval expired"))
            resolved = await wait_for_event(session, "approval_resolved")
            self.assertFalse(resolved["allowed"])
            self.assertEqual(resolved["reason"], "expired")

    async def test_timeout_defaults_to_deny(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _state, session, _fake = make_session(tmp, timeout=0.15)
            result = await asyncio.wait_for(
                session._approval_callback(
                    WRITE_TOOL,
                    {"parameter": "keepalive_timeout", "value": "65", "dry_run": False},
                ),
                2,
            )
            self.assertFalse(result.allowed)
            self.assertIn("timed out", result.reason)
            self.assertFalse(session.pending_approvals)
            resolved = await wait_for_event(session, "approval_resolved")
            self.assertFalse(resolved["allowed"])
            self.assertIn("timed out", resolved["reason"])

    async def test_event_stream_replay_and_live(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _state, session, _fake = make_session(tmp)
            await session.emit("user_message", content="one")
            await session.emit("assistant_message", content="two", step=1, final=True)
            stream = session.iter_events(after=1)
            first = await asyncio.wait_for(stream.__anext__(), 1)
            self.assertEqual(first["seq"], 2)
            self.assertEqual(first["content"], "two")
            await session.emit("turn_finished", ok=True)
            second = await asyncio.wait_for(stream.__anext__(), 1)
            self.assertEqual(second["seq"], 3)
            self.assertEqual(second["type"], "turn_finished")
            await stream.aclose()
            self.assertFalse(session.subscribers)


# ---------------------------------------------------------------- API tests
class StubSession:
    def __init__(self, session_id: str = "demo123") -> None:
        self.id = session_id
        self.events: list[dict] = []
        self.received: list[str] = []
        self.decisions: list[tuple] = []
        self.approval_error: UIError | None = None

    def detail(self) -> dict:
        return {
            "id": self.id,
            "title": "Stub conversation",
            "created_at": "2026-01-01T00:00:00.000+00:00",
            "updated_at": "2026-01-01T00:00:00.000+00:00",
            "running": False,
            "message_count": 0,
            "last_preview": "",
            "pending_approval": False,
            "llm_available": True,
            "llm_error": None,
            "events": self.events,
            "agent_settings": {"model": "stub-model", "max_steps": 4},
        }

    def summary(self) -> dict:
        return {key: value for key, value in self.detail().items() if key not in {"events", "agent_settings"}}

    async def send_message(self, content: str) -> dict:
        if not content.strip():
            raise UIError(400, "Message must not be empty.")
        self.received.append(content)
        await self.emit("user_message", content=content)
        return self.summary()

    async def emit(self, event_type: str, **payload) -> dict:
        event = {"seq": len(self.events) + 1, "type": event_type, "ts": "2026-01-01T00:00:00.000+00:00", **payload}
        self.events.append(event)
        return event

    async def iter_events(self, after: int = 0):
        for event in list(self.events):
            if int(event.get("seq", 0)) > after:
                yield event

    async def decide_approval(self, approval_id: str, allowed: bool, always: bool = False) -> dict:
        if self.approval_error is not None:
            raise self.approval_error
        self.decisions.append((approval_id, allowed, always))
        return {"ok": True, "approval_id": approval_id, "allowed": allowed, "always": always and allowed, "reason": "stub"}


class StubBackend:
    def __init__(self) -> None:
        self.session = StubSession()
        self.started = False
        self.audit_args: dict | None = None
        self.host = {"hostname": "stub-host", "nginx": {"state": "active"}, "nginx_parameters": []}

    async def start(self) -> None:
        self.started = True

    async def shutdown(self) -> None:
        self.started = False

    def policy_summary(self) -> dict:
        return {
            "write_enabled": False,
            "allowed_units": ["nginx"],
            "allowed_actions": ["reload"],
            "use_sudo": True,
            "policy_file": "/tmp/policy.toml",
            "audit_log": "/tmp/audit.jsonl",
            "model": "stub-model",
            "max_steps": 4,
            "approval_timeout_seconds": 120.0,
            "nginx_parameters": {},
        }

    def bootstrap_payload(self) -> dict:
        return {
            "app": {"name": "Linux Agent", "version": "test", "backend": "starlette"},
            "host": self.host,
            "policy": self.policy_summary(),
            "tools": [],
            "sessions": [self.session.summary()],
        }

    def session_summaries(self) -> list[dict]:
        return [self.session.summary()]

    def get_session(self, session_id: str):
        if session_id != self.session.id:
            raise UIError(404, "Conversation not found.")
        return self.session

    def read_audit(self, **kwargs) -> dict:
        self.audit_args = kwargs
        return {"entries": [], "total": 0, "path": "/tmp/audit.jsonl"}


TOKEN = "test-token-abc"


class UISecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = StubBackend()
        self.app = create_app(token=TOKEN, state=self.backend)  # type: ignore[arg-type]
        self.client = TestClient(self.app)

    def auth(self, **extra) -> dict:
        return {"X-UI-Token": TOKEN, **extra}

    def test_health_is_public(self) -> None:
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])

    def test_api_requires_token(self) -> None:
        for headers in ({}, {"X-UI-Token": "wrong"}, {"X-UI-Token": ""}):
            response = self.client.get("/api/bootstrap", headers=headers)
            self.assertEqual(response.status_code, 401)
            self.assertIn("error", response.json())
        response = self.client.get("/api/bootstrap", headers=self.auth())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["host"]["hostname"], "stub-host")

    def test_disallowed_origin_is_rejected(self) -> None:
        response = self.client.get(
            "/api/bootstrap",
            headers=self.auth(Origin="https://evil.example"),
        )
        self.assertEqual(response.status_code, 403)
        response = self.client.get(
            "/api/bootstrap",
            headers=self.auth(Origin="http://127.0.0.1:8799"),
        )
        self.assertEqual(response.status_code, 200)
        response = self.client.get(
            "/api/bootstrap",
            headers=self.auth(Origin="https://tauri.localhost"),
        )
        self.assertEqual(response.status_code, 200)

    def test_security_headers_are_present(self) -> None:
        response = self.client.get("/api/bootstrap", headers=self.auth())
        self.assertEqual(response.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(response.headers.get("x-frame-options"), "DENY")
        self.assertEqual(response.headers.get("referrer-policy"), "no-referrer")
        csp = response.headers.get("content-security-policy", "")
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("default-src 'self'", csp)
        self.assertEqual(response.headers.get("cache-control"), "no-store")


class UIApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = StubBackend()
        self.app = create_app(token=TOKEN, state=self.backend)  # type: ignore[arg-type]
        self.client = TestClient(self.app)
        self.headers = {"X-UI-Token": TOKEN}

    def test_send_message_and_validation(self) -> None:
        response = self.client.post(
            "/api/sessions/demo123/messages",
            headers=self.headers,
            json={"content": "hello"},
        )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(self.backend.session.received, ["hello"])

        response = self.client.post(
            "/api/sessions/demo123/messages",
            headers=self.headers,
            json={"content": "   "},
        )
        self.assertEqual(response.status_code, 400)

        response = self.client.post(
            "/api/sessions/demo123/messages",
            headers=self.headers,
            json={"content": 123},
        )
        self.assertEqual(response.status_code, 400)

        response = self.client.post(
            "/api/sessions/missing/messages",
            headers=self.headers,
            json={"content": "hello"},
        )
        self.assertEqual(response.status_code, 404)

    def test_approval_endpoint_maps_decisions(self) -> None:
        url = "/api/sessions/demo123/approval"
        response = self.client.post(url, headers=self.headers, json={"approval_id": "a1", "decision": "approve"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["allowed"])

        response = self.client.post(
            url,
            headers=self.headers,
            json={"approval_id": "a2", "decision": "approve", "always": True},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.backend.session.decisions[-1], ("a2", True, True))

        response = self.client.post(
            url,
            headers=self.headers,
            json={"approval_id": "a3", "decision": "deny", "always": True},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["allowed"])
        self.assertEqual(self.backend.session.decisions[-1], ("a3", False, True))

        response = self.client.post(url, headers=self.headers, json={"approval_id": "a4", "decision": "maybe"})
        self.assertEqual(response.status_code, 400)

        response = self.client.post(url, headers=self.headers, json={"decision": "approve"})
        self.assertEqual(response.status_code, 400)

        self.backend.session.approval_error = UIError(410, "expired")
        response = self.client.post(
            url,
            headers=self.headers,
            json={"approval_id": "a5", "decision": "approve"},
        )
        self.assertEqual(response.status_code, 410)
        self.assertIn("expired", response.json()["error"])

    def test_session_detail_and_unknown_session(self) -> None:
        response = self.client.get("/api/sessions/demo123", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["session"]["id"], "demo123")
        response = self.client.get("/api/sessions/nope", headers=self.headers)
        self.assertEqual(response.status_code, 404)

    def test_audit_filters_are_forwarded(self) -> None:
        response = self.client.get(
            "/api/audit?limit=25&event=approval_decision&ok=false&q=nginx",
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.backend.audit_args,
            {
                "limit": 25,
                "offset": 0,
                "event": "approval_decision",
                "tool": None,
                "ok": "false",
                "query": "nginx",
            },
        )

    def test_event_stream_returns_sse_frames(self) -> None:
        self.backend.session.events = [
            {"seq": 1, "type": "user_message", "ts": "2026-01-01T00:00:00.000+00:00", "content": "one"},
            {"seq": 2, "type": "assistant_message", "ts": "2026-01-01T00:00:01.000+00:00", "content": "two"},
        ]
        with self.client.stream(
            "GET",
            "/api/sessions/demo123/events?after=1",
            headers=self.headers,
        ) as response:
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
            body = "".join(response.iter_text())
        self.assertIn("id: 2", body)
        self.assertIn('"content":"two"', body)
        self.assertNotIn("id: 1", body)
        self.assertTrue(body.rstrip().endswith("}"))


class HostParsingTests(unittest.TestCase):
    def test_system_overview_and_disk_parsing(self) -> None:
        overview = parse_system_overview(
            "Host: demo\nOS: Ubuntu 26.04.1 LTS\nKernel: 7.0.0-43-generic (x86_64)\n"
            "Python: 3.14.4\nUptime: 1.5 hours (booted 2026-11-14 21:43)\n"
            "Load (1m, 5m, 15m): 0.42, 0.76, 0.78\nCPU: 8 logical cores\n"
            "Memory: 8.6 GiB used of 14.9 GiB (6.4 GiB available)\nSystemd: running\nUser: lcsang"
        )
        self.assertEqual(overview["hostname"], "demo")
        self.assertEqual(overview["os"], "Ubuntu 26.04.1 LTS")
        self.assertEqual(overview["load"], [0.42, 0.76, 0.78])
        self.assertEqual(overview["cpu_cores"], 8)
        self.assertEqual(overview["memory"]["percent"], 58)
        self.assertEqual(overview["booted"], "2026-11-14 21:43")

        disk = parse_disk_root(
            "Filesystem Type Size Used Avail Use% Mounted on\n"
            "/dev/nvme0n1p7 ext4 79G 67G 8.1G 90% /"
        )
        self.assertEqual(disk["percent"], 90)
        self.assertEqual(disk["mount"], "/")

    def test_nginx_and_service_parsing(self) -> None:
        from linux_agent.config import load_config

        cfg = load_config()
        params = parse_nginx_parameters(
            "PARAMETER CONTEXT VALUE ALLOWED\n"
            "worker_connections events 768 128-65535\n"
            "keepalive_timeout http unset 0-600 seconds\n",
            cfg,
        )
        self.assertEqual([param["name"] for param in params], ["worker_connections", "keepalive_timeout"])
        self.assertEqual(params[1]["value"], "unset")
        self.assertTrue(params[1]["allowed"])

        status = parse_service_status("   Active: active (running) since Sat 2026-11-14")
        self.assertTrue(status["active"])
        self.assertEqual(status["sub_state"], "running")
        count, preview = parse_failed_units("No failed units.")
        self.assertEqual((count, preview), (0, ""))
        count, _preview = parse_failed_units("foo.service loaded failed failed\nbar.service")
        self.assertEqual(count, 2)


if __name__ == "__main__":
    unittest.main()
