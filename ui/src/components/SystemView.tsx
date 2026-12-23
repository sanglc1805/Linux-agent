import { useMemo, useState } from 'react'
import {
  Activity,
  CheckCircle2,
  CircleAlert,
  Cpu,
  HardDrive,
  MemoryStick,
  RefreshCw,
  Search,
  Server,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Terminal,
  Wrench,
} from 'lucide-react'
import type { HostSnapshot, PolicySummary, ToolInfo } from '../types'
import { formatShortTime } from '../format'

interface SystemViewProps {
  host: HostSnapshot | null
  policy: PolicySummary | null
  tools: ToolInfo[]
  refreshing: boolean
  onRefresh: () => void
}

function ResourceCard({
  label,
  value,
  detail,
  percent,
  icon: Icon,
}: {
  label: string
  value: string
  detail: string
  percent?: number
  icon: typeof Cpu
}) {
  const color =
    percent === undefined
      ? 'var(--primary)'
      : percent >= 90
        ? 'var(--danger)'
        : percent >= 75
          ? 'var(--accent)'
          : 'var(--primary)'
  return (
    <div className="panel p-4">
      <div className="flex items-center justify-between gap-3">
        <span className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.09em] text-[var(--faint)]">
          <Icon size={13} />
          {label}
        </span>
        {percent !== undefined ? <span className="mono text-[11.5px] text-[var(--muted)]">{percent}%</span> : null}
      </div>
      <div className="mono mt-2 truncate text-[20px] font-semibold tracking-[-0.02em] text-[var(--ink)]" title={value}>
        {value}
      </div>
      {percent !== undefined ? (
        <div className="meter-track mt-2.5">
          <div
            className="meter-fill"
            style={{ width: `${Math.max(2, Math.min(100, percent))}%`, background: color }}
          />
        </div>
      ) : null}
      <div className="mt-2 truncate text-[11px] text-[var(--muted)]" title={detail}>
        {detail}
      </div>
    </div>
  )
}

