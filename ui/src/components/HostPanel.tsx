import {
  Activity,
  CircleAlert,
  Clock3,
  Cpu,
  HardDrive,
  MemoryStick,
  RefreshCw,
  Server,
  SlidersHorizontal,
} from 'lucide-react'
import type { HostSnapshot, PolicySummary } from '../types'

interface HostPanelProps {
  host: HostSnapshot | null
  policy: PolicySummary | null
  onRefresh: () => void
  refreshing: boolean
}

function meterColor(percent: number): string {
  if (percent >= 90) return 'var(--danger)'
  if (percent >= 75) return 'var(--accent)'
  return 'var(--primary)'
}

function MetricBar({ label, detail, percent, icon: Icon }: { label: string; detail: string; percent: number; icon: typeof MemoryStick }) {
  return (
    <div className="panel-inset p-3">
      <div className="flex items-center justify-between text-[11px] text-[var(--muted)]">
        <span className="flex items-center gap-1.5 font-medium">
          <Icon size={12} />
          {label}
        </span>
        <span className="mono text-[11px] text-[var(--ink)]">{percent}%</span>
      </div>
      <div className="meter-track mt-2.5">
        <div
          className="meter-fill"
          style={{ width: `${Math.max(2, Math.min(100, percent))}%`, background: meterColor(percent) }}
        />
      </div>
      <div className="mt-1.5 truncate text-[10.5px] text-[var(--faint)]">{detail}</div>
    </div>
  )
}

