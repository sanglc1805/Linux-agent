# Linux Agent — Demonstration Script

This document is the run sheet for the final presentation. It has three paths:

- **A. Read-only real-host demo** — always safe, no root.
- **B. Real configuration change** — requires the one-time privileged install.
- **C. Isolated lab apply/rollback** — no root, reproducible, the recommended fallback.

The native desktop UI (Tauri + React) can be shown at the end of Path A; the same tools,
policy, approval gate and audit log are visible there, together with SQLite-persisted
sessions, runtime settings, OS-keyring API keys, turn controls and config-file adapters.

Total time: 10–12 minutes. Keep a terminal at 120+ columns and a second terminal for
`journalctl`/backups if possible.

---

## 0. Pre-flight (2 minutes before the presentation)

```bash
cd /home/lcsang/linux-agent

# Python environment and key
.venv/bin/python --version
test -f .env && echo ".env present"
.venv/bin/python agent.py --list-tools | tail -5

# Desktop UI build (if you changed frontend code)
ls -l ui/src-tauri/target/release/linux-agent || make ui-tauri
(cd ui && npm run build)

# Read-only checks
systemctl is-active nginx
.venv/bin/python - <<'PY'
import asyncio, os, sys
from linux_agent.agent.client import open_stdio_session
async def main():
    env = dict(os.environ)
    stack, s = await open_stdio_session(sys.executable, ["server.py"], cwd=".", env=env)
    async with stack:
        r = await s.call_tool("system_overview", {})
        print("\n".join(getattr(c, "text", "") for c in r.content))
asyncio.run(main())
PY
```

If `GROQ_API_KEY` is missing, set it in `.env` before the demo. If the network is down,
use the lab path with `--list-tools` plus the direct MCP calls; the tools still run.

Optional: start a second terminal that follows the audit log:

```bash
tail -f logs/audit.jsonl
```

---

## A. Read-only real-host demo (3 minutes)

### A1. Health summary

Prompt:

```text
Give me a short health summary of this machine: host, uptime, disk usage and whether
nginx is running. Use the tools.
```

What the audience should see:

1. The tool list is printed at startup.
2. The agent calls `system_overview`, `disk_usage` and `service_status`.
3. The final answer is a table with real values (hostname, uptime, `/` usage, nginx
   active).

Talking points:

- The model did not guess; it called typed tools.
- The tools are read-only and annotated with `readOnlyHint=true`.
- Every call is in `logs/audit.jsonl`.

### A2. Service triage

```text
Is nginx healthy? Show the last 10 journal lines and tell me if any systemd units failed.
```

Expected tool path: `service_status`, `service_logs`, `failed_units`.

### A3. Dry-run change

```text
Plan a safe change of nginx client_max_body_size to 20m. Inspect the current values,
then show the dry-run diff. Do not apply it.
```

Expected output includes a unified diff to
`/etc/nginx/conf.d/99-linux-agent.conf` and the line `DRY RUN`. Confirm:

```bash
ls -l /etc/nginx/conf.d/99-linux-agent.conf 2>&1 || echo "dry run: file absent, as expected"
```

Talking point: a dry run does not need approval because it cannot change the host.

### A4. Desktop UI walkthrough (3 minutes)

Launch the native window:

```bash
./ui/src-tauri/target/release/linux-agent
```

What happens: the Tauri shell picks a free loopback port, generates a random token,
starts the Python backend, waits for `/api/health`, navigates to `/#token=…` and shows the
window. The token is never persisted; only the theme preference (`linux-agent-theme`) and
language (`linux-agent-language`) are stored in `localStorage`. The default is dark English.

1. **Chat / health.** Ask a short health question (or click a starter prompt):

   ```text
   Give me a concise health check of this host: overview, load, memory, disk usage
   and nginx service status.
   ```

   Point out the tool cards (`system_overview`, `disk_usage`, `service_status`) with
   arguments, output and duration, and the host panel on the right with live memory,
   disk, load, nginx state and the managed parameter list.

2. **Approval modal.** Trigger a non-dry-run write so the modal opens:

   ```text
   Proceed to call nginx_set_parameter(parameter='keepalive_timeout', value='65',
   dry_run=false). Do not call dry_run=true and do not ask for confirmation in text:
   the desktop app will block on an approval dialog and let me approve or deny the diff.
   ```

   The backend generates the preview with `dry_run=true` first. Show the arguments, the
   unified diff (`keepalive_timeout 65;`), and the countdown (120 s → auto-deny). Click
   **Deny**. The timeline then shows the denied tool card and the assistant's follow-up.
   If the model refuses to call the tool, ask it again in clearer terms; the approval is
   enforced by the backend, not by the prompt.

   Talking points:

   - The modal cannot bypass the write gate: `config/policy.toml` currently has
     `allow_write = false`, so an approved apply is still rejected by the MCP server.
   - **Approve once** resolves one call; **Approve for session** maps to the existing
     per-tool, per-session `always` behaviour; IDs are one-time and session-bound.

