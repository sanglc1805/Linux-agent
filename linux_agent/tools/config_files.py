"""MCP tools for adapter-based configuration file management."""

from __future__ import annotations

import json

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from ..adapters import AdapterRegistry, format_result, format_validation
from ..errors import ToolExecutionError
from ..runtime import Runtime
from ..security import redact_secrets, truncate_bytes

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
WRITE = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=True,
    idempotentHint=False,
    openWorldHint=False,
)


def register(mcp: FastMCP, rt: Runtime) -> None:
    cfg = rt.config
    registry = AdapterRegistry(cfg, rt)

    @mcp.tool(annotations=READ_ONLY)
    @rt.audited
    def config_adapters() -> str:
        """List supported configuration adapters, allowed roots and backup locations."""
        return json.dumps(registry.describe(), indent=2, ensure_ascii=False)

    @mcp.tool(annotations=READ_ONLY)
    @rt.audited
    def config_file_read(adapter: str, path: str, max_lines: int = 200) -> str:
        """Read a managed configuration file (secrets redacted).

        Adapters: postgresql, redis, ssh, cron, compose, systemd.
        """
        resolved_adapter, resolved, text = registry.read(adapter, path)
        limit = max(1, min(int(max_lines), 1000))
        lines = text.splitlines()
        shown = "\n".join(f"{index:4d}: {line}" for index, line in enumerate(lines[:limit], 1))
        suffix = f"\n... ({len(lines) - limit} more lines)" if len(lines) > limit else ""
        output = redact_secrets(
            f"Adapter: {resolved_adapter.name} ({resolved_adapter.kind(resolved)})\n"
            f"Path: {resolved}\n\n{shown}{suffix}"
        )
        return truncate_bytes(output, cfg.max_output_bytes)

    @mcp.tool(annotations=READ_ONLY)
    @rt.audited
    def config_file_validate(adapter: str, path: str, content: str | None = None) -> str:
        """Run an adapter's validator on the current file or proposed content."""
        result = registry.validate(adapter, path, content)
        return format_validation(result)

    @mcp.tool(annotations=READ_ONLY)
    @rt.audited
    def config_file_test(adapter: str, path: str, content: str | None = None) -> str:
        """Run the adapter validator plus its external test (when available)."""
        result = registry.test(adapter, path, content)
        lines = [f"Adapter: {result['adapter']}", f"Path: {result['path']}"]
        for warning in result.get("warnings") or []:
            lines.append(f"Warning: {warning}")
        lines.append(f"Test: {result.get('detail', '')}")
        output = redact_secrets("\n".join(lines))
        if not result.get("ok"):
            raise ToolExecutionError(output)
        return output

    @mcp.tool(annotations=WRITE)
    @rt.audited
    def config_file_apply(
        adapter: str,
        path: str,
        content: str,
        dry_run: bool = True,
        run_test: bool = True,
    ) -> str:
        """Validate, test, back up and atomically write a managed config file.

        dry_run defaults to true and returns the validator result, test result
        and unified diff without changing anything. With dry_run=false the
        adapter first validates and tests the candidate, stores a timestamped
        backup under logs/config-backups/<adapter>/, writes atomically and runs
        the external test again. A failed post-write test restores the backup
        automatically. Use config_file_rollback with the returned backup id to
        undo a successful change.
        """
        result = registry.apply(
            adapter,
            path,
            content,
            dry_run=bool(dry_run),
            run_test=bool(run_test),
        )
        return format_result(result)

    @mcp.tool(annotations=WRITE)
    @rt.audited
    def config_file_rollback(
        adapter: str,
        path: str,
        backup_id: str,
        dry_run: bool = True,
        run_test: bool = True,
    ) -> str:
        """Roll back a managed config file to a timestamped adapter backup.

        dry_run defaults to true and shows the diff by default. A rollback
        validates and tests the backup content, stores a safety backup of the
        current file, restores the backup atomically and re-runs the test. If
        the backup recorded that the file did not exist, rollback deletes it.
        """
        result = registry.rollback(
            adapter,
            path,
            backup_id,
            dry_run=bool(dry_run),
            run_test=bool(run_test),
        )
        return format_result(result)

    @mcp.tool(annotations=READ_ONLY)
    @rt.audited
    def config_file_list_backups(adapter: str, path: str | None = None) -> str:
        """List timestamped backups for one adapter, optionally filtered by path."""
        items = registry.list_backups(adapter, path)
        if not items:
            return f"No backups found for adapter {adapter}."
        return json.dumps(items, indent=2, ensure_ascii=False)

    @mcp.tool(annotations=READ_ONLY)
    @rt.audited
    def config_file_diff_backup(adapter: str, path: str, backup_id: str) -> str:
        """Show the diff between a backup and the current managed config file."""
        result = registry.backup_diff(adapter, path, backup_id)
        output = redact_secrets(
            f"Backup: {result['backup_id']}\nPath: {result['path']}\n"
            f"Created: {result['meta'].get('created_at', '')}\n"
            f"Current file exists: {result['current_exists']}\n\n{result['diff']}"
        )
        return truncate_bytes(output, cfg.max_output_bytes)

    @mcp.resource("linux://config/adapters", mime_type="application/json")
    def config_adapters_resource() -> str:
        """Machine-readable list of configuration adapters and allowed roots."""
        return json.dumps(registry.describe(), indent=2, ensure_ascii=False)