export function SystemView({ host, policy, tools, refreshing, onRefresh }: SystemViewProps) {
  const [toolQuery, setToolQuery] = useState('')
  const [toolFilter, setToolFilter] = useState<'all' | 'read' | 'write'>('all')

  const readTools = tools.filter((tool) => tool.read_only).length
  const writeTools = tools.filter((tool) => !tool.read_only).length

  const filteredTools = useMemo(() => {
    const needle = toolQuery.trim().toLowerCase()
    return tools.filter((tool) => {
      if (toolFilter === 'read' && !tool.read_only) return false
      if (toolFilter === 'write' && tool.read_only) return false
      if (!needle) return true
      return `${tool.name} ${tool.description}`.toLowerCase().includes(needle)
    })
  }, [tools, toolQuery, toolFilter])

  const memory = host?.memory
  const disk = host?.disk
  const nginx = host?.nginx
  const params = host?.nginx_parameters ?? []

  return (
    <section className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto w-full max-w-[1180px] space-y-4 px-6 py-6">
        <div className="panel relative overflow-hidden p-5">
          <div
            className="pointer-events-none absolute inset-0 opacity-70"
            style={{
              background:
                'radial-gradient(520px 220px at 100% 0%, var(--primary-soft), transparent 70%), radial-gradient(360px 200px at 0% 100%, var(--accent-soft), transparent 70%)',
            }}
          />
          <div className="relative flex flex-wrap items-start justify-between gap-4">
            <div className="flex min-w-0 items-start gap-3.5">
              <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-[13px] border border-[var(--line-strong)] bg-[var(--panel-2)] text-[var(--primary)]">
                <Server size={20} />
              </span>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-[19px] font-extrabold tracking-[-0.03em] text-[var(--ink)]">
                    {host?.hostname ?? 'Host'}
                  </h2>
                  <span className="badge badge-primary">
                    <span className="h-1.5 w-1.5 rounded-full bg-[var(--primary)]" />
                    {host?.systemd === 'running' ? 'systemd running' : `systemd ${host?.systemd ?? 'unknown'}`}
                  </span>
                  {host?.failed_units ? (
                    <span className="badge badge-danger">{host.failed_units} failed units</span>
                  ) : (
                    <span className="badge badge-success">0 failed units</span>
                  )}
                </div>
                <div className="mt-1 text-[12.5px] text-[var(--muted)]">
                  {host?.os ?? 'Loading host details…'}
                  {host?.kernel ? ` · kernel ${host.kernel}` : ''}
                </div>
                <div className="mono mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[10.5px] text-[var(--faint)]">
                  <span>user {host?.user || '—'}</span>
                  <span>python {host?.python || '—'}</span>
                  <span>uptime {host?.uptime ? host.uptime.split(' (')[0] : '—'}</span>
                  <span>collected {host?.collected_at ? formatShortTime(host.collected_at) : '—'}</span>
                </div>
              </div>
            </div>
            <button type="button" className="btn btn-outline" onClick={onRefresh} disabled={refreshing}>
              <RefreshCw size={14} className={refreshing ? 'animate-spin' : ''} />
              {refreshing ? 'Refreshing…' : 'Refresh'}
            </button>
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <ResourceCard
            label="Memory"
            value={memory ? `${memory.percent}% used` : '—'}
            detail={memory ? `${memory.used} used of ${memory.total} · ${memory.available} available` : 'Unavailable'}
            percent={memory?.percent}
            icon={MemoryStick}
          />
          <ResourceCard
            label="Disk /"
            value={disk ? `${disk.percent}% used` : '—'}
            detail={disk ? `${disk.used} used of ${disk.size} · ${disk.available} free on ${disk.filesystem}` : 'Unavailable'}
            percent={disk?.percent}
            icon={HardDrive}
          />
          <ResourceCard
            label="Load average"
            value={(host?.load?.length ? host.load : [0, 0, 0]).map((value) => value.toFixed(2)).join(' / ')}
            detail={`${host?.cpu_cores ?? 0} logical CPU cores · 1m / 5m / 15m`}
            icon={Activity}
          />
          <ResourceCard
            label="Nginx service"
            value={nginx?.state ?? 'unknown'}
            detail={nginx ? `${nginx.unit}${nginx.sub_state ? ` · ${nginx.sub_state}` : ''}` : 'Unavailable'}
            icon={Server}
          />
        </div>

        <div className="grid gap-4 lg:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)]">
          <div className="panel overflow-hidden">
            <div className="flex items-center justify-between gap-3 border-b border-[var(--line)] px-4 py-3.5">
              <div>
                <h3 className="flex items-center gap-2 text-[13px] font-bold tracking-[-0.015em] text-[var(--ink)]">
                  <SlidersHorizontal size={14} className="text-[var(--primary)]" />
                  Managed nginx parameters
                </h3>
                <p className="mt-0.5 text-[11px] text-[var(--muted)]">
                  Only these {params.length || 8} parameters can be changed, through the allow-listed helper.
                </p>
              </div>
              <span className="badge badge-neutral">{params.length}/8</span>
            </div>
            <div className="overflow-x-auto">
              <table className="data-table w-full border-collapse">
                <thead>
                  <tr>
                    <th>Parameter</th>
                    <th>Context</th>
                    <th>Current</th>
                    <th>Allowed</th>
                  </tr>
                </thead>
                <tbody>
                  {params.length === 0 ? (
                    <tr>
                      <td colSpan={4} className="text-[12px] text-[var(--faint)]">
                        No nginx parameter data yet.
                      </td>
                    </tr>
                  ) : (
                    params.map((param) => (
                      <tr key={param.name}>
                        <td>
                          <div className="mono text-[11.5px] font-medium text-[var(--ink)]">{param.name}</div>
                          {param.description ? (
                            <div className="mt-0.5 max-w-[260px] text-[10.5px] leading-snug text-[var(--faint)]">
                              {param.description}
                            </div>
                          ) : null}
                        </td>
                        <td>
                          <span className="rounded bg-[var(--panel-3)] px-1.5 py-0.5 text-[10px] text-[var(--muted)]">
                            {param.context}
                          </span>
                        </td>
                        <td>
                          <span className="mono text-[11.5px] text-[var(--ink)]">{param.value}</span>
                        </td>
                        <td>
                          <span className="text-[11px] leading-snug text-[var(--muted)]">{param.allowed}</span>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>

          <div className="space-y-4">
            <div className="panel p-4">
              <h3 className="flex items-center gap-2 text-[13px] font-bold tracking-[-0.015em] text-[var(--ink)]">
                {policy?.write_enabled ? (
                  <ShieldCheck size={14} className="text-[var(--success)]" />
                ) : (
                  <ShieldAlert size={14} className="text-[var(--accent)]" />
                )}
                Runtime policy
              </h3>
              <div className="mt-3 space-y-2.5 text-[12px]">
                <div className="flex items-start justify-between gap-3">
                  <span className="text-[var(--muted)]">Write gate</span>
                  <span className={`badge ${policy?.write_enabled ? 'badge-success' : 'badge-accent'}`}>
                    {policy?.write_enabled ? 'enabled' : 'disabled'}
                  </span>
                </div>
                <div className="flex items-start justify-between gap-3">
                  <span className="text-[var(--muted)]">Allowed units</span>
                  <span className="mono text-right text-[11.5px] text-[var(--ink)]">
                    {policy?.allowed_units.join(', ') || '(none)'}
                  </span>
                </div>
                <div className="flex items-start justify-between gap-3">
                  <span className="text-[var(--muted)]">Allowed actions</span>
                  <span className="mono text-right text-[11.5px] text-[var(--ink)]">
                    {policy?.allowed_actions.join(', ') || '(none)'}
                  </span>
                </div>
                <div className="flex items-start justify-between gap-3">
                  <span className="text-[var(--muted)]">Model</span>
                  <span className="mono text-right text-[11.5px] text-[var(--ink)]">{policy?.model ?? '—'}</span>
                </div>
                <div className="flex items-start justify-between gap-3">
                  <span className="text-[var(--muted)]">Max steps / turn</span>
                  <span className="mono text-right text-[11.5px] text-[var(--ink)]">{policy?.max_steps ?? '—'}</span>
                </div>
                <div className="flex items-start justify-between gap-3">
                  <span className="text-[var(--muted)]">Approval timeout</span>
                  <span className="mono text-right text-[11.5px] text-[var(--ink)]">
                    {policy?.approval_timeout_seconds ?? '—'}s → deny
                  </span>
                </div>
                <div className="flex items-start justify-between gap-3">
                  <span className="shrink-0 text-[var(--muted)]">Policy file</span>
                  <span className="mono min-w-0 truncate text-right text-[10.5px] text-[var(--faint)]" title={policy?.policy_file}>
                    {policy?.policy_file ?? '—'}
                  </span>
                </div>
                <div className="flex items-start justify-between gap-3">
                  <span className="shrink-0 text-[var(--muted)]">Audit log</span>
                  <span className="mono min-w-0 truncate text-right text-[10.5px] text-[var(--faint)]" title={policy?.audit_log}>
                    {policy?.audit_log ?? '—'}
                  </span>
                </div>
              </div>
            </div>

            <div className="panel p-4">
              <h3 className="flex items-center gap-2 text-[13px] font-bold tracking-[-0.015em] text-[var(--ink)]">
                <CircleAlert size={14} className="text-[var(--accent)]" />
                Security model
              </h3>
              <ul className="mt-3 space-y-2 text-[11.5px] leading-relaxed text-[var(--muted)]">
                <li className="flex gap-2">
                  <CheckCircle2 size={13} className="mt-0.5 shrink-0 text-[var(--success)]" />
                  The LLM is untrusted and never gets shell access.
                </li>
                <li className="flex gap-2">
                  <CheckCircle2 size={13} className="mt-0.5 shrink-0 text-[var(--success)]" />
                  Only {tools.length} allow-listed MCP tools ({readTools} read-only, {writeTools} write) are exposed.
                </li>
                <li className="flex gap-2">
                  <CheckCircle2 size={13} className="mt-0.5 shrink-0 text-[var(--success)]" />
                  Write tools default to <span className="mono">dry_run=true</span> and need explicit approval.
                </li>
                <li className="flex gap-2">
                  <CheckCircle2 size={13} className="mt-0.5 shrink-0 text-[var(--success)]" />
                  Fixed argv helpers, path confinement, validation on two layers and JSONL audit.
                </li>
              </ul>
              {host?.warnings?.length ? (
                <div className="mt-3 rounded-[10px] border border-[color-mix(in_srgb,var(--accent)_30%,var(--line))] bg-[var(--accent-soft)] px-3 py-2 text-[10.5px] leading-relaxed text-[var(--accent)]">
                  {host.warnings.join(' · ')}
                </div>
              ) : null}
            </div>
          </div>
        </div>

        {host?.failed_preview ? (
          <div className="panel p-4">
            <h3 className="mb-2 flex items-center gap-2 text-[13px] font-bold tracking-[-0.015em] text-[var(--ink)]">
              <Terminal size={14} className="text-[var(--danger)]" />
              Failed units
            </h3>
            <pre className="code-surface m-0 max-h-48 overflow-auto whitespace-pre-wrap px-3 py-2.5 text-[11.5px]">
              {host.failed_preview}
            </pre>
          </div>
        ) : null}

        <div className="panel overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--line)] px-4 py-3.5">
            <div>
              <h3 className="flex items-center gap-2 text-[13px] font-bold tracking-[-0.015em] text-[var(--ink)]">
                <Wrench size={14} className="text-[var(--primary)]" />
                MCP tool catalogue
              </h3>
              <p className="mt-0.5 text-[11px] text-[var(--muted)]">
                {tools.length} tools exposed over stdio · {readTools} read-only · {writeTools} write with approval
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative">
                <Search
                  size={13}
                  className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--faint)]"
                />
                <input
                  className="input !w-[210px] !pl-7"
                  value={toolQuery}
                  onChange={(event) => setToolQuery(event.target.value)}
                  placeholder="Filter tools…"
                  aria-label="Filter tools"
                />
              </div>
              <div className="flex rounded-[10px] border border-[var(--line)] bg-[var(--panel-2)] p-0.5">
                {(['all', 'read', 'write'] as const).map((value) => (
                  <button
                    key={value}
                    type="button"
                    onClick={() => setToolFilter(value)}
                    className={`rounded-[8px] px-2.5 py-1 text-[11.5px] font-medium capitalize transition ${
                      toolFilter === value
                        ? 'bg-[var(--panel)] text-[var(--ink)] shadow-sm'
                        : 'text-[var(--muted)] hover:text-[var(--ink)]'
                    }`}
                  >
                    {value}
                  </button>
                ))}
              </div>
            </div>
          </div>
          <div className="grid gap-2 p-3 sm:grid-cols-2 xl:grid-cols-3">
            {filteredTools.length === 0 ? (
              <div className="px-2 py-6 text-[12px] text-[var(--faint)]">No tools match this filter.</div>
            ) : (
              filteredTools.map((tool) => (
                <div key={tool.name} className="panel-inset flex items-start gap-2.5 p-3">
                  <span
                    className={`mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-md border ${
                      tool.read_only
                        ? 'border-[var(--line)] bg-[var(--panel)] text-[var(--primary)]'
                        : 'border-[color-mix(in_srgb,var(--accent)_35%,transparent)] bg-[var(--accent-soft)] text-[var(--accent)]'
                    }`}
                  >
                    <Wrench size={11} />
                  </span>
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="mono text-[11.5px] font-semibold text-[var(--ink)]">{tool.name}</span>
                      <span className={`badge !px-1.5 !py-0 text-[9.5px] ${tool.read_only ? 'badge-neutral' : 'badge-accent'}`}>
                        {tool.read_only ? 'read' : 'write'}
                      </span>
                    </div>
                    <p className="mt-1 text-[11px] leading-snug text-[var(--muted)]">{tool.description}</p>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    </section>
  )
}