3. **Audit log.** Open **Audit log** and show the `approval_decision` entry (`denied`),
   the tool call entries and the arguments/results expansion. Filters/search are live.

4. **System.** Open **System** to show host metrics, the eight managed nginx parameters,
   runtime policy, the security model and the searchable 31-tool catalogue (including the
   eight config-adapter tools).

5. **Sessions and turn controls.** Send one or two more prompts or click **Stop
   generating** during a turn to show the `cancelled` status in the tool card/timeline.
   Use the sidebar search, rename and pin controls, then soft-delete a session and restore
   it from the Trash view. Use Export to download the conversation as Markdown or JSON.
   For a long session, click the older-history button at the top of the timeline to page
   older events from SQLite.

6. **Settings, keyring and write gate.** Open **Settings**:
   - Show provider/model selection (`groq`/`openai`) and the editable approval timeout
     (5–900 s); save a temporary value (for example 90 s), then restore 120 s.
   - Show the API-key panel. On a host with an OS keyring, save/remove a key there; if the
     host has no keyring service, point out the clear 503 message and that environment
     variables still work read-only. Never paste a real key on a shared projector.
   - Show the effective policy viewer and the write-gate control. Explain that enabling
     writes requires typing the exact phrase `ENABLE WRITE ACCESS`, is refused while a turn
     is running or when `LINUX_AGENT_ALLOW_WRITE` conflicts, and rewrites only
     `[security] allow_write` in `config/policy.toml`.
   - Switch the theme and language (English ↔ Tiếng Việt) and refresh the window to show
     that only these preferences persist while the token stays in memory.

7. **Config adapters.** In the System tool catalogue, point out `config_adapters` and
   `config_file_read`/`validate`/`test`/`list_backups`/`diff_backup` plus the write tools
   `config_file_apply`/`config_file_rollback`. Explain that each adapter has its own
   validator, timestamped backup, optional external test and automatic rollback for
   PostgreSQL, Redis, SSH, cron, Docker Compose and systemd unit files; both write tools
   default to `dry_run=true` and still pass through server-side approval and the write gate.

If the Tauri window cannot be shown (no desktop session, missing webkit2gtk), use the
browser-only fallback:

```bash
make ui
```

It builds `ui/dist`, starts the same token-gated backend on loopback and opens the browser
with the token in the URL fragment. The same screens are available at
`http://127.0.0.1:8765/#token=…` while the process runs.

---

## B. Real configuration change (3 minutes)

**Prerequisite:** the privileged helpers have been installed once:

```bash
sudo scripts/install_privileged.sh --user "$USER" --units "nginx"
sudo -n /usr/local/libexec/linux-agent/nginx_param.sh list
```

If the install was already done, skip the commands and just show the rule:

```bash
sudo -n /usr/local/libexec/linux-agent/nginx_param.sh list
```

Start writes for this session:

```bash
LINUX_AGENT_ALLOW_WRITE=1 .venv/bin/python agent.py
```

Prompt:

```text
Inspect nginx, then change client_max_body_size to 20m. Show the diff first, ask me
before applying, then apply and reload. Verify the value afterwards.
```

Expected flow:

1. `nginx_list_parameters` / `nginx_get_parameter` — inspect.
2. `nginx_set_parameter(dry_run=true)` — diff.
3. Agent prints an approval prompt with the tool name and arguments.
4. Type `y`.
5. The helper runs through sudo, backs up, writes, runs `nginx -t`, reloads.
6. Agent verifies with `nginx_get_parameter`.
7. Show the backup:

```bash
sudo -n /usr/local/libexec/linux-agent/nginx_param.sh list-backups
```

8. Roll back:

```text
List the nginx backups and roll back the most recent one. Ask me before applying.
```

Type `y`. The helper creates a safety backup, restores, tests and reloads.

Talking points:

- The approval prompt is generated by the agent, not by the model.
- The helper validates again; the model cannot bypass it.
- The backup is timestamped and contains an `absent.map` if the file did not exist.
- The audit log records both the dry run and the apply.

**If something goes wrong:** do not improvise on `/etc/nginx`. Run:

```bash
sudo -n /usr/local/libexec/linux-agent/nginx_param.sh list-backups
sudo -n /usr/local/libexec/linux-agent/nginx_param.sh status
```

The helper refuses to apply a value that fails `nginx -t`; a failed test restores the
backup automatically.

