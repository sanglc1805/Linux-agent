from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from starlette.testclient import TestClient

import linux_agent.ui.state as state_module
from linux_agent.agent.client import AgentSettings
from linux_agent.audit import AuditLog
from linux_agent.config import load_config
from linux_agent.ui.app import create_app
from linux_agent.ui.secrets import (
    MemoryKeyringBackend,
    SecretStore,
    SecretStoreError,
)
from linux_agent.ui.state import (
    BackendState,
    EVENT_PAGE_SIZE,
    UIError,
    WRITE_CONFIRMATION_PHRASE,
    rewrite_policy_allow_write,
)

ROOT = Path(__file__).resolve().parents[1]


class UnavailableBackend:
    name = "unavailable"
    available = False

    def get(self, service: str, username: str) -> str | None:
        raise AssertionError("not available")

    def set(self, service: str, username: str, secret: str) -> None:
        raise AssertionError("not available")

    def delete(self, service: str, username: str) -> None:
        raise AssertionError("not available")


class FakeAgent:
    def __init__(
        self,
        session=None,
        *,
        mode: str = "emit",
        llm_available: bool = True,
    ) -> None:
        self.settings = AgentSettings()
        self.llm = object() if llm_available else None
        self.session = self
        self.current_tool_call_id = "call-1"
        self.session_ref = session
        self.mode = mode
        self.runs: list[str] = []
        self.histories: list[list[dict]] = []
        self.started = asyncio.Event()

    async def call_tool(self, name: str, arguments: dict):
        return SimpleNamespace(
            isError=False,
            content=[SimpleNamespace(text=f"DRY RUN: {name} {arguments}")],
        )

    def load_history(self, events: list[dict]) -> None:
        self.histories.append(list(events))

    async def run_turn(self, text: str) -> str:
        self.runs.append(text)
        if self.mode == "sleep":
            self.started.set()
            await asyncio.sleep(30)
        elif self.mode == "approval":
            self.started.set()
            await self.session_ref._approval_callback(
                SimpleNamespace(name="nginx_set_parameter", description="Change nginx"),
                {"parameter": "keepalive_timeout", "value": "65", "dry_run": False},
            )
        elif self.mode == "emit" and self.session_ref is not None:
            await self.session_ref.emit(
                "assistant_message",
                content=f"answer {len(self.runs)}",
                step=1,
                final=True,
            )
        return "done"


def make_config(tmp: str, *, allow_write: bool = False):
    return replace(
        load_config(),
        allow_write=allow_write,
        audit_log=Path(tmp) / "audit.jsonl",
        min_write_interval=0.0,
    )


def make_state(
    tmp: str,
    *,
    config=None,
    secrets: SecretStore | None = None,
    approval_timeout: float | None = None,
    db_name: str = "ui.sqlite3",
) -> BackendState:
    return BackendState(
        config=config or make_config(tmp),
        approval_timeout=approval_timeout,
        store_path=Path(tmp) / db_name,
        secrets_store=secrets or SecretStore(MemoryKeyringBackend()),
    )


def attach_agent(
    state: BackendState,
    session,
    *,
    mode: str = "emit",
    llm_available: bool = True,
):
    agent = FakeAgent(session, mode=mode, llm_available=llm_available)
    session.agent = agent  # type: ignore[assignment]
    session.llm = agent.llm if llm_available else None
    session.llm_error = None if llm_available else "Language model is not configured."
    session.session_log = AuditLog(Path(state.store_path).parent / f"session-{session.id}.jsonl")
    return agent