export function HostPanel({ host, policy, onRefresh, refreshing }: HostPanelProps) {
  const memory = host?.memory
  const disk = host?.disk
  const nginx = host?.nginx
  const params = host?.nginx_parameters ?? []

  return (
    <aside
      className="host-panel flex w-[322px] shrink-0 flex-col overflow-y-auto border-l border-[var(--line)]"
      style={{ background: 'color-mix(in srgb, var(--panel) 68%, transparent)' }}
    >
      <div className="flex items-start justify-between px-5 pb-3 pt-5">
        <div>
          <div className="text-[12px] font-semibold text-[var(--ink)]">Host context</div>
          <div className="mt-0.5 text-[11px] text-[var(--faint)]">Live through read-only MCP tools</div>
        </div>
        <button
          type="button"
          className="icon-btn"
          onClick={onRefresh}
          disabled={refreshing}
          aria-label="Refresh host context"
          title="Refresh host context"
        >
          <RefreshCw size={14} className={refreshing ? 'animate-spin' : ''} />
        </button>
      </div>

      <div className="px-5 pb-4">
        <div className="flex items-center gap-2.5">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] border border-[var(--line)] bg-[var(--panel-2)] text-[var(--primary)]">
            <Server size={17} />
          </span>
          <div className="min-w-0">
            <div className="truncate text-[13.5px] font-bold tracking-[-0.02em] text-[var(--ink)]">
              {host?.hostname ?? 'Connecting…'}
            </div>
            <div className="truncate text-[11px] text-[var(--muted)]">{host?.os ?? '—'}</div>
          </div>
        </div>
        <div className="mono mt-3 flex flex-wrap items-center gap-x-2 gap-y-1 text-[10.5px] text-[var(--faint)]">
          <span>{host?.kernel ?? 'kernel —'}</span>
          {host?.user ? (
            <>
              <span>·</span>
              <span>user {host.user}</span>
            </>
          ) : null}
        </div>
      </div>

      <div className="space-y-2.5 px-5">
        <MetricBar
          label="Memory"
          detail={memory ? `${memory.used} used of ${memory.total}` : 'Unavailable'}
          percent={memory?.percent ?? 0}
          icon={MemoryStick}
        />
        <MetricBar
          label="Disk /"
          detail={disk ? `${disk.used} used of ${disk.size} · ${disk.available} free` : 'Unavailable'}
          percent={disk?.percent ?? 0}
          icon={HardDrive}
        />

        <div className="grid grid-cols-2 gap-2.5">
          <div className="panel-inset p-3">
            <div className="flex items-center gap-1.5 text-[11px] font-medium text-[var(--muted)]">
              <Activity size={12} />
              Load average
            </div>
            <div className="mt-1.5 flex items-baseline gap-2">
              {(host?.load?.length ? host.load : [0, 0, 0]).map((value, index) => (
                <span
                  key={index}
                  className={`mono ${index === 0 ? 'text-[15px] font-semibold text-[var(--ink)]' : 'text-[11px] text-[var(--muted)]'}`}
                >
                  {value.toFixed(2)}
                </span>
              ))}
            </div>
            <div className="mt-1 text-[10.5px] text-[var(--faint)]">1m · 5m · 15m</div>
          </div>
          <div className="panel-inset p-3">
            <div className="flex items-center gap-1.5 text-[11px] font-medium text-[var(--muted)]">
              <Cpu size={12} />
              CPU
            </div>
            <div className="mono mt-1.5 text-[15px] font-semibold text-[var(--ink)]">
              {host?.cpu_cores ?? 0}
              <span className="ml-1 text-[11px] font-normal text-[var(--muted)]">cores</span>
            </div>
            <div className="mt-1 text-[10.5px] text-[var(--faint)]">systemd {host?.systemd ?? 'unknown'}</div>
          </div>
        </div>

        <div className="panel-inset divide-y divide-[var(--line)]">
          <div className="flex items-center justify-between gap-3 px-3 py-2.5">
            <span className="flex items-center gap-2 text-[12px] text-[var(--muted)]">
              <span
                className={`h-2 w-2 rounded-full ${nginx?.active ? 'bg-[var(--success)]' : 'bg-[var(--danger)]'}`}
              />
              nginx
            </span>
            <span className="text-right">
              <span className="mono block text-[11.5px] text-[var(--ink)]">
                {nginx?.state ?? 'unknown'}
                {nginx?.sub_state ? ` (${nginx.sub_state})` : ''}
              </span>
              <span className="block text-[10px] text-[var(--faint)]">{nginx?.unit ?? 'nginx'}</span>
            </span>
          </div>
          <div className="flex items-center justify-between gap-3 px-3 py-2.5">
            <span className="flex items-center gap-2 text-[12px] text-[var(--muted)]">
              {host?.failed_units ? (
                <CircleAlert size={12} className="text-[var(--danger)]" />
              ) : (
                <span className="h-2 w-2 rounded-full bg-[var(--success)]" />
              )}
              Failed units
            </span>
            <span
              className={`mono text-[11.5px] ${host?.failed_units ? 'text-[var(--danger)]' : 'text-[var(--ink)]'}`}
            >
              {host?.failed_units ?? 0}
            </span>
          </div>
          <div className="flex items-center justify-between gap-3 px-3 py-2.5">
            <span className="flex items-center gap-2 text-[12px] text-[var(--muted)]">
              <Clock3 size={12} />
              Uptime
            </span>
            <span className="max-w-[170px] truncate text-right text-[11px] text-[var(--ink)]" title={host?.uptime}>
              {host?.uptime ? host.uptime.split(' (')[0] : '—'}
            </span>
          </div>
        </div>
      </div>

      <div className="px-5 pb-5 pt-5">
        <div className="mb-2 flex items-center justify-between">
          <span className="flex items-center gap-1.5 text-[11.5px] font-semibold text-[var(--muted)]">
            <SlidersHorizontal size={12} />
            Nginx parameters
          </span>
          <span className="mono text-[10px] text-[var(--faint)]">{params.length}/8</span>
        </div>
        <div className="panel-inset divide-y divide-[var(--line)] overflow-hidden">
          {params.length === 0 ? (
            <div className="px-3 py-3 text-[11px] text-[var(--faint)]">No parameter data available.</div>
          ) : (
            params.map((param) => (
              <div key={param.name} className="flex items-center justify-between gap-2 px-3 py-[7px]">
                <span className="mono truncate text-[10.5px] text-[var(--muted)]" title={param.name}>
                  {param.name}
                </span>
                <span className="flex shrink-0 items-center gap-1.5">
                  <span className="rounded bg-[var(--panel-3)] px-1.5 py-0.5 text-[9.5px] text-[var(--faint)]">
                    {param.context}
                  </span>
                  <span className="mono text-[10.5px] font-medium text-[var(--ink)]">{param.value}</span>
                </span>
              </div>
            ))
          )}
        </div>

        {host?.warnings?.length ? (
          <div className="mt-3 flex gap-2 rounded-[10px] border border-[color-mix(in_srgb,var(--accent)_30%,var(--line))] bg-[var(--accent-soft)] px-3 py-2 text-[10.5px] leading-relaxed text-[var(--accent)]">
            <CircleAlert size={12} className="mt-0.5 shrink-0" />
            <span className="min-w-0 break-words">
              Some context could not be read: {host.warnings[0]}
            </span>
          </div>
        ) : null}

        <div className="mono mt-3 truncate text-[10px] text-[var(--faint)]" title={policy?.audit_log}>
          audit → {policy?.audit_log ?? 'logs/audit.jsonl'}
        </div>
      </div>
    </aside>
  )
}
