from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest import mock

from linux_agent.adapters import AdapterRegistry
from linux_agent.agent.client import open_stdio_session
from linux_agent.audit import AuditLog
from linux_agent.config import load_config
from linux_agent.errors import PolicyError, ToolExecutionError, ValidationError
from linux_agent.runtime import Runtime

ROOT = Path(__file__).resolve().parents[1]

SAMPLES = {
    ("postgresql", "postgresql/postgresql.conf"): (
        "# main settings\n"
        "listen_addresses = 'localhost'\n"
        "port = 5432\n"
        "max_connections = 100\n"
        "shared_buffers = 128MB\n"
        "wal_level = replica\n"
    ),
    ("postgresql", "postgresql/pg_hba.conf"): (
        "local all all peer\n"
        "host all all 127.0.0.1/32 scram-sha-256\n"
        "host all all ::1/128 scram-sha-256\n"
    ),
    ("redis", "redis/redis.conf"): (
        "bind 127.0.0.1\n"
        "protected-mode yes\n"
        "port 6379\n"
        "appendonly yes\n"
        "maxmemory 256mb\n"
        "maxmemory-policy allkeys-lru\n"
        "save 900 1\n"
    ),
    ("ssh", "ssh/sshd_config"): (
        "Port 22\n"
        "PermitRootLogin prohibit-password\n"
        "PasswordAuthentication no\n"
        "PubkeyAuthentication yes\n"
        "Subsystem sftp /usr/lib/openssh/sftp-server\n"
    ),
    ("cron", "cron.d/backup-job"): "*/5 * * * * root /usr/bin/true\n",
    ("compose", "compose/compose.yaml"): (
        "services:\n"
        "  web:\n"
        "    image: nginx:1.27\n"
        "    ports:\n"
        "      - \"8080:80\"\n"
    ),
    ("systemd", "systemd/demo.service"): (
        "[Unit]\n"
        "Description=Demo\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        "ExecStart=/bin/true\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    ),
}

INVALID_SAMPLES = [
    ("postgresql", "postgresql/postgresql.conf", "port = 99999\n"),
    ("postgresql", "postgresql/postgresql.conf", "port = not-a-port\n"),
    ("postgresql", "postgresql/pg_hba.conf", "host all all 127.0.0.1/32 magic-method\n"),
    ("postgresql", "postgresql/pg_hba.conf", "host all all\n"),
    ("redis", "redis/redis.conf", "not-a-real-directive yes\n"),
    ("redis", "redis/redis.conf", "port 70000\n"),
    ("redis", "redis/redis.conf", "protected-mode maybe\n"),
    ("ssh", "ssh/sshd_config", "NotARealKeyword yes\n"),
    ("ssh", "ssh/sshd_config", "PermitRootLogin maybe\n"),
    ("ssh", "ssh/sshd_config", "Port 99999\n"),
    ("cron", "cron.d/job", "1 2 3 4 root /usr/bin/true\n"),
    ("cron", "cron.d/job", "61 * * * * root /usr/bin/true\n"),
    ("cron", "cron.d/job", "  * * * * * root /usr/bin/true\n"),
    ("cron", "cron.d/bad.name", "*/5 * * * * root /usr/bin/true\n"),
    ("compose", "compose/compose.yaml", "version: '3'\n"),
    ("compose", "compose/compose.yaml", "services:\n\tweb:\n    image: nginx\n"),
    ("compose", "compose/compose.yaml", "services:\n  web:\n    image: nginx\nservices:\n  db:\n    image: redis\n"),
    ("systemd", "systemd/bad.service", "[Unit]\nDescription=No service section\n"),
    ("systemd", "systemd/bad.service", "[Service]\nType=oneshot\nExecStart=relative/binary\n"),
    ("systemd", "systemd/bad.service", "[Bogus]\nKey=Value\n"),
]


@contextmanager
def adapter_env(root: Path, backup: Path):
    values = {
        "LINUX_AGENT_CONFIG_ROOTS": str(root),
        "LINUX_AGENT_CONFIG_BACKUP_DIR": str(backup),
        "LINUX_AGENT_MIN_WRITE_INTERVAL": "0",
    }
    with mock.patch.dict(os.environ, values):
        yield