async def wait_until(predicate, timeout: float = 2.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition was not met in time")


def wait_for_event(session, event_type: str) -> dict:
    for event in session.events:
        if event["type"] == event_type:
            return event
    raise AssertionError(f"event {event_type} was not emitted")


class PersistenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_session_events_restore_after_new_backend(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = make_state(tmp)
            session = await state.new_session()
            attach_agent(state, session)
            await session.emit("user_message", content="check disk")
            await session.emit("assistant_message", content="disk is healthy", step=1, final=True)
            session.title = "Disk check"
            state.persist_session(session)

            restored_state = make_state(tmp)
            self.assertEqual(restored_state.sessions, {})
            restored_state.restore_sessions()
            restored = restored_state.get_session(session.id)
            self.assertEqual(restored.title, "Disk check")
            self.assertEqual(restored.message_count, 2)
            self.assertEqual(restored.seq, 2)
            self.assertEqual(restored.last_preview, "disk is healthy")
            self.assertEqual([e["seq"] for e in restored.events], [1, 2])
            self.assertEqual(restored.events[0]["content"], "check disk")
            detail = restored.detail()
            self.assertEqual(detail["event_count"], 2)
            self.assertFalse(detail["has_older"])

            # New events continue after the restored sequence without replacing.
            await restored.emit("user_message", content="check memory")
            self.assertEqual(restored.seq, 3)
            self.assertEqual(restored.message_count, 3)
            self.assertEqual(restored_state.store.count_events(session.id), 3)

    async def test_session_search_rename_pin_delete_and_restore(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = make_state(tmp)
            first = await state.new_session()
            second = await state.new_session()
            await first.emit("user_message", content="Investigate SecretPlan service")
            await first.emit("assistant_message", content="All good", final=True)
            await second.emit("user_message", content="Unrelated topic")
            state.update_session(first.id, title="  Renamed   conversation ")
            state.update_session(first.id, pinned=True)
            state.update_session(second.id, title="Second conversation")

            summary = state.session_summaries()[0]
            self.assertEqual(summary["id"], first.id)
            self.assertTrue(summary["pinned"])
            self.assertEqual(summary["title"], "Renamed conversation")

            found = state.session_summaries(query="secretplan")
            self.assertEqual([item["id"] for item in found], [first.id])
            self.assertEqual(state.session_summaries(query="no-such-text"), [])
            found_by_title = state.session_summaries(query="second conversation")
            self.assertEqual([item["id"] for item in found_by_title], [second.id])

            with self.assertRaises(UIError):
                state.update_session(first.id, title="   ")
            with self.assertRaises(UIError):
                state.update_session(first.id, title="x" * 121)

            await state.delete_session(first.id)
            self.assertNotIn(first.id, state.sessions)
            self.assertEqual([item["id"] for item in state.session_summaries()], [second.id])
            with_deleted = state.session_summaries(include_deleted=True)
            deleted_item = next(item for item in with_deleted if item["id"] == first.id)
            self.assertIsNotNone(deleted_item["deleted_at"])
            self.assertFalse(deleted_item["pinned"])

            restored = await state.restore_session(first.id)
            self.assertIsNone(restored["deleted_at"])
            self.assertIn(first.id, state.sessions)
            self.assertEqual(len(state.get_session(first.id).events), 2)
            with self.assertRaises(UIError) as ctx:
                await state.restore_session(first.id)
            self.assertEqual(ctx.exception.status_code, 409)
            with self.assertRaises(UIError) as ctx:
                await state.restore_session("missing")
            self.assertEqual(ctx.exception.status_code, 404)

            await state.delete_session(first.id, hard=True)
            self.assertIsNone(state.store.get_session(first.id))
            self.assertEqual(state.store.count_events(first.id), 0)

    async def test_soft_delete_persists_across_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = make_state(tmp)
            session = await state.new_session()
            attach_agent(state, session)
            await session.emit("user_message", content="hello")
            await state.delete_session(session.id)

            restarted = make_state(tmp)
            restarted.restore_sessions()
            self.assertNotIn(session.id, restarted.sessions)
            deleted = restarted.session_summaries(include_deleted=True)
            self.assertEqual([item["id"] for item in deleted], [session.id])
            self.assertIsNotNone(deleted[0]["deleted_at"])

    async def test_older_event_pagination_after_memory_trim(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(state_module, "EVENT_MEMORY_LIMIT", 20), mock.patch.object(
                state_module, "EVENT_MEMORY_TRIM", 10
            ):
                state = make_state(tmp)
                session = await state.new_session()
                for index in range(1, 26):
                    await session.emit("assistant_message", content=f"m{index}", final=False)
                self.assertEqual(
                    [event["seq"] for event in session.events], list(range(12, 26))
                )
                detail = session.detail()
                self.assertTrue(detail["has_older"])
                self.assertEqual(detail["event_count"], 25)
                self.assertEqual(detail["oldest_seq"], 12)

                page = session.load_event_page(12, limit=5)
                self.assertEqual([event["seq"] for event in page["events"]], [7, 8, 9, 10, 11])
                self.assertTrue(page["has_older"])
                self.assertEqual(page["oldest_seq"], 7)
                second = session.load_event_page(7, limit=10)
                self.assertEqual(
                    [event["seq"] for event in second["events"]], list(range(1, 7))
                )
                self.assertFalse(second["has_older"])

                restarted = make_state(tmp)
                restarted.restore_sessions()
                restored = restarted.get_session(session.id)
                # A restored session only loads the latest EVENT_MEMORY_TRIM events.
                self.assertEqual(
                    [event["seq"] for event in restored.events], list(range(16, 26))
                )
                self.assertEqual(restored.seq, 25)
                # The event stream can replay history older than the in-memory window.
                stream = restored.iter_events(after=5)
                replayed = []
                try:
                    for _ in range(20):
                        replayed.append(await asyncio.wait_for(stream.__anext__(), 1))
                finally:
                    await stream.aclose()
                self.assertEqual([event["seq"] for event in replayed], list(range(6, 26)))

                # Pagination works for a newest page request too.
                latest = restored.load_event_page(999, limit=3)
                self.assertEqual([e["seq"] for e in latest["events"]], [23, 24, 25])
                self.assertTrue(latest["has_older"])

    async def test_export_markdown_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = make_state(tmp)
            session = await state.new_session()
            session.title = "Nginx / plan"
            await session.emit("user_message", content="Change nginx")
            await session.emit("assistant_message", content="Here is the plan", step=1, final=True)
            await session.emit(
                "tool_started", id="c1", tool="nginx_set_parameter", args={"value": "1m"}
            )
            await session.emit(
                "tool_result", id="c1", tool="nginx_set_parameter", ok=True, output="DRY RUN"
            )
            await session.emit("error", message="Something failed")
            await session.emit("turn_cancelled", message="Turn cancelled by user.")

            markdown, media, filename = session.export_data("markdown")
            self.assertIn("text/markdown", media)
            self.assertTrue(filename.endswith(".md"))
            self.assertIn("# Nginx / plan", markdown)
            self.assertIn("Change nginx", markdown)
            self.assertIn("nginx_set_parameter", markdown)
            self.assertIn("DRY RUN", markdown)
            self.assertIn("Turn cancelled", markdown)

            raw, media, filename = session.export_data("json")
            self.assertIn("application/json", media)
            self.assertTrue(filename.endswith(".json"))
            payload = json.loads(raw)
            self.assertEqual(payload["session"]["id"], session.id)
            self.assertEqual(len(payload["events"]), 6)
            self.assertEqual(payload["events"][0]["content"], "Change nginx")

            with self.assertRaises(UIError) as ctx:
                session.export_data("pdf")
            self.assertEqual(ctx.exception.status_code, 400)


class TurnControlTests(unittest.IsolatedAsyncioTestCase):
    async def test_stop_generating_cancels_turn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = make_state(tmp)
            session = await state.new_session()
            agent = attach_agent(state, session, mode="sleep")
            await session.send_message("long task")
            await asyncio.wait_for(agent.started.wait(), 1)
            self.assertTrue(session.running)

            result = await session.cancel()
            self.assertTrue(result["cancelled"])
            self.assertFalse(session.running)
            self.assertEqual(agent.runs, ["long task"])
            types = [event["type"] for event in session.events]
            self.assertIn("turn_cancelled", types)
            self.assertIn("turn_finished", types)
            finished = wait_for_event(session, "turn_finished")
            self.assertTrue(finished["cancelled"])
            self.assertFalse(finished["ok"])
            audit_events = [
                json.loads(line)["event"]
                for line in (Path(tmp) / "audit.jsonl").read_text().splitlines()
            ]
            self.assertIn("turn_cancelled", audit_events)

            # Calling cancel again is harmless.
            second = await session.cancel()
            self.assertFalse(second["cancelled"])

    async def test_cancel_resolves_pending_approval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = make_state(tmp)
            session = await state.new_session()
            agent = attach_agent(state, session, mode="approval")
            await session.send_message("change nginx")
            await wait_until(lambda: bool(session.pending_approvals))
            self.assertEqual(agent.runs, ["change nginx"])

            result = await session.cancel()
            self.assertTrue(result["cancelled"])
            self.assertFalse(session.pending_approvals)
            resolved = wait_for_event(session, "approval_resolved")
            self.assertFalse(resolved["allowed"])
            self.assertEqual(resolved["reason"], "cancelled")
            cancelled = wait_for_event(session, "turn_cancelled")
            self.assertIn("cancelled", cancelled["message"].lower())

    async def test_retry_last_removes_previous_turn_and_reruns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = make_state(tmp)
            session = await state.new_session()
            agent = attach_agent(state, session)
            await session.send_message("hello")
            await wait_until(
                lambda: not session.running
                and any(e["type"] == "turn_finished" for e in session.events)
            )
            self.assertEqual(agent.runs, ["hello"])
            self.assertEqual(session.message_count, 2)
            self.assertEqual([e["type"] for e in session.events], ["user_message", "assistant_message", "turn_finished"])

            summary = await session.retry_last()
            self.assertTrue(summary["running"])
            with self.assertRaises(UIError) as ctx:
                await session.retry_last()
            self.assertEqual(ctx.exception.status_code, 409)
            await wait_until(
                lambda: not session.running and len(agent.runs) == 2
            )
            self.assertEqual(agent.runs, ["hello", "hello"])
            self.assertEqual(session.message_count, 2)
            self.assertEqual(
                [e["type"] for e in session.events],
                ["user_message", "assistant_message", "turn_finished"],
            )
            # The previous first-turn events were deleted and re-created with new seqs.
            self.assertGreater(session.events[0]["seq"], 3)
            self.assertEqual(session.events[1]["content"], "answer 2")
            self.assertEqual(state.store.count_events(session.id), 3)

    async def test_retry_requires_llm_before_deleting_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = make_state(tmp)
            session = await state.new_session()
            attach_agent(state, session, llm_available=False)
            await session.emit("user_message", content="hello")
            await session.emit("assistant_message", content="old answer", final=True)
            before = state.store.count_events(session.id)

            with self.assertRaises(UIError) as ctx:
                await session.retry_last()
            self.assertEqual(ctx.exception.status_code, 503)
            self.assertEqual(state.store.count_events(session.id), before)
            self.assertEqual(session.message_count, 2)

    async def test_regenerate_last_replaces_answer_and_restores_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = make_state(tmp)
            session = await state.new_session()
            agent = attach_agent(state, session)
            await session.send_message("hello")
            await wait_until(
                lambda: not session.running
                and any(e["type"] == "turn_finished" for e in session.events)
            )
            self.assertEqual(agent.runs, ["hello"])
            self.assertEqual(session.events[1]["content"], "answer 1")
            self.assertEqual(session.message_count, 2)

            summary = await session.regenerate_last()
            self.assertTrue(summary["running"])
            await wait_until(lambda: not session.running and len(agent.runs) == 2)
            self.assertEqual(agent.runs, ["hello", "hello"])
            # The original user message is kept; the assistant answer is replaced.
            self.assertEqual(
                [e["type"] for e in session.events],
                ["user_message", "assistant_message", "turn_finished"],
            )
            self.assertEqual(session.events[0]["content"], "hello")
            self.assertEqual(session.events[1]["content"], "answer 2")
            # Context restoration excluded the kept user message before re-running.
            self.assertEqual(agent.histories[-1], [])
            self.assertEqual(session.message_count, 2)
            self.assertEqual(state.store.count_events(session.id), 3)

    async def test_regenerate_requires_user_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = make_state(tmp)
            session = await state.new_session()
            attach_agent(state, session)
            with self.assertRaises(UIError) as ctx:
                await session.regenerate_last()
            self.assertEqual(ctx.exception.status_code, 400)


class SettingsKeyringTests(unittest.IsolatedAsyncioTestCase):
    async def test_settings_validation_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "GROQ_API_KEY": "",
                "OPENAI_API_KEY": "",
                "LINUX_AGENT_APPROVAL_TIMEOUT": "",
            }
            with mock.patch.dict(os.environ, env):
                state = make_state(tmp)
                session = await state.new_session()
                agent = attach_agent(state, session)
                state.set_api_key("groq", "gsk_test_key_123456")

                payload = state.settings_payload()
                self.assertEqual([p["id"] for p in payload["providers"]], ["groq", "openai"])
                self.assertEqual(payload["write_confirmation_phrase"], WRITE_CONFIRMATION_PHRASE)
                self.assertIn("approval_timeout_range", payload)

                with self.assertRaises(UIError):
                    state.update_settings({"provider": "nope"})
                with self.assertRaises(UIError):
                    state.update_settings({"model": "unknown-model"})
                with self.assertRaises(UIError):
                    state.update_settings({"approval_timeout_seconds": 1})
                with self.assertRaises(UIError):
                    state.update_settings({"approval_timeout_seconds": 99999})
                with self.assertRaises(UIError):
                    state.update_settings({"approval_timeout_seconds": "abc"})

                updated = state.update_settings({"provider": "openai"})
                self.assertEqual(updated["provider"], "openai")
                self.assertEqual(updated["model"], "gpt-4o-mini")
                self.assertEqual(agent.settings.model, "gpt-4o-mini")

                updated = state.update_settings(
                    {"model": "gpt-4o", "approval_timeout_seconds": 45}
                )
                self.assertEqual(updated["model"], "gpt-4o")
                self.assertEqual(updated["approval_timeout_seconds"], 45.0)
                self.assertEqual(agent.settings.model, "gpt-4o")
                self.assertEqual(state.store.get_setting("provider"), "openai")
                self.assertEqual(state.store.get_setting("model"), "gpt-4o")
                self.assertEqual(state.store.get_setting("approval_timeout_seconds"), 45.0)

                restarted = make_state(tmp)
                self.assertEqual(restarted.provider, "openai")
                self.assertEqual(restarted.model, "gpt-4o")
                self.assertEqual(restarted.approval_timeout, 45.0)

    async def test_keyring_store_delete_and_env_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {"GROQ_API_KEY": "", "OPENAI_API_KEY": ""}
            with mock.patch.dict(os.environ, env):
                backend = MemoryKeyringBackend()
                secrets = SecretStore(backend)
                state = make_state(tmp, secrets=secrets)
                initial = state.settings_payload()["api_keys"]["groq"]
                self.assertEqual(initial["source"], "missing")
                self.assertTrue(initial["keyring_available"])
                self.assertEqual(initial["keyring_backend"], "memory (test)")

                for bad in ("", "short", "has space in it", "x" * 600):
                    with self.assertRaises(UIError) as ctx:
                        state.set_api_key("groq", bad)
                    self.assertEqual(ctx.exception.status_code, 400)
                with self.assertRaises(UIError):
                    state.set_api_key("unknown", "valid_long_key")
                with self.assertRaises(UIError):
                    state.delete_api_key("unknown")

                state.set_api_key("groq", "gsk_keyring_key_123")
                status = state.settings_payload()["api_keys"]["groq"]
                self.assertEqual(status["source"], "keyring")
                self.assertTrue(status["keyring_configured"])
                self.assertTrue(status["configured"])
                self.assertEqual(secrets.get("groq"), "gsk_keyring_key_123")

                # Environment is used only when the keyring has no entry.
                with mock.patch.dict(
                    os.environ, {"GROQ_API_KEY": "gsk_environment_key_456"}
                ):
                    self.assertEqual(secrets.get("groq"), "gsk_keyring_key_123")
                    state.delete_api_key("groq")
                    status = state.settings_payload()["api_keys"]["groq"]
                    self.assertEqual(status["source"], "environment")
                    self.assertTrue(status["env_configured"])
                    self.assertFalse(status["keyring_configured"])
                    self.assertEqual(secrets.get("groq"), "gsk_environment_key_456")
                    state.set_api_key("groq", "gsk_keyring_key_789")
                    status = state.settings_payload()["api_keys"]["groq"]
                    self.assertEqual(status["source"], "keyring")
                    self.assertEqual(secrets.get("groq"), "gsk_keyring_key_789")

    async def test_missing_os_keyring_reports_503_and_uses_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(
                os.environ, {"GROQ_API_KEY": "gsk_env_fallback_12345"}
            ):
                secrets = SecretStore(UnavailableBackend())
                state = make_state(tmp, secrets=secrets)
                status = state.settings_payload()["api_keys"]["groq"]
                self.assertFalse(status["keyring_available"])
                self.assertEqual(status["source"], "environment")
                self.assertTrue(status["env_configured"])
                with self.assertRaises(UIError) as ctx:
                    state.set_api_key("groq", "gsk_new_key_123456")
                self.assertEqual(ctx.exception.status_code, 503)
                with self.assertRaises(UIError) as ctx:
                    state.delete_api_key("groq")
                self.assertEqual(ctx.exception.status_code, 503)
                self.assertEqual(secrets.get("groq"), "gsk_env_fallback_12345")


class WriteGateTests(unittest.IsolatedAsyncioTestCase):
    def _policy_copy(self, tmp: str) -> Path:
        path = Path(tmp) / "policy.toml"
        path.write_text(
            (ROOT / "config" / "policy.toml").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        return path

    async def test_rewrite_only_changes_allow_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self._policy_copy(tmp)
            original = path.read_text(encoding="utf-8")
            rewrite_policy_allow_write(path, True)
            updated = path.read_text(encoding="utf-8")
            self.assertIn("allow_write = true", updated)
            self.assertNotIn("allow_write = false", updated)
            self.assertEqual(updated.replace("allow_write = true", "allow_write = false"), original)
            rewrite_policy_allow_write(path, False)
            self.assertEqual(path.read_text(encoding="utf-8"), original)

            with self.assertRaises((OSError, ValueError)):
                rewrite_policy_allow_write(Path(tmp) / "missing.toml", True)

    async def test_write_gate_confirmation_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            policy_path = self._policy_copy(tmp)
            with mock.patch.dict(os.environ, {"LINUX_AGENT_ALLOW_WRITE": ""}):
                cfg = replace(load_config(policy_path), audit_log=Path(tmp) / "audit.jsonl")
                state = make_state(tmp, config=cfg)
                self.assertFalse(state.settings_payload()["write_enabled"])

                for confirmation in ("", "enable write access", "ENABLE WRITE", "wrong"):
                    with self.assertRaises(UIError) as ctx:
                        await state.set_write_gate(True, confirmation)
                    self.assertEqual(ctx.exception.status_code, 400)
                self.assertFalse(state.config.allow_write)

                result = await state.set_write_gate(True, WRITE_CONFIRMATION_PHRASE)
                self.assertTrue(result["ok"])
                self.assertTrue(state.config.allow_write)
                self.assertTrue(result["policy"]["write_enabled"])
                self.assertTrue(result["settings"]["write_enabled"])
                self.assertIn("allow_write = true", policy_path.read_text(encoding="utf-8"))
                reloaded = load_config(policy_path)
                self.assertTrue(reloaded.allow_write)

                audit_lines = [
                    json.loads(line)
                    for line in (Path(tmp) / "audit.jsonl").read_text().splitlines()
                ]
                gate_entry = next(
                    entry for entry in audit_lines if entry["event"] == "write_gate_changed"
                )
                self.assertTrue(gate_entry["enabled"])
                self.assertTrue(gate_entry["confirmation_used"])

                # Disabling does not require the confirmation phrase.
                result = await state.set_write_gate(False)
                self.assertFalse(state.config.allow_write)
                self.assertFalse(result["policy"]["write_enabled"])
                self.assertIn("allow_write = false", policy_path.read_text(encoding="utf-8"))

    async def test_write_gate_blocks_running_turn_and_env_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            policy_path = self._policy_copy(tmp)
            with mock.patch.dict(os.environ, {"LINUX_AGENT_ALLOW_WRITE": ""}):
                cfg = replace(load_config(policy_path), audit_log=Path(tmp) / "audit.jsonl")
                state = make_state(tmp, config=cfg)
                session = await state.new_session()
                session.running = True
                with self.assertRaises(UIError) as ctx:
                    await state.set_write_gate(True, WRITE_CONFIRMATION_PHRASE)
                self.assertEqual(ctx.exception.status_code, 409)

            with mock.patch.dict(os.environ, {"LINUX_AGENT_ALLOW_WRITE": "1"}):
                with self.assertRaises(UIError) as ctx:
                    await state.set_write_gate(False)
                self.assertEqual(ctx.exception.status_code, 409)
            with mock.patch.dict(os.environ, {"LINUX_AGENT_ALLOW_WRITE": "0"}):
                with self.assertRaises(UIError) as ctx:
                    await state.set_write_gate(True, WRITE_CONFIRMATION_PHRASE)
                self.assertEqual(ctx.exception.status_code, 409)

    async def test_write_gate_restarts_catalog_and_session_runtimes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            policy_path = self._policy_copy(tmp)
            with mock.patch.dict(os.environ, {"LINUX_AGENT_ALLOW_WRITE": ""}):
                cfg = replace(load_config(policy_path), audit_log=Path(tmp) / "audit.jsonl")
                state = make_state(tmp, config=cfg)
                calls: list[str] = []

                async def stop_runtime() -> None:
                    calls.append("session-stop")

                async def close_catalog() -> None:
                    calls.append("catalog-close")

                async def start_catalog() -> None:
                    calls.append("catalog-start")

                state.sessions["fake"] = SimpleNamespace(  # type: ignore[assignment]
                    running=False, stop_runtime=stop_runtime
                )
                state.started = True
                state._close_catalog = close_catalog  # type: ignore[method-assign]
                state._start_catalog = start_catalog  # type: ignore[method-assign]
                result = await state.set_write_gate(True, WRITE_CONFIRMATION_PHRASE)
                self.assertTrue(result["ok"])
                self.assertEqual(
                    calls,
                    ["session-stop", "catalog-close", "catalog-start"],
                )


class FeatureApiTests(unittest.TestCase):
    TOKEN = "feature-api-token"

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        policy_path = Path(self.tmp.name) / "policy.toml"
        policy_path.write_text(
            (ROOT / "config" / "policy.toml").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        env_patch = mock.patch.dict(
            os.environ,
            {
                "LINUX_AGENT_ALLOW_WRITE": "",
                "GROQ_API_KEY": "",
                "OPENAI_API_KEY": "",
                "LINUX_AGENT_APPROVAL_TIMEOUT": "",
            },
        )
        env_patch.start()
        self.addCleanup(env_patch.stop)
        cfg = replace(load_config(policy_path), audit_log=Path(self.tmp.name) / "audit.jsonl")
        self.state = make_state(self.tmp.name, config=cfg)
        self.state.restore_sessions()

        async def seed():
            session = await self.state.new_session()
            agent = attach_agent(self.state, session)
            await session.emit("user_message", content="find needle word")
            await session.emit("assistant_message", content="found it", step=1, final=True)
            return session, agent

        self.session, self.agent = asyncio.run(seed())
        self.app = create_app(token=self.TOKEN, state=self.state)
        self.client = TestClient(self.app)
        self.headers = {"X-UI-Token": self.TOKEN}

    def test_new_routes_require_token(self) -> None:
        for path in (
            "/api/settings",
            f"/api/sessions/{self.session.id}/export",
            f"/api/sessions/{self.session.id}/events/history?before=10",
        ):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 401, path)

    def test_session_search_rename_pin_soft_delete_restore(self) -> None:
        response = self.client.get("/api/sessions?q=needle", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([s["id"] for s in response.json()["sessions"]], [self.session.id])

        response = self.client.patch(
            f"/api/sessions/{self.session.id}",
            headers=self.headers,
            json={"title": "  API title  ", "pinned": True},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["session"]["title"], "API title")
        self.assertTrue(response.json()["session"]["pinned"])

        response = self.client.patch(
            f"/api/sessions/{self.session.id}", headers=self.headers, json={"title": ""}
        )
        self.assertEqual(response.status_code, 400)
        response = self.client.patch(
            f"/api/sessions/{self.session.id}", headers=self.headers, json={"pinned": "yes"}
        )
        self.assertEqual(response.status_code, 400)
        response = self.client.patch(
            f"/api/sessions/{self.session.id}", headers=self.headers, json={}
        )
        self.assertEqual(response.status_code, 400)
        response = self.client.patch(
            "/api/sessions/missing", headers=self.headers, json={"title": "x"}
        )
        self.assertEqual(response.status_code, 404)

        response = self.client.delete(
            f"/api/sessions/{self.session.id}", headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        listed = self.client.get("/api/sessions", headers=self.headers).json()["sessions"]
        self.assertEqual(listed, [])
        deleted = self.client.get(
            "/api/sessions?include_deleted=1", headers=self.headers
        ).json()["sessions"]
        self.assertEqual([s["id"] for s in deleted], [self.session.id])
        self.assertIsNotNone(deleted[0]["deleted_at"])

        response = self.client.post(
            f"/api/sessions/{self.session.id}/restore", headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["session"]["deleted_at"])
        response = self.client.post(
            f"/api/sessions/{self.session.id}/restore", headers=self.headers
        )
        self.assertEqual(response.status_code, 409)
        response = self.client.post("/api/sessions/missing/restore", headers=self.headers)
        self.assertEqual(response.status_code, 404)

        response = self.client.delete(
            f"/api/sessions/{self.session.id}?hard=1", headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        all_sessions = self.client.get(
            "/api/sessions?include_deleted=1", headers=self.headers
        ).json()["sessions"]
        self.assertEqual(all_sessions, [])

    def test_export_and_event_history_routes(self) -> None:
        response = self.client.get(
            f"/api/sessions/{self.session.id}/export?format=markdown", headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment; filename=", response.headers["content-disposition"])
        self.assertIn("find needle word", response.text)

        response = self.client.get(
            f"/api/sessions/{self.session.id}/export?format=json", headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.text)
        self.assertEqual(len(payload["events"]), 2)

        response = self.client.get(
            f"/api/sessions/{self.session.id}/export?format=pdf", headers=self.headers
        )
        self.assertEqual(response.status_code, 400)

        response = self.client.get(
            f"/api/sessions/{self.session.id}/events/history?before=2&limit=1",
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual([e["seq"] for e in data["events"]], [1])
        self.assertFalse(data["has_older"])
        self.assertEqual(data["oldest_seq"], 1)

        for query in ("before=0", "before=abc", "before=2&limit=x"):
            response = self.client.get(
                f"/api/sessions/{self.session.id}/events/history?{query}",
                headers=self.headers,
            )
            self.assertEqual(response.status_code, 400, query)

    def test_turn_control_routes_when_idle(self) -> None:
        response = self.client.post(
            f"/api/sessions/{self.session.id}/cancel", headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["cancelled"])

        # The seeded session has a user message, so retry/regenerate would start
        # a real turn with the fake agent. Use an empty session for validation.
        empty = asyncio.run(self.state.new_session())

        async def attach():
            attach_agent(self.state, empty)

        asyncio.run(attach())
        # Remove the seeded user message from this new session: there is none.
        response = self.client.post(
            f"/api/sessions/{empty.id}/retry", headers=self.headers
        )
        self.assertEqual(response.status_code, 400)
        response = self.client.post(
            f"/api/sessions/{empty.id}/regenerate", headers=self.headers
        )
        self.assertEqual(response.status_code, 400)
        response = self.client.post("/api/sessions/missing/cancel", headers=self.headers)
        self.assertEqual(response.status_code, 404)

    def test_settings_keyring_and_write_gate_routes(self) -> None:
        response = self.client.get("/api/settings", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["settings"]["provider"], "groq")
        self.assertIn("policy", data)

        response = self.client.patch(
            "/api/settings",
            headers=self.headers,
            json={"model": "llama-3.1-8b-instant", "approval_timeout_seconds": 30},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["settings"]["model"], "llama-3.1-8b-instant")
        self.assertEqual(response.json()["settings"]["approval_timeout_seconds"], 30.0)

        response = self.client.patch(
            "/api/settings", headers=self.headers, json={"model": "bogus"}
        )
        self.assertEqual(response.status_code, 400)

        response = self.client.post(
            "/api/settings/api-key",
            headers=self.headers,
            json={"provider": "groq", "api_key": "gsk_api_key_123456"},
        )
        self.assertEqual(response.status_code, 200)
        status = response.json()["settings"]["api_keys"]["groq"]
        self.assertEqual(status["source"], "keyring")

        response = self.client.post(
            "/api/settings/api-key",
            headers=self.headers,
            json={"provider": "groq", "api_key": 123},
        )
        self.assertEqual(response.status_code, 400)

        response = self.client.delete(
            "/api/settings/api-key?provider=groq", headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["settings"]["api_keys"]["groq"]["source"], "missing")

        response = self.client.post(
            "/api/settings/write-gate",
            headers=self.headers,
            json={"enable": True, "confirmation": "wrong"},
        )
        self.assertEqual(response.status_code, 400)
        response = self.client.post(
            "/api/settings/write-gate",
            headers=self.headers,
            json={"enable": "yes", "confirmation": WRITE_CONFIRMATION_PHRASE},
        )
        self.assertEqual(response.status_code, 400)

        response = self.client.post(
            "/api/settings/write-gate",
            headers=self.headers,
            json={"enable": True, "confirmation": WRITE_CONFIRMATION_PHRASE},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["policy"]["write_enabled"])
        self.assertIn(
            "allow_write = true",
            (Path(self.tmp.name) / "policy.toml").read_text(encoding="utf-8"),
        )

        response = self.client.post(
            "/api/settings/write-gate", headers=self.headers, json={"enable": False}
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["policy"]["write_enabled"])


if __name__ == "__main__":
    unittest.main()
