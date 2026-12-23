# Linux Agent — Agentic AI with MCP-Based Tool Use in Linux

Linux Agent is a complete, runnable final project for **LINUX OSS 2026**. It connects a
large language model to a Ubuntu host through the **Model Context Protocol (MCP)**, exposes
real diagnostic and configuration tools, and keeps every state-changing action
allow-listed, dry-run-first, human-approved and audited.

The project is intentionally more than an installation tutorial: it implements the MCP
server, the privileged helper scripts, the agent loop, the approval gate, the audit trail,
a test suite, an isolated lab demonstration and a native **Linux desktop application**
(Tauri + React + TypeScript + Tailwind) with a chat timeline, diff previews, an audit log
view, a host dashboard, persisted SQLite conversations, runtime settings and guarded
configuration-file adapters.

---

## 1. What it does

| Capability | Examples |
|---|---|
| Inspect the host | identity, kernel, uptime, CPU, memory, disk, network, listening ports |
| Inspect systemd | status, journal logs, failed units, service list |
| Inspect nginx | version, `nginx -t`, managed parameters, backups, effective config |
| Inspect Docker | container list and logs |
| Managed config files | PostgreSQL, Redis, SSH, cron, Docker Compose and systemd units with validation, backup, test and rollback |
| Controlled service actions | start / stop / restart / reload an allow-listed unit |
| Safe nginx changes | change 8 parameters, validate, back up, auto-rollback on failure, reload |
| Rollback | restore a timestamped configuration backup with a safety backup |
| Audit | JSONL tool audit on the server + session transcript on the agent |
| Desktop UI | Tauri/React app: chat with live tool timeline, approval modal with dry-run diff, audit log, host dashboard |
| Sessions & settings | SQLite persistence, search, rename, pin, soft delete/restore, export Markdown/JSON, older-event pagination, stop/retry/regenerate, provider/model/timeout settings, OS keyring API keys, guarded write gate, English/Vietnamese and dark/light themes |

**31 MCP tools** (26 read-only + 5 write), **5 MCP resources/templates** (4 resources +
1 template) and **3 MCP prompts** are exposed.

The agent is model-driven, but the security boundary is not: the MCP server re-validates
every argument, the privileged helper validates again, and the operating system enforces
the sudoers rule. The desktop UI is a local shell over the same boundary: its Python
backend binds only to `127.0.0.1`, requires a random per-launch token, enforces approvals
server-side and streams the same MCP tool execution that the CLI uses.

---

## 2. Architecture

```mermaid
flowchart LR
    U[User] -->|natural language| A[Agent CLI<br/>Groq + MCP client]
    A -->|"MCP / JSON-RPC<br/>stdio or HTTP"| S[MCP server<br/>FastMCP]
    S -->|read-only subprocess| L[systemctl, journalctl,<br/>df, ps, ss, ip, docker]
    S -->|allow-listed, dry-run| H1[service_ctl.sh]
    S -->|allow-listed, dry-run| H2[nginx_param.sh]
    H1 -->|sudo NOPASSWD<br/>root-owned helper| SY[systemd]
    H2 -->|sudo NOPASSWD<br/>root-owned helper| NG[nginx]
    H2 --> B[(timestamped<br/>backups)]
    S --> AU[(logs/audit.jsonl)]
    A --> AU2[(logs/sessions/*.jsonl)]
```

The agent never receives a shell. It can only call typed tools. The server only executes
fixed argv arrays (no `shell=True`) and invokes two root-owned helpers through a narrow
sudoers rule.

### Request flow for a configuration change

```text
user: "change client_max_body_size to 20m"
  -> agent calls nginx_get_parameter / nginx_list_parameters   (read-only)
  -> agent calls nginx_set_parameter(..., dry_run=true)        (diff, no write)
  -> agent explains the diff and asks for approval
  -> approved: nginx_set_parameter(..., dry_run=false, reload=true)
       -> sudo -n /usr/local/libexec/linux-agent/nginx_param.sh set ...
            -> validate value
            -> copy current files to /var/backups/linux-agent/nginx/<id>
            -> write the managed drop-in or main directive atomically
            -> nginx -t
            -> on failure: restore backup and exit non-zero
            -> on success + --reload: systemctl reload nginx
  -> agent calls nginx_get_parameter to verify the new value
  -> every step is appended to the server audit log
```