def make_registry(tmp: Path, *, allow_write: bool = True) -> tuple[AdapterRegistry, Path]:
    root = tmp / "etc"
    for name in ("postgresql", "redis", "ssh", "cron.d", "compose", "systemd"):
        (root / name).mkdir(parents=True, exist_ok=True)
    cfg = replace(
        load_config(),
        allow_write=allow_write,
        audit_log=tmp / "audit.jsonl",
        min_write_interval=0.0,
    )
    runtime = Runtime(cfg, AuditLog(cfg.audit_log))
    return AdapterRegistry(cfg, runtime), root


class AdapterValidationTests(unittest.TestCase):
    def test_valid_samples_for_every_adapter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry, root = make_registry(Path(tmp))
            with adapter_env(root, Path(tmp) / "backups"):
                for (adapter, relative), content in SAMPLES.items():
                    with self.subTest(adapter=adapter, path=relative):
                        path = root / relative
                        result = registry.validate(adapter, str(path), content)
                        self.assertTrue(result["ok"])
                        self.assertEqual(result["adapter"], adapter)
                        self.assertEqual(result["path"], str(path.resolve()))
                        test = registry.test(adapter, str(path), content)
                        self.assertTrue(test["ok"], test.get("detail"))
                names = [item["name"] for item in registry.describe()]
                self.assertEqual(
                    sorted(names),
                    ["compose", "cron", "postgresql", "redis", "ssh", "systemd"],
                )

    def test_invalid_samples_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry, root = make_registry(Path(tmp))
            with adapter_env(root, Path(tmp) / "backups"):
                for adapter, relative, content in INVALID_SAMPLES:
                    with self.subTest(adapter=adapter, content=content):
                        with self.assertRaises(ValidationError):
                            registry.validate(adapter, str(root / relative), content)

    def test_path_confinement_and_naming(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry, root = make_registry(Path(tmp))
            with adapter_env(root, Path(tmp) / "backups"):
                with self.assertRaises(ValidationError):
                    registry.resolve("postgresql", str(Path(tmp) / "outside.conf"))
                with self.assertRaises(ValidationError):
                    registry.resolve("postgresql", str(root / "redis" / "ssh.conf"))
                with self.assertRaises(ValidationError):
                    registry.resolve("unknown", str(root / "x.conf"))
                # Allowed roots from policy config are also honoured.
                extra = Path(tmp) / "extra"
                extra.mkdir()
                cfg = replace(registry.config, raw={**registry.config.raw, "config_adapters": {"roots": [str(extra)]}})
                registry2 = AdapterRegistry(cfg, registry.runtime)
                with mock.patch.dict(os.environ, {"LINUX_AGENT_CONFIG_ROOTS": ""}):
                    _adapter, resolved = registry2.resolve("redis", str(extra / "redis.conf"))
                    self.assertEqual(resolved, (extra / "redis.conf").resolve())


class AdapterApplyRollbackTests(unittest.TestCase):
    def test_dry_run_does_not_write_or_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry, root = make_registry(Path(tmp), allow_write=False)
            backup = Path(tmp) / "backups"
            with adapter_env(root, backup):
                path = root / "cron.d" / "job"
                result = registry.apply("cron", str(path), "*/5 * * * * root /usr/bin/true\n")
                self.assertTrue(result["dry_run"])
                self.assertFalse(result["applied"])
                self.assertTrue(result["would_create"])
                self.assertIn("+++", result["diff"])
                self.assertFalse(path.exists())
                self.assertFalse(backup.exists())
                # dry_run=false requires allow_write.
                with self.assertRaises(PolicyError):
                    registry.apply(
                        "cron", str(path), "*/5 * * * * root /usr/bin/true\n", dry_run=False
                    )

    def test_apply_backup_and_rollback_cycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry, root = make_registry(Path(tmp))
            backup = Path(tmp) / "backups"
            with adapter_env(root, backup):
                path = root / "redis" / "redis.conf"
                original = SAMPLES[("redis", "redis/redis.conf")]
                path.write_text(original, encoding="utf-8")
                updated = original.replace("port 6379", "port 6380")

                applied = registry.apply("redis", str(path), updated, dry_run=False)
                self.assertTrue(applied["applied"])
                self.assertTrue(applied["test_ok"])
                self.assertEqual(path.read_text(encoding="utf-8"), updated)
                self.assertIn("port 6379", applied["diff"])
                self.assertIn("port 6380", applied["diff"])

                backups = registry.list_backups("redis", str(path))
                self.assertEqual(len(backups), 1)
                self.assertEqual(backups[0]["id"], applied["backup_id"])
                self.assertTrue(backups[0]["had_file"])
                diff = registry.backup_diff("redis", str(path), applied["backup_id"])
                self.assertIn("-port 6380", diff["diff"])
                self.assertIn("+port 6379", diff["diff"])

                rolled = registry.rollback(
                    "redis", str(path), applied["backup_id"], dry_run=False
                )
                self.assertTrue(rolled["rolled_back"])
                self.assertFalse(rolled["deleted"])
                self.assertTrue(rolled["safety_backup_id"])
                self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_rollback_to_absent_file_deletes_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry, root = make_registry(Path(tmp))
            with adapter_env(root, Path(tmp) / "backups"):
                path = root / "systemd" / "demo.service"
                content = SAMPLES[("systemd", "systemd/demo.service")]
                applied = registry.apply("systemd", str(path), content, dry_run=False)
                self.assertTrue(path.is_file())
                preview = registry.rollback(
                    "systemd", str(path), applied["backup_id"], dry_run=True
                )
                self.assertTrue(preview["would_delete"])
                self.assertTrue(path.is_file())
                rolled = registry.rollback(
                    "systemd", str(path), applied["backup_id"], dry_run=False
                )
                self.assertTrue(rolled["deleted"])
                self.assertFalse(path.exists())

    def test_rollback_requires_matching_path_and_valid_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry, root = make_registry(Path(tmp))
            with adapter_env(root, Path(tmp) / "backups"):
                path = root / "compose" / "compose.yaml"
                content = SAMPLES[("compose", "compose/compose.yaml")]
                applied = registry.apply("compose", str(path), content, dry_run=False)
                other = root / "compose" / "docker-compose.yml"
                with self.assertRaises(ValidationError):
                    registry.rollback("compose", str(other), applied["backup_id"], dry_run=False)
                with self.assertRaises(ValidationError):
                    registry.rollback("compose", str(path), "../../etc", dry_run=False)

    def test_failed_post_write_test_restores_previous_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry, root = make_registry(Path(tmp))
            with adapter_env(root, Path(tmp) / "backups"):
                path = root / "systemd" / "demo.service"
                original = SAMPLES[("systemd", "systemd/demo.service")]
                path.write_text(original, encoding="utf-8")
                adapter = registry.adapters["systemd"]
                original_test = adapter.external_test
                calls = {"count": 0}

                def flaky(candidate: Path) -> tuple[bool, str]:
                    calls["count"] += 1
                    if calls["count"] == 2:
                        return False, "simulated post-write failure"
                    return original_test(candidate)

                adapter.external_test = flaky  # type: ignore[method-assign]
                try:
                    updated = original.replace("Description=Demo", "Description=Changed")
                    with self.assertRaises(ToolExecutionError) as ctx:
                        registry.apply("systemd", str(path), updated, dry_run=False)
                    self.assertIn("restored backup", str(ctx.exception))
                    self.assertEqual(path.read_text(encoding="utf-8"), original)
                finally:
                    adapter.external_test = original_test  # type: ignore[method-assign]

    def test_validation_failure_prevents_apply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry, root = make_registry(Path(tmp))
            with adapter_env(root, Path(tmp) / "backups"):
                path = root / "ssh" / "sshd_config"
                path.write_text("Port 22\n", encoding="utf-8")
                with self.assertRaises(ValidationError):
                    registry.apply("ssh", str(path), "Port 99999\n", dry_run=False)
                self.assertEqual(path.read_text(encoding="utf-8"), "Port 22\n")


class AdapterMCPTests(unittest.TestCase):
    def test_config_tools_through_stdio_server(self) -> None:
        async def scenario() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                root = tmp_path / "etc"
                for name in ("postgresql", "redis", "ssh", "cron.d", "compose", "systemd"):
                    (root / name).mkdir(parents=True, exist_ok=True)
                backup = tmp_path / "backups"
                path = root / "postgresql" / "postgresql.conf"
                content = SAMPLES[("postgresql", "postgresql/postgresql.conf")]
                env = dict(os.environ)
                env.update(
                    {
                        "LINUX_AGENT_AUDIT_LOG": str(tmp_path / "audit.jsonl"),
                        "LINUX_AGENT_CONFIG_ROOTS": str(root),
                        "LINUX_AGENT_CONFIG_BACKUP_DIR": str(backup),
                        "LINUX_AGENT_ALLOW_WRITE": "1",
                        "LINUX_AGENT_POLICY": str(ROOT / "config" / "policy.toml"),
                        "LINUX_AGENT_MIN_WRITE_INTERVAL": "0",
                    }
                )
                stack, session = await open_stdio_session(
                    sys.executable,
                    [str(ROOT / "server.py")],
                    cwd=str(ROOT),
                    env=env,
                )
                try:
                    tools = await session.list_tools()
                    names = {tool.name for tool in tools.tools}
                    self.assertTrue(
                        {
                            "config_adapters",
                            "config_file_read",
                            "config_file_validate",
                            "config_file_test",
                            "config_file_apply",
                            "config_file_rollback",
                            "config_file_list_backups",
                            "config_file_diff_backup",
                        }.issubset(names)
                    )
                    resources = await session.list_resources()
                    uris = {str(item.uri) for item in resources.resources}
                    self.assertIn("linux://config/adapters", uris)

                    async def call(name: str, arguments: dict) -> str:
                        result = await session.call_tool(name, arguments)
                        text = "\n".join(
                            getattr(item, "text", "") for item in result.content
                        )
                        if result.isError:
                            raise AssertionError(f"{name} failed: {text}")
                        return text

                    adapters = json.loads(await call("config_adapters", {}))
                    self.assertEqual(len(adapters), 6)
                    self.assertEqual(
                        sorted(item["name"] for item in adapters),
                        ["compose", "cron", "postgresql", "redis", "ssh", "systemd"],
                    )

                    validated = await call(
                        "config_file_validate",
                        {"adapter": "postgresql", "path": str(path), "content": content},
                    )
                    self.assertIn("OK: postgresql", validated)
                    tested = await call(
                        "config_file_test",
                        {"adapter": "postgresql", "path": str(path), "content": content},
                    )
                    self.assertIn("Test:", tested)

                    dry = await call(
                        "config_file_apply",
                        {
                            "adapter": "postgresql",
                            "path": str(path),
                            "content": content,
                            "dry_run": True,
                        },
                    )
                    self.assertIn("DRY RUN", dry)
                    self.assertIn("File does not exist yet", dry)
                    self.assertFalse(path.exists())

                    applied = await call(
                        "config_file_apply",
                        {
                            "adapter": "postgresql",
                            "path": str(path),
                            "content": content,
                            "dry_run": False,
                        },
                    )
                    self.assertIn("APPLIED", applied)
                    self.assertTrue(path.is_file())
                    backup_id = applied.split("Backup id: ", 1)[1].splitlines()[0].strip()

                    read = await call(
                        "config_file_read", {"adapter": "postgresql", "path": str(path)}
                    )
                    self.assertIn("listen_addresses = 'localhost'", read)

                    listed = json.loads(
                        await call(
                            "config_file_list_backups",
                            {"adapter": "postgresql", "path": str(path)},
                        )
                    )
                    self.assertEqual(listed[0]["id"], backup_id)
                    diff = await call(
                        "config_file_diff_backup",
                        {
                            "adapter": "postgresql",
                            "path": str(path),
                            "backup_id": backup_id,
                        },
                    )
                    self.assertIn("Current file exists: True", diff)

                    rolled = await call(
                        "config_file_rollback",
                        {
                            "adapter": "postgresql",
                            "path": str(path),
                            "backup_id": backup_id,
                            "dry_run": False,
                        },
                    )
                    self.assertIn("ROLLED BACK", rolled)
                    self.assertFalse(path.exists())
                finally:
                    await stack.aclose()

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
