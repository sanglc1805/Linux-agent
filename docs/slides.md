---
marp: true
theme: default
paginate: true
size: 16:9
title: "Linux Agent — Agentic AI with MCP-Based Tool Use"
author: "LINUX OSS 2026 — Group [X]"
description: "Final project presentation"
style: |
  :root {
    --ink: #0f172a;
    --muted: #475569;
    --accent: #0369a1;
    --accent2: #b45309;
    --good: #15803d;
    --bad: #b91c1c;
  }
  section {
    font-family: "DejaVu Sans", "Noto Sans", sans-serif;
    color: var(--ink);
    background: #ffffff;
    padding: 44px 56px;
  }
  section.lead {
    background: linear-gradient(135deg, #0f172a 0%, #0c4a6e 100%);
    color: #f8fafc;
  }
  section.lead h1 { color: #ffffff; font-size: 46px; line-height: 1.12; }
  section.lead h2 { color: #bae6fd; font-weight: 500; }
  section.lead p, section.lead a { color: #e2e8f0; }
  h1 { font-size: 36px; margin: 0 0 14px 0; }
  h2 { font-size: 28px; margin: 0 0 18px 0; color: var(--accent); }
  h3 { font-size: 21px; margin: 0 0 8px 0; }
  p, li { font-size: 18px; line-height: 1.42; }
  li { margin: 4px 0; }
  code { font-size: 15px; }
  table { font-size: 14px; border-collapse: collapse; }
  th { background: #e0f2fe; text-align: left; }
  th, td { padding: 5px 8px; border-bottom: 1px solid #cbd5e1; }
  blockquote { border-left: 5px solid var(--accent); color: var(--muted); padding-left: 14px; }
  .small { font-size: 14px; color: var(--muted); }
  .two { display: grid; grid-template-columns: 1fr 1fr; gap: 24px; }
  .three { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 18px; }
  .card { border: 1px solid #cbd5e1; border-radius: 10px; padding: 14px 16px; background: #f8fafc; }
  .card.good { border-color: #86efac; background: #f0fdf4; }
  .card.warn { border-color: #fcd34d; background: #fffbeb; }
  .card.bad { border-color: #fca5a5; background: #fef2f2; }
  .pill { display: inline-block; border-radius: 999px; padding: 2px 10px; font-size: 13px; background: #e0f2fe; color: #075985; }
  .pill.write { background: #fef3c7; color: #92400e; }
  footer { color: #64748b; font-size: 12px; }
---

<!-- _class: lead -->
<!-- _paginate: false -->

# Linux Agent

## Agentic AI with MCP-Based Tool Use in Linux

**LINUX OSS 2026 — Final Project**

Group [X] · [Member 1] · [Member 2] · [Member 3]

Lecturer: [Lecturer name] · November 2026

---

## Agenda

1. Problem and objectives
2. Background: agents and MCP
3. Architecture and trust boundaries
4. Tools and the nginx helper
5. Agent, approval, audit
6. Desktop UI, sessions, settings, adapters
7. Demonstration
8. Testing, performance and security
9. Limitations and future work

> The claim: an LLM can perform useful Linux work **without a shell**, with a small,
> auditable blast radius.

---

## The problem

<div class="two">
<div>

### A chat model cannot operate a machine

- It can explain `systemctl` but cannot read the real state.
- It can hallucinate a unit, path, parameter or value.
- It cannot back up, validate or roll back.
- It leaves no evidence of what it did.

</div>
<div class="card bad">

### A shell tool is too much

- One injection = full user access.
- The model can chain arbitrary commands.
- Auditing free-form shell is hard.
- "Just be careful" is not a control.

</div>
</div>

**Goal:** a typed, allow-listed, dry-run-first tool boundary between the model and Linux.

---

## Objectives

<div class="three">
<div class="card">

### Research
Agentic AI architecture, function calling, MCP tools/resources/prompts.

</div>
<div class="card">

### Build
An MCP server, 31 tools, a Groq/OpenAI-compatible agent, safe service/nginx automation, six config-file adapters, plus a Tauri + React desktop UI.

</div>
<div class="card">

### Prove
80 tests, a real-host demo, an isolated apply/rollback lab, UI screenshots and audit evidence.

</div>
</div>

**Course requirement:** an extra shell script that changes service configuration
parameters — implemented as `scripts/nginx_param.sh`.

---

## Background: the agent loop

<div class="two">
<div>

### Plan → Act → Observe

1. The LLM chooses a tool and JSON arguments.
2. The client executes the tool.
3. The result is appended to the conversation.
4. The model continues or answers.

The model **never executes anything**. The boundary is the client/server.

</div>
<div>

![w:520](diagrams/agent-loop.svg)

</div>
</div>

<span class="small">Bounded to 8 steps. A denied approval becomes a tool error, not a retry.</span>

---

## Background: MCP

<div class="two">
<div>

### Model Context Protocol

- Open JSON-RPC 2.0 protocol.
- **Tools:** callable, typed, may have side effects.
- **Resources:** readable data by URI.
- **Prompts:** reusable task templates.
- Transports: **stdio** and **Streamable HTTP**.
- Annotations: `readOnlyHint`, `destructiveHint`.

</div>
<div class="card">

### Why it fits

| Ad-hoc shell | MCP |
|---|---|
| Not discoverable | `tools/list` |
| Unvalidated text | JSON Schema |
| One-off script | Reusable server |
| Hard to audit | Discrete calls |

</div>
</div>

---

## Architecture

![w:900](diagrams/architecture.svg)

<span class="small">Agent (Groq + MCP client) → MCP server (FastMCP) → read-only commands or
root-owned helpers → systemd/nginx. Policy, audit and backups sit beside the server.</span>

---

## Trust boundaries

![w:900](diagrams/trust-boundaries.svg)

<span class="small">The model is untrusted. The server validates; the helper validates again;
sudo and the kernel enforce the final boundary.</span>

---

## 31 tools, three risk classes

<div class="three">
<div class="card good">

### Read-only (26)

Host/systemd/network/package/file reads, Docker, `nginx_*` reads, plus `config_adapters`, `config_file_read`, `config_file_validate/test`, `config_file_list_backups`, `config_file_diff_backup`.

</div>
<div class="card warn">

### Controlled writes (5)

`service_action` <span class="pill write">dry-run</span>

`nginx_set_parameter` <span class="pill write">dry-run</span>

`nginx_rollback` <span class="pill write">dry-run</span>

`config_file_apply` <span class="pill write">dry-run</span>

`config_file_rollback` <span class="pill write">dry-run</span>

</div>
<div class="card">

### MCP extras

**5 resources/templates:** host summary, policy, nginx values, config adapters, `logs/{unit}`.

**3 prompts:** triage, safe nginx change, health report.

</div>
</div>

<span class="small">Adapters: PostgreSQL (`postgresql.conf`, `pg_hba.conf`), Redis (`redis.conf`), SSH (`sshd_config`), cron (`/etc/cron.d`), Docker Compose, systemd units.</span>

---

## Policy is data, not code

```toml
[security]
allow_write = false
audit_log = "logs/audit.jsonl"
min_write_interval_seconds = 1.0

[units]
allowed = ["nginx"]
actions = ["start", "stop", "restart", "reload"]

[nginx.parameters.client_max_body_size]
context = "http"
pattern = "^(0|[1-9][0-9]{0,4}[kKmMgG]?)$"

[config_adapters]
roots = []
backup_dir = "logs/config-backups"
```

<div class="two">
<div class="card">

**Two layers must agree**

- `policy.toml` for the server.
- `/etc/linux-agent/allowed-units` for the root helper.

</div>
<div class="card">

**Environment overrides**

`LINUX_AGENT_ALLOW_WRITE=1`, `LINUX_AGENT_HELPER_DIR`, `GROQ_MODEL`,
`LINUX_AGENT_CONFIG_ROOTS`, `LINUX_AGENT_APPROVAL_TIMEOUT`, …

</div>
</div>

---

## The required shell script: `nginx_param.sh`

<div class="two">
<div>

### What it changes

- `worker_processes` (main)
- `worker_connections` (events)
- `client_max_body_size` (http)
- `keepalive_timeout`, `client_body_timeout`, `send_timeout`
- `gzip`, `server_tokens`

**8 parameters**, one allow-list.

</div>
<div>

### How it changes it

```text
list | get | set | test | status
list-backups | diff-backup | rollback
```

- HTTP parameters → managed drop-in.
- main/events → edit `nginx.conf`.
- value validated twice.
- atomic write, `flock`.
- `nginx -t`, optional reload.

</div>
</div>

---

## Change safety: backup, test, rollback

```text
set(param, value) →
  validate param + value
  render candidate (drop-in or nginx.conf)
  if dry-run: show diff, stop
  lock → timestamped backup → atomic write
  nginx -t
     fail → restore backup, remove new file, error
  reload (optional)
     fail → restore backup, restore old config, error
  success + backup id + diff
```

<div class="card warn">

**The absent-file marker** makes a failed first change correct: rollback removes the
new drop-in instead of leaving a half-applied config.

</div>

---

## Agent implementation

<div class="two">
<div>

### Groq + function calling

- MCP tools → OpenAI schemas.
- `tool_choice="auto"`.
- Retries for rate limit, connection, timeout.
- Blocking SDK call runs in a worker thread.
- Tool results truncated for the model; full result in the audit.

</div>
<div>

### CLI

```bash
.venv/bin/python agent.py
.venv/bin/python agent.py --list-tools
.venv/bin/python agent.py --prompt "..."
.venv/bin/python agent.py --transport streamable-http \
  --url http://127.0.0.1:8000/mcp
```

Interactive: `/tools`, `/reset`, `/audit`, `/policy`, `/quit`.

</div>
</div>

---

## Human approval

<div class="two">
<div>

### When it asks

- Read-only tool → **never**.
- Write tool + `dry_run=true` → **never**.
- Write tool + `dry_run=false` → **y / N / always**.
- Unknown mutating tool → **always ask**.

</div>
<div class="card">

```text
[!] Approval required
    tool: nginx_set_parameter
    args: {"parameter": "client_max_body_size",
           "value": "20m", "dry_run": false}
    Approve? [y]es / [N]o / [a]lways
```

<span class="small">`always` is per tool, per session. It is not persisted.</span>

</div>
</div>

---

## Audit and observability

<div class="two">
<div>

### Server audit

`logs/audit.jsonl`

- timestamp, tool, args, status, duration
- redacted secrets
- result preview
- one JSON object per line

</div>
<div>

### Session transcript

`logs/sessions/agent-*.jsonl`

- user message
- assistant message
- tool call
- approval decision
- tool result
- error

</div>
</div>

**Why two logs?** The server audit is the authoritative execution record; the session log
is the conversation context.

---

## Desktop UI — Tauri + React over the same boundary

<div class="two">
<div>

![w:470](screenshots/chat-dark.png)

<span class="small">Chat timeline with live MCP tool cards (dark theme).</span>

</div>
<div>

### Native Linux desktop client

- **Tauri 2 shell:** picks a free loopback port, random per-launch token, spawns the backend, navigates and shows the window.
- **Python backend:** Starlette + Uvicorn on `127.0.0.1`, `X-UI-Token`, Origin allow-list, CSP; SQLite store + OS keyring.
- **React + TypeScript + Tailwind:** chat timeline, audit, host dashboard, settings, dark/light theme, English/Vietnamese.
- **SSE** with sequence replay and reconnect resync; history paged from SQLite instead of trimming.
- Same `MCPAgent`, MCP stdio server, policy, approval gate and audit log as the CLI.

</div>
</div>

---

## Approval in the desktop UI

![w:780](screenshots/approval.png)

- Backend runs `dry_run=true` first to build the preview; the modal shows arguments, unified diff and a countdown.
- Decisions: **Deny**, **Approve once**, **Approve for session**; IDs are one-time and session-bound.
- Timeout **120 s → deny** (editable 5–900 s in Settings). Approval authorises one call; the server policy still applies.

---

## Persistent sessions and turn controls

<div class="two">
<div class="card">

**SQLite (`data/ui.sqlite3`)**
- sessions, events, settings; reopen restores list and history
- search, rename, pin, soft delete → Trash/restore, permanent delete
- export Markdown / JSON

</div>
<div class="card">

**Turn controls**
- Stop generating → `cancelled` status in timeline
- Retry last user message; Regenerate answer resyncs history/SSE
- older events paged 150 at a time (no history trimming)

</div>
</div>

<span class="small">MCP runtimes start on demand; restored sessions load recent events lazily. Token remains memory-only; only theme/language use localStorage.</span>

---

## Settings, keyring and guarded write gate

<div class="two">
<div>

![w:470](screenshots/settings-slide.png)

<span class="small">Provider/model, approval timeout, keyring status, effective policy, write gate, theme and language.</span>

</div>
<div class="card">

- Provider/model selection (`groq`/`openai`), editable timeout, persisted in SQLite.
- API keys stored in OS keyring (`keyring`/`secret-tool`); no plaintext fallback; environment is a read-only fallback.
- Enable writes only with the exact phrase `ENABLE WRITE ACCESS`; refused while a turn runs or an env override conflicts.
- Dark/light + English/Vietnamese; preferences in localStorage, token never persisted.

</div>
</div>

---

## Configuration adapters

<div class="two">
<div class="card">

**Six families**

- PostgreSQL: `postgresql.conf`, `pg_hba.conf`
- Redis: `redis.conf`
- SSH: `sshd_config`
- cron: `/etc/cron.d/*`
- Docker Compose YAML
- systemd unit files

</div>
<div class="card good">

**Shared safety engine**

- per-adapter validator + optional external test (`sshd -t`, `systemd-analyze verify`, `docker compose config`)
- dry-run diff, path confinement, atomic write
- timestamped backups under `logs/config-backups/<adapter>/`
- auto-restore on failed post-write test; rollback includes originally absent files

</div>
</div>

<span class="small">8 MCP tools (6 read + 2 write); `config_file_apply` and `config_file_rollback` default to `dry_run=true` and require approval to apply.</span>

---

## Audit and host dashboard

<div class="two">
<div>

![w:470](screenshots/audit.png)

<span class="small">Audit log: filters, search, expandable raw args/results.</span>

</div>
<div>

![w:470](screenshots/system.png)

<span class="small">System: metrics, managed nginx parameters, policy, 31-tool catalogue.</span>

</div>
</div>

---

## Demo 1 — real host health check

```text
you> Give me a short health summary: host, uptime, disk usage,
     and whether nginx is running. Use the tools.
```

<div class="two">
<div class="card">

**Tool path**

`system_overview` → `disk_usage` → `service_status("nginx.service")`

</div>
<div class="card good">

**Observed**

Host `lcsang-G3-3590` · Ubuntu 26.04 · nginx active since 21:43:45 · `/` 89% used ·
14.9 GiB RAM · systemd running.

</div>
</div>

<span class="small">The answer quoted real tool output; no invented values. The same prompt works in the desktop UI: `./ui/src-tauri/target/release/linux-agent`.</span>

---

## Demo 2 — dry run, no change

```text
you> Plan a safe change of nginx client_max_body_size to 20m.
     Inspect current values, then show the dry-run diff.
```

```diff
--- /etc/nginx/conf.d/99-linux-agent.conf (current: absent)
+++ /etc/nginx/conf.d/99-linux-agent.conf (proposed)
+# Managed by linux-agent - manual edits will be overwritten.
+# Backups are stored in /var/backups/linux-agent/nginx.
+client_max_body_size 20m;
```

**No file created. No reload. Approval not requested for a dry run.**

---

## Demo 3 — lab apply + rollback

```bash
bash scripts/lab_demo.sh          # no root, isolated config
LAB_AGENT=1 bash scripts/lab_demo.sh   # also one Groq turn
```

| Step | Result |
|---|---|
| Dry run | diff, no write |
| Apply | `APPLIED 20m`, `nginx -t` passed, backup id |
| Verify | `Value: 20m` |
| Backups | `id: 2026...`, `old=(unset)`, `new=20m` |
| Rollback | `ROLLED BACK`, safety backup |
| Verify | `Value: unset` |

<span class="small">Full transcript: `docs/evidence/lab-demo.txt`.</span>

---

## Testing

<div class="two">
<div>

### 80 automated tests

| Area | Count |
|---|---:|
| Security, policy, params | 10 |
| Agent approval policy | 4 |
| nginx + service helpers | 13 |
| MCP stdio integration | 2 |
| Config adapters | 10 |
| Desktop UI backend | 18 |
| Desktop UI features | 23 |

`Ran 80 tests in 6.345s — OK`

</div>
<div class="card good">

### What is covered

- injection, traversal and secret redaction
- dry-run isolation, failed `nginx -t` restore, rollback
- adapter validation, apply/backup/rollback, absent-file delete
- UI token gate, Origin rejection, CSP/headers
- approval preview / once / session / deny / expiry / timeout
- SQLite persistence, paging, export, session CRUD/trash
- stop/retry/regenerate, settings, keyring precedence, write gate
- SSE replay and host parsers

</div>
</div>

---

## Performance

| Operation | Median |
|---|---:|
| `system_overview` | 14.8 ms |
| `disk_usage` | 12.8 ms |
| `service_status` | 20.7 ms |
| `nginx_list_parameters` | 62.7 ms |
| `read_config` | 8.7 ms |
| `http_probe` localhost | 18.6 ms |
| Full LLM turn | ~2.6 s |

<div class="card">

**The LLM dominates.** Linux tools are fast; the network/model round-trip and the 1 s
write throttle are the visible costs. NFR target: tool calls under 500 ms.

</div>

---

## Security analysis

<div class="three">
<div class="card good">

### Defended

- injection and path traversal
- secret redaction
- token/Origin/header enforcement
- parameter injection
- unapproved changes
- invalid managed configs (rollback)
- unguarded write-gate changes
- untracked actions

</div>
<div class="card warn">

### Residual risk

- prompt injection in logs/config
- approval fatigue
- HTTP has no built-in auth
- redaction is heuristic
- keyring may be unavailable
- audit is local
- syntax ≠ intent

</div>
<div class="card bad">

### Not claimed

- production multi-tenant safety
- protection from a compromised root
- protection from a malicious LLM provider
- correctness of the chosen value

</div>
</div>

---

## Limitations

<div class="two">
<div>

### Technical

- nginx parameter editing is specialised; six adapters cover other config files.
- External adapter tests depend on installed tools.
- Validation checks syntax, not business intent.
- No built-in HTTP authentication.
- UI token is per-launch, not a multi-user login.
- Audit is local and append-only, not tamper-proof.
- OS keyring may be unavailable on headless hosts.
- One file transaction at a time.

</div>
<div>

### Operational

- Human approval is required for every apply.
- Model behaviour varies between runs.
- No benchmark for task success yet.
- A root helper bug would run as root.
- Localization covers main UI flows, not every panel.
- The project is a teaching platform, not a control plane.

</div>
</div>

---

## Future work

1. **Auth:** OAuth 2.1 / mTLS for HTTP; per-user RBAC.
2. **Policy engine:** OPA/Rego, change windows, one-time approval tokens.
3. **Deeper adapters:** richer semantic checks, cross-service transaction plans.
4. **Sandboxing:** `systemd-run` with `DynamicUser`, `ProtectSystem`, `PrivateTmp`.
5. **Local models:** Ollama/vLLM for data-sensitive hosts.
6. **Benchmark:** 30–50 Linux tasks with safety outcomes.
7. **Packaging & i18n:** signed `.deb`/AppImage, complete EN/VI coverage, accessibility polish.
8. **Remote audit:** hash chaining + remote syslog.

---

## Conclusion

<div class="two">
<div>

### What we built

- A real MCP server with **31 tools**, **5 resources/templates**, **3 prompts**.
- A Groq/OpenAI-compatible agent with a bounded loop and human approval.
- A safe nginx helper: validate, backup, test, rollback.
- Six config-file adapters with validators, backups, tests and rollback.
- A root-owned install path with a validated sudoers rule.
- A Tauri + React desktop UI with SQLite sessions, turn controls, approval diffs, settings/keyring/write gate, audit and host views.
- 80 tests, a lab demo, real-host evidence and UI screenshots.

</div>
<div class="card good">

### The lesson

The hard part of agentic Linux is **not the LLM call**. It is the boundary:

- what may the model ask for?
- who validates it?
- how is it reversed?
- where is it recorded?

MCP gives a clean protocol for that boundary.

</div>
</div>

---

<!-- _class: lead -->

# Thank you

## Questions?

**Repository:** `/home/lcsang/linux-agent`

**Run it:**

```bash
.venv/bin/python agent.py --list-tools
.venv/bin/python agent.py
bash scripts/lab_demo.sh
./ui/src-tauri/target/release/linux-agent
```

---

<!-- _class: lead -->
<!-- _paginate: false -->

# Backup slides

Commands, file map and test output

---

## Backup: commands

```bash
# Read-only
.venv/bin/python agent.py --list-tools
.venv/bin/python agent.py

# One-time privileged install
sudo scripts/install_privileged.sh --user "$USER" --units "nginx"
sudo -n /usr/local/libexec/linux-agent/nginx_param.sh list

# Writes for one session
LINUX_AGENT_ALLOW_WRITE=1 .venv/bin/python agent.py

# HTTP transport
.venv/bin/python server.py --transport streamable-http --host 127.0.0.1 --port 8000
.venv/bin/python agent.py --transport streamable-http --url http://127.0.0.1:8000/mcp

# Desktop UI
make ui-tauri
./ui/src-tauri/target/release/linux-agent
make ui          # browser-only fallback

# Verification
make check
make test
bash scripts/lab_demo.sh
```

---

## Backup: file map

```text
linux_agent/server.py          FastMCP registration, resources, prompts
linux_agent/tools/             diagnostics, services, nginx, config_files
linux_agent/adapters.py        PostgreSQL/Redis/SSH/cron/Compose/systemd validators + backups
linux_agent/agent/             provider client, MCP loop, approval, CLI
linux_agent/ui/                Starlette backend, SQLite store, keyring, SSE, approvals
linux_agent/security.py        validation, redaction, path confinement
linux_agent/runner.py          no-shell subprocess runner
linux_agent/runtime.py         write gate, throttle, audit decorator
config/policy.toml             allow-lists, limits, config_adapter roots
scripts/nginx_param.sh         safe nginx parameter changes
scripts/service_ctl.sh         allow-listed systemd actions
scripts/install_privileged.sh  root-owned install + visudo check
scripts/lab_demo.sh            isolated apply/rollback demo
ui/                            React + TypeScript + Tailwind frontend (i18n, settings, sessions)
ui/src-tauri/                  Tauri 2 Rust shell
tests/                         80 tests
docs/screenshots/              desktop UI screenshots
docs/report.md                 final report
docs/slides.md                 this deck
```

---

## Backup: test output

```text
$ .venv/bin/python -m unittest discover -v
test_auto_approve ... ok
test_read_only_tool_never_needs_approval ... ok
test_unknown_mutating_tool_requires_approval ... ok
test_write_tool_dry_run_needs_no_approval ... ok
test_tools_resources_and_prompts ... ok
test_write_path_with_unprivileged_fake_helper ... ok
test_dry_run_does_not_write ... ok
test_failed_config_test_removes_new_file ... ok
test_failed_config_test_restores_existing_file ... ok
test_invalid_value_is_rejected ... ok
test_list_and_get ... ok
test_rollback ... ok
test_set_http_parameter_and_backup ... ok
test_set_main_and_events_parameters ... ok
test_unknown_parameter ... ok
test_allowed_action ... ok
test_disallowed_unit ... ok
test_invalid_action_and_unit ... ok
test_service_suffix_is_normalized ... ok
test_api_requires_token ... ok
test_disallowed_origin_is_rejected ... ok
test_security_headers_are_present ... ok
test_approval_request_preview_and_approve_once ... ok
test_approval_for_session_sets_always ... ok
test_timeout_defaults_to_deny ... ok
test_valid_samples_for_every_adapter ... ok
test_invalid_samples_are_rejected ... ok
test_path_confinement_and_naming ... ok
test_dry_run_does_not_write_or_backup ... ok
test_apply_backup_and_rollback_cycle ... ok
test_rollback_to_absent_file_deletes_it ... ok
test_failed_post_write_test_restores_previous_content ... ok
test_config_tools_through_stdio_server ... ok
test_session_events_restore_after_new_backend ... ok
test_older_event_pagination_after_memory_trim ... ok
test_export_markdown_and_json ... ok
test_session_search_rename_pin_delete_and_restore ... ok
test_stop_generating_cancels_turn ... ok
test_retry_last_removes_previous_turn_and_reruns ... ok
test_regenerate_last_replaces_answer_and_restores_context ... ok
test_settings_validation_and_persistence ... ok
test_missing_os_keyring_reports_503_and_uses_env ... ok
test_write_gate_confirmation_and_persistence ... ok

----------------------------------------------------------------------
Ran 80 tests in 6.345s

OK
```