---

## 3. Quick start (read-only, no root)

Requirements: Ubuntu 24.04/26.04 (tested on 26.04), Python 3.11+, systemd, nginx for the
nginx tools, optional Docker for the container tools.

```bash
cd /home/lcsang/linux-agent
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
# edit .env and set GROQ_API_KEY

.venv/bin/python agent.py --list-tools
.venv/bin/python agent.py

# Desktop UI (build once, then launch the native window):
make ui-tauri
./ui/src-tauri/target/release/linux-agent
```

See [Section 6](#6-desktop-ui-tauri--react--python) for the desktop application, its
screenshots and the browser-only fallback (`make ui`).

Example prompts:

```text
Is nginx healthy? Show the last 20 journal lines.
Give me a host health summary and rank the findings by severity.
Which containers are running, and are any unhealthy?
Show me the managed nginx parameters and explain client_max_body_size.
Plan a change of client_max_body_size to 20m and show the dry-run diff.
```

By default `config/policy.toml` has `allow_write = false`, so even if the model asks for a
change, the server rejects it unless it is a dry run.

---

## 4. Enable controlled writes (one-time root install)

The helpers must be root-owned; otherwise a user could edit a script that sudo runs as
root. The installer copies them to `/usr/local/libexec/linux-agent`, writes
`/etc/linux-agent/allowed-units`, validates the sudoers rule with `visudo`, and installs
it atomically.

```bash
sudo scripts/install_privileged.sh --user "$USER" --units "nginx"

# Verify the non-interactive rule:
sudo -n /usr/local/libexec/linux-agent/nginx_param.sh list

# Enable writes for one agent session:
LINUX_AGENT_ALLOW_WRITE=1 .venv/bin/python agent.py
```

Then ask:

```text
Inspect nginx, then change client_max_body_size to 20m. Show the diff first.
After I approve, apply it and reload. Verify the value afterwards.
List the nginx backups and roll back the last change.
```

Add more units only when needed, for example `--units "nginx cron"` and the matching
`allowed = ["nginx", "cron"]` in `config/policy.toml`. Keep both layers in sync.

To remove everything (keeping logs/backups):

```bash
sudo scripts/uninstall_privileged.sh
sudo scripts/uninstall_privileged.sh --purge   # also delete logs and backups
```

---

## 5. Isolated lab demo (no root)

`scripts/lab_demo.sh` creates a temporary nginx-like configuration tree and a fake
`nginx`/`systemctl`, then runs the real server, helper and agent against it. It proves the
apply → verify → backup → rollback path without touching `/etc/nginx` or requiring sudo.
It still uses the real MCP server and the real `scripts/nginx_param.sh`.

```bash
bash scripts/lab_demo.sh
# artifacts stay in the printed LAB directory; the script cleans up unless KEEP=1
```

This is the recommended fallback for a presentation when the demo machine cannot grant
sudo.

---

## 6. Desktop UI (Tauri + React + Python)

The repository ships a native Linux desktop client for Linux Agent. It is a thin Tauri 2
window over a local Python backend (Starlette + Uvicorn) that drives the same `MCPAgent`,
MCP server, policy, approval gate and audit log as the CLI.

```bash
make ui-tauri                                   # build ui/dist + the Tauri release binary
./ui/src-tauri/target/release/linux-agent       # launch the desktop app
make ui                                         # browser-only fallback: build + serve + open
```

How it works:

- The Tauri shell picks a free localhost port, generates a random token from
  `/dev/urandom`, spawns `.venv/bin/python -m linux_agent.ui.app` with that port and
  token, waits for `/api/health`, navigates the webview to `/#token=…`, then shows the
  window. It kills the backend when the window exits.
- The backend listens on `127.0.0.1` only. Every `/api/*` route except `/api/health`
  requires `X-UI-Token`; disallowed `Origin` headers are rejected with `403`. Responses
  carry CSP, `nosniff`, `no-referrer`, `X-Frame-Options: DENY` and `no-store`.
- The token lives in memory in the frontend, is read from the URL fragment and is removed
  from browser history; it is never written to `localStorage`. Only the theme and language
  preferences are stored there (`linux-agent-theme`, `linux-agent-language`).
- Approvals are enforced on the server: one pending request per call, one-time ID bound
  to its session, a dry-run preview generated before the modal opens, default-deny on
  timeout (120 s default, editable in Settings between 5 and 900 s and persisted in
  SQLite), and `Approve for session` mapped to the existing per-session `always` behaviour.
- Conversations, tool calls, approval decisions and results stream to the UI over SSE
  (`/api/sessions/{id}/events`) with sequence-number replay, so a reconnect resumes where
  it stopped. Older events are paged from SQLite
  (`/api/sessions/{id}/events/history`) instead of trimming persisted history.
- Sessions, events and settings are persisted in `data/ui.sqlite3`. Reopening the app
  restores the list and lazily loads recent history for the selected conversation; MCP
  runtimes start on demand. `DELETE /api/sessions/{id}` soft-deletes by default; the
  Trash view can restore or permanently delete (`?hard=1`).
- Users can search, rename, pin, soft-delete, export Markdown or JSON, stop a running
  turn, retry the last user message, or regenerate the last answer. Cancelled turns appear
  as `cancelled` in the timeline.
- Settings selects provider and model (`groq` or `openai` with their allow-listed model
  ids), stores API keys in the OS keyring (Python `keyring` or `secret-tool`; no plaintext
  fallback, 503 when no keyring is available), and toggles `[security] allow_write` only
  after typing the exact phrase `ENABLE WRITE ACCESS`. An environment override
  (`LINUX_AGENT_ALLOW_WRITE`) always wins.

Screens and features:

| Screen | Contents |
|---|---|
| Chat | Conversation sidebar with search, pin, rename, trash/restore and export; Markdown answers; live tool timeline cards (arguments, output, duration); stop/retry/regenerate controls; older-history pagination; expandable approval modal with unified diff and countdown; starter prompts; interleaved host context panel |
| Audit log | Filterable view of `logs/audit.jsonl` (event, outcome, search), per-entry argument/result expansion, stats and 7 s auto-refresh |
| System | Host card, memory/disk/load/nginx metrics, managed nginx parameters, runtime policy and security model, searchable 31-tool catalogue |
| Settings | Provider/model selection, editable approval timeout, keyring API-key status/add/remove, guarded write-gate confirmation, effective policy viewer, dark/light theme and English/Vietnamese language |
| Appearance | Dark (default) and light themes, bundled Manrope and JetBrains Mono fonts |

Screenshots from the live app (full-size files in `docs/screenshots/`):

| Screen | Light | Dark |
|---|---|---|
| Chat / overview | ![Chat light](docs/screenshots/chat-light.png) | ![Chat dark](docs/screenshots/chat-dark.png) |
| Tool timeline after a denied approval | ![Denied](docs/screenshots/tool-denied.png) | |
| Approval modal with dry-run diff | ![Approval](docs/screenshots/approval.png) | |
| Audit log | ![Audit](docs/screenshots/audit.png) | |
| Host dashboard | ![System](docs/screenshots/system.png) | |
| Settings, keyring and write gate | ![Settings](docs/screenshots/settings.png) | |

The UI does not weaken the CLI security model: the backend runs the same agent loop, the
model still cannot call a shell, and approving a write only authorises one MCP call that
the server validates again (and still rejects when `allow_write = false`).

---

## 7. Tool catalog

### Read-only (26 tools)

| Tool | Purpose |
|---|---|
| `system_overview` | Host, OS, kernel, uptime, load, CPU, memory, systemd state |
| `service_status` | `systemctl status` + recent lines |
| `service_logs` | `journalctl` with validated line count and time window |
| `list_services` | Services filtered by state |
| `failed_units` | Failed units with descriptions |
| `disk_usage` | `df -hT` |
| `process_top` | Top processes by CPU or memory |
| `network_overview` | Interfaces, routes, DNS |
| `listening_ports` | `ss -tulpn` (fallback `ss -tuln`) |
| `http_probe` | Local-only HTTP(S) probe, status/latency/headers/body preview |
| `package_info` | Installed version + APT policy |
| `read_config` | Read a file below allowed roots, redact secrets, line numbers |
| `container_list` | Docker containers |
| `container_logs` | Docker container logs |
| `nginx_info` | nginx version, unit state, config test |
| `nginx_list_parameters` | Current managed values |
| `nginx_get_parameter` | One managed value |
| `nginx_test_config` | Privileged `nginx -t` |
| `nginx_list_backups` | Timestamped backups |
| `nginx_diff_backup` | Unified diff for a backup |
| `config_adapters` | List adapters (`postgresql`, `redis`, `ssh`, `cron`, `compose`, `systemd`), allowed roots and backup paths |
| `config_file_read` | Read a confined managed config file with secret redaction |
| `config_file_validate` | Run the adapter's syntax/semantic validator on current or proposed content |
| `config_file_test` | Run the validator plus the adapter's external test command when available |
| `config_file_list_backups` | List timestamped adapter backups |
| `config_file_diff_backup` | Diff a backup against the current managed config file |

### State-changing (5 tools; dry-run by default, approval required to apply)

| Tool | Purpose |
|---|---|
| `service_action` | start / stop / restart / reload an allow-listed unit |
| `nginx_set_parameter` | validated parameter change + backup + test + optional reload |
| `nginx_rollback` | restore a backup with a safety backup and validation |
| `config_file_apply` | validate, test, back up and atomically write a managed config file; auto-rollback on failed post-test |
| `config_file_rollback` | restore an adapter backup, or delete a file that was originally absent, with a safety backup |

The MCP tool annotations mark read-only tools with `readOnlyHint=true` and write tools with
`readOnlyHint=false`. The agent uses these annotations plus a known-name list to decide
when to ask for approval.

### Configuration-file adapters

Each adapter owns a validator, an optional external test command and scoped roots; the
shared registry supplies dry-run diffs, timestamped backups, atomic writes and automatic
rollback under `logs/config-backups/<adapter>/<backup_id>/`.

| Adapter | Files | Validation / external test |
|---|---|---|
| `postgresql` | `postgresql.conf`, `pg_hba.conf` | Typed settings, include directives, auth methods and address rules; external test when available |
| `redis` | `redis.conf` | Known directives, booleans and numeric bounds |
| `ssh` | `sshd_config` | Directive/value allow-list and Match blocks; `sshd -t -f` when available |
| `cron` | `/etc/cron.d/*` | Schedule fields, user column, environment lines and commands |
| `compose` | Docker Compose YAML | YAML/schema checks for services, images, ports and volumes; `docker compose config` when available |
| `systemd` | unit files (`*.service`, `*.timer`, …) | Section/key validation and absolute `ExecStart` checks; `systemd-analyze verify` when available |

### Resources and prompts

| Type | Name | Purpose |
|---|---|---|
| Resource | `linux://system/summary` | Live host summary |
| Resource | `linux://policy` | Active policy as JSON |
| Resource | `linux://nginx/parameters` | Current nginx values |
| Resource | `linux://config/adapters` | Adapter list, roots and backup locations as JSON |
| Template | `linux://logs/{unit}` | Last 50 journal lines |
| Prompt | `triage_service` | Read-only incident triage plan |
| Prompt | `change_nginx_parameter` | Dry-run → approve → apply → verify workflow |
| Prompt | `host_health_report` | Evidence-based health report |

---

## 8. Security model

This project is a teaching example, but it treats the LLM as **untrusted input**:

1. **No shell.** Commands are fixed `argv` arrays; no `shell=True`, no `eval`, no string
   concatenation into a shell.
2. **Typed tools.** The model can only call the 31 registered tools (26 read-only + 5
   write), all wrapped with audit decorators and MCP annotations.
3. **Two independent validators.** `linux_agent/security.py` validates unit names,
   actions, parameter names, values and paths; the shell helpers validate again. Config
   adapters run a validator first and an external test (when available) before and after
   every write.
4. **Allow-lists.** Service actions are limited to units in `policy.toml` **and**
   `/etc/linux-agent/allowed-units`. nginx parameters are limited to 8 known keys. Config
   file paths are confined to each adapter's roots.
5. **Dry-run by default.** `service_action`, `nginx_set_parameter`, `nginx_rollback`,
   `config_file_apply` and `config_file_rollback` default to `dry_run=true`.
6. **Human approval.** The CLI and UI intercept non-dry-run writes and ask for approval;
   scripted demos must pass `--auto-approve` explicitly. The UI also requires the exact
   phrase `ENABLE WRITE ACCESS` to change the persisted `allow_write` gate, and a
   `LINUX_AGENT_ALLOW_WRITE` override always takes precedence.
7. **Root-owned helpers + narrow sudoers.** Only two absolute helper paths are allowed,
   with `NOPASSWD`, no wildcard shell. The caller cannot edit the root-owned copies.
8. **Backup + test + rollback.** `nginx -t` must pass before success; a failed test or
   reload restores the previous files and removes files that did not exist before. Config
   adapters write atomically, store timestamped backups under
   `logs/config-backups/<adapter>/`, test the candidate before and after writing, and
   automatically restore the previous content when the post-write test fails.
9. **Path confinement and redaction.** `read_config` and `config_file_read` are limited to
   allowed roots; common secret assignments and private keys are redacted.
10. **Audit.** Every tool call is logged to `logs/audit.jsonl` with redacted arguments,
    result preview, status and duration. The agent keeps a separate session transcript and
    UI settings/approval decisions are audited too.
11. **Rate limit.** Writes are serialized and separated by a minimum interval.
12. **Secret storage.** The UI stores provider API keys only in the OS keyring (Python
    `keyring` or `secret-tool`), with no plaintext fallback; environment variables remain
    a read-only fallback. Session data is stored locally in SQLite and the launch token is
    memory-only.
13. **Local-first transport.** HTTP mode binds `127.0.0.1` by default; there is no built-in
    authentication, so remote exposure must go through an authenticated reverse proxy.

### Threat model (summary)

| Threat | Control |
|---|---|
| Prompt injection asks for `rm -rf /` | No shell tool; fixed argv; allow-lists |
| Model invents a unit name | Regex + allow-list at server and helper |
| Model sets a dangerous nginx directive | Parameter allow-list; values validated; `nginx -t` |
| Malicious value breaks nginx | Timestamped backup, automatic restore |
| User tampers with helper | Root-owned 0755 helper, sudoers path restriction |
| Secrets leak into logs | Redaction + result preview truncation |
| Agent changes config without consent | Dry-run default + CLI approval gate |
| Another local process calls HTTP mode | Bind localhost by default; document proxy/auth |

Known limitations are discussed in `docs/report.md` (Chapter 7), including the absence of
built-in HTTP authentication, the trust placed in the LLM provider, and the fact that
`nginx -t` validates syntax rather than business intent.

---

## 9. Configuration

`config/policy.toml` controls everything:

| Section | Meaning |
|---|---|
| `[security]` | write gate, audit path, output limits, timeouts, minimum write interval |
| `[units]` | allowed units and actions |
| `[helpers]` | installed helper directory and helper names, `use_sudo` |
| `[nginx]` | unit, helper fallback, parameter specs (context, regex, description) |
| `[files]` | roots that `read_config` may read |
| `[network]` | hosts that `http_probe` may contact |
| `[agent]` | model, max steps, tool-output cap, temperature |
| `[config_adapters]` | extra roots for managed config files and the backup directory |

Environment overrides:

| Variable | Effect |
|---|---|
| `LINUX_AGENT_POLICY` | alternate policy file |
| `LINUX_AGENT_ALLOW_WRITE=1` | enable non-dry-run writes |
| `LINUX_AGENT_AUDIT_LOG` | alternate server audit path |
| `LINUX_AGENT_HELPER_DIR` | installed helper directory |
| `LINUX_AGENT_NGINX_HELPER` / `LINUX_AGENT_SERVICE_HELPER` | explicit helper file |
| `LINUX_AGENT_USE_SUDO=0` | call helpers directly (lab/testing only) |
| `LINUX_AGENT_MAX_STEPS` | agent step limit |
| `GROQ_MODEL` | override the Groq model id |
| `LINUX_AGENT_APPROVAL_TIMEOUT` | default approval timeout in seconds (5–900) |
| `LINUX_AGENT_CONFIG_ROOTS` | additional `os.pathsep`-separated config roots |
| `LINUX_AGENT_CONFIG_BACKUP_DIR` | override config-backup directory |
| `LINUX_AGENT_UI_TOKEN` | fixed launch token for backend testing (UI normally generates one) |

Runtime settings saved through the Settings screen (provider, model, approval timeout)
live in the SQLite `settings` table (`data/ui.sqlite3`); API keys live in the OS keyring.

Keep `[units].allowed` and `/etc/linux-agent/allowed-units` consistent; they are two
independent layers.

---

## 10. MCP client configuration

Any MCP client can use the server over stdio:

```json
{
  "mcpServers": {
    "linux-agent": {
      "command": "/home/lcsang/linux-agent/.venv/bin/python",
      "args": ["/home/lcsang/linux-agent/server.py"],
      "env": {
        "LINUX_AGENT_ALLOW_WRITE": "0"
      }
    }
  }
}
```

For HTTP (Streamable HTTP):

```bash
.venv/bin/python server.py --transport streamable-http --host 127.0.0.1 --port 8000
.venv/bin/python agent.py --transport streamable-http --url http://127.0.0.1:8000/mcp
```

See `deploy/` for a systemd unit example and a documented sudoers example. Do not expose
the HTTP transport directly to a network without authentication.

---

## 11. Project structure

```text
linux-agent/
├── agent.py                     # CLI entry point (compatibility wrapper)
├── server.py                    # MCP server entry point (compatibility wrapper)
├── config/policy.toml           # allow-lists, limits, parameter specs
├── linux_agent/
│   ├── agent/                   # Groq/OpenAI-compatible client, MCP loop, approval, CLI
│   ├── tools/                   # diagnostics, services, nginx, config_files adapters
│   ├── adapters.py              # validators/backups/rollback for 6 config families
│   ├── audit.py                 # JSONL audit log
│   ├── config.py                # policy loader + env overrides
│   ├── runner.py                # no-shell subprocess runner
│   ├── runtime.py               # write gate, rate limit, audit decorator
│   ├── security.py              # validation, redaction, path confinement
│   ├── server.py                # FastMCP registration + resources/prompts
│   └── ui/                      # local backend: Starlette app, SQLite store, secrets, SSE, approvals
├── scripts/
│   ├── nginx_param.sh           # safe nginx parameter changer
│   ├── service_ctl.sh           # allow-listed systemd helper
│   ├── install_privileged.sh    # root-owned install + sudoers validation
│   ├── uninstall_privileged.sh
│   └── lab_demo.sh              # no-root isolated demo
├── ui/                          # React + TypeScript + Tailwind frontend
│   ├── src/                     # App, chat/audit/system views, components, API client
│   └── src-tauri/               # Tauri 2 Rust shell (spawns backend, navigates webview)
├── tests/                       # 80 unittest tests (29 core + 10 adapters + 18 UI backend + 23 UI features)
├── deploy/                      # example systemd unit and sudoers file
├── docs/
│   ├── report.md                # final report (English)
│   ├── slides.md                # Marp slide deck (English)
│   ├── demo.md                  # presentation script
│   ├── screenshots/             # desktop UI screenshots used in report/README
│   └── evidence/                # captured demo transcript
└── requirements.txt
```

---

## 12. Testing

```bash
make check        # compileall + bash -n
make test         # 80 tests
make tools        # list 31 MCP tools without calling the LLM
cd ui && npm run build   # type-check + build the frontend
```

The suite covers unit validation and injection rejection, secret redaction, path
confinement, policy loading, parameter bounds, the nginx helper (dry-run, apply, invalid
value, test failure restore, rollback), the service helper (allow-list, invalid unit,
invalid action), the agent approval policy, 10 config-adapter tests (valid/invalid samples
for PostgreSQL, Redis, SSH, cron, Compose and systemd, path confinement, dry-run,
apply/backup/rollback and absent-file deletion), and an end-to-end MCP stdio test
including resources, prompts, write rejection and a lab write path. The 18 UI-backend
tests cover the token gate, origin rejection, security headers, REST contracts, approval
preview / approve-once / approve-for-session / deny / double-decision / expiry / timeout,
SSE replay and host-output parsers. The 23 UI feature tests cover SQLite persistence and
pagination, search/rename/pin/soft-delete/restore, export, cancel/retry/regenerate,
settings/provider/timeout persistence, keyring precedence, the guarded write gate, adapter
tool registration and export parsing.

Tested environment: Ubuntu 26.04.1 LTS, systemd 259, Python 3.14.4, `mcp` 1.30.0,
Groq `openai/gpt-oss-20b`, nginx 1.28.3, Node 24.24.0, Rust 1.100.1, Tauri 2.13.1,
React 19.3, Vite 8.4.4, Tailwind 4.3.5, WebKitGTK 2.52.6.

---

## 13. Troubleshooting

| Symptom | Fix |
|---|---|
| `sudo: interactive authentication is required` | Run `scripts/install_privileged.sh` or keep write mode off; read-only tools still work |
| `Privileged helper not found` | Install helpers or set `LINUX_AGENT_NGINX_HELPER` / `LINUX_AGENT_SERVICE_HELPER` |
| `nginx -t` fails as a normal user | Expected: it needs root for the pid file; the helper runs it through sudo |
| `GROQ_API_KEY is not set` | Add it to `.env` or save it in Settings (OS keyring) |
| Settings says no OS keyring is available | Install `keyring` or `libsecret-tools`/`secret-tool` and run a Secret Service daemon; keys can still be supplied via environment variables |
| Model answers without calling tools | Ask it explicitly to inspect with tools; check `--max-steps` |
| `Unit ... is not allow-listed` | Add the unit to both policy and `/etc/linux-agent/allowed-units` |
| Writes still rejected | `LINUX_AGENT_ALLOW_WRITE=1` must be set in the **server** environment |
| HTTP client cannot connect | Check `--host/--port`, URL path `/mcp`, and local firewall |
| Desktop window is blank or closes immediately | Check `/tmp/linux-agent-ui-backend.log`; build `ui/dist` with `make ui-build` and rebuild the binary with `make ui-tauri` |
| `401 token missing or rejected` in the browser | Open the full `http://127.0.0.1:<port>/#token=…` URL printed by the backend (or relaunch the desktop app) |
| A write is approved in the UI but still fails | The server write gate is off (`allow_write = false`); the approval authorises the call, it does not enable writes |
| Tauri build cannot find `cargo` | Add `~/.cargo/bin` to `PATH` or use `make ui-tauri` |
| `webkit2gtk` / GTK errors on launch | Install `libwebkit2gtk-4.1-dev`, `libgtk-3-dev` and a desktop session (X11 or Wayland) |

---

## 14. Deliverables

- Final report in English: [`docs/report.md`](docs/report.md) (prebuilt `docs/report.pdf`)
- Slide deck in English (Marp): [`docs/slides.md`](docs/slides.md) (prebuilt
  `docs/slides.pdf`, `docs/slides.pptx` and `docs/slides.html`)
- Live demonstration script: [`docs/demo.md`](docs/demo.md)
- Desktop UI: `ui/src-tauri/target/release/linux-agent` (source in `ui/`, backend in
  `linux_agent/ui/`, screenshots in `docs/screenshots/`)
- Captured lab evidence: [`docs/evidence/lab-demo.txt`](docs/evidence/lab-demo.txt)

Rebuild the desktop UI after frontend changes with:

```bash
make ui-build                 # npm install + tsc + vite build -> ui/dist
make ui-tauri                 # cargo build --release -> ui/src-tauri/target/release/linux-agent
```

Export slides to HTML/PDF with:

```bash
npx @marp-team/marp-cli docs/slides.md --html --allow-local-files --output docs/slides.html
npx @marp-team/marp-cli docs/slides.md --pdf  --allow-local-files --output docs/slides.pdf
npx @marp-team/marp-cli docs/slides.md --pptx --allow-local-files --output docs/slides.pptx
```

The code is the primary artifact; the report explains the design and evaluation, and the
slides support the oral defence.

---

## 15. License

MIT. See `LICENSE`.