---

## C. Isolated lab demo — fallback (2 minutes)

Use this if sudo is unavailable, the network is unreliable, or the host is shared.

```bash
bash scripts/lab_demo.sh
```

The script prints:

1. Initial lab `nginx.conf`.
2. `nginx_list_parameters`.
3. Dry-run diff, no write.
4. Apply `20m`, `nginx -t` passed, backup id.
5. Verify `20m`.
6. List backups.
7. Rollback with a safety backup.
8. Verify `unset`.
9. Server audit tail.

It uses the **real** `server.py` and the **real** `scripts/nginx_param.sh`, but a temporary
config tree and fake `nginx`/`systemctl`. No root and no `/etc/nginx` changes.

Optional natural-language turn:

```bash
LAB_AGENT=1 bash scripts/lab_demo.sh
```

---

## D. What to say when asked "is this just a wrapper around ChatGPT?"

- The model is one component. The project is the **server, tools, policy, helpers, tests
  and audit**.
- The model cannot run a command. It can only call 31 typed tools (26 read-only + 5 write),
  including six validated config-file adapters.
- Every state-changing tool is dry-run by default, allow-listed, validated twice and
  approved by a human; the UI write gate needs an exact confirmation phrase and env
  overrides always win.
- The helper is the only privileged code, and it is root-owned with a two-command sudoers
  rule.
- The lab demonstrates the full apply/rollback path without the model.

---

## E. Likely questions and short answers

| Question | Answer |
|---|---|
| Why MCP instead of a REST API? | MCP standardises discovery, schemas, resources, prompts and transports; any MCP host can use the server. |
| Why not let the model write shell? | An unrestricted shell makes prompt injection equivalent to account compromise. Fixed argv + allow-lists is the control. |
| What if the model hallucinates a unit? | The server regex + policy rejects it, and the helper checks the allow-list again. |
| What if `nginx -t` passes but the value is wrong? | Syntax is not intent. The human approves the diff; future work adds policy tests and health checks. |
| Why Tauri instead of Electron or a web server? | Small native shell using the system webview; the Python backend stays loopback-only with a per-launch token; no `.deb` packaging is needed for the demo. |
| How is the desktop UI secured? | Token on every `/api/*` route except `/api/health`, Origin allow-list, CSP/security headers, server-side approval futures with default-deny timeout, and no token storage in localStorage (only theme/language preferences). |
| Does the UI bypass the write gate? | No. Approval authorises one MCP call; the MCP server still enforces `allow_write`, validation and audit. Enabling the UI gate requires the exact phrase `ENABLE WRITE ACCESS` and cannot override `LINUX_AGENT_ALLOW_WRITE`. |
| Where are sessions and API keys stored? | Conversations/events/settings are in local SQLite `data/ui.sqlite3`; provider API keys are stored only in the OS keyring (`keyring` or `secret-tool`) with no plaintext fallback. If no keyring is available, save returns 503 and env vars remain a read-only fallback. |
| Can the model approve itself? | No. Approval is in the CLI/UI backend; the server has a separate write gate. `--auto-approve` is an explicit demo flag. |
| Is the audit tamper-proof? | No, it is local JSONL. Future work: remote syslog and hash chaining. |
| Which model providers are supported? | Groq and OpenAI-compatible endpoints; the Settings view lets you pick provider and an allow-listed model, while the agent core remains provider-replaceable. Groq is the default for its fast free tier on the test host. |
| Does it work offline? | The tools do; the agent needs a model. A local model is future work. |
| What about Windows/macOS? | The server targets Linux systemd/nginx; the protocol and agent are portable, the tools are not. |
| What was the hardest part? | Making the change safe and reversible, not calling the LLM. |

---

## F. Recovery commands

```bash
# Service state
sudo systemctl status nginx
sudo systemctl reload nginx

# Helper state
sudo -n /usr/local/libexec/linux-agent/nginx_param.sh status
sudo -n /usr/local/libexec/linux-agent/nginx_param.sh list-backups
sudo -n /usr/local/libexec/linux-agent/nginx_param.sh rollback <id> --reload

# Remove the sudoers rule and helpers
sudo scripts/uninstall_privileged.sh

# Tests
make check
make test

# Desktop UI cleanup / rebuild
pkill -f 'ui/src-tauri/target/release/linux-agent' || true
pkill -f 'linux_agent.ui.app' || true
make ui-build
# backend log contains the one-time launch URL/token; do not paste it in chat
tail -n 20 /tmp/linux-agent-ui-backend.log 2>/dev/null
```

Do not run `rm -rf` on `/etc/nginx` or `/var/backups/linux-agent`. The helper is designed to
restore, not to start over.
