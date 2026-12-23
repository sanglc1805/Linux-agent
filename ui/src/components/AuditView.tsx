import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Ban,
  CheckCircle2,
  ChevronDown,
  Clock3,
  FileJson,
  RefreshCw,
  ScrollText,
  Search,
  ShieldCheck,
  Wrench,
  XCircle,
} from 'lucide-react'
import { api } from '../api'
import type { AuditEntry } from '../types'
import { formatClock, formatDuration, prettyJson, truncate } from '../format'

const EVENT_OPTIONS = [
  { value: '', label: 'All events' },
  { value: 'tool_call', label: 'tool_call' },
  { value: 'approval_requested', label: 'approval_requested' },
  { value: 'approval_decision', label: 'approval_decision' },
  { value: 'approval', label: 'approval' },
  { value: 'user_message', label: 'user_message' },
  { value: 'assistant_message', label: 'assistant_message' },
  { value: 'session_start', label: 'session_start' },
  { value: 'turn_finished', label: 'turn_finished' },
]

function outcomeBadge(entry: AuditEntry) {
  if (entry.event === 'approval_decision') {
    return entry.allowed ? (
      <span className="badge badge-success">
        <ShieldCheck size={10} /> allowed
      </span>
    ) : (
      <span className="badge badge-danger">
        <Ban size={10} /> denied
      </span>
    )
  }
  if (entry.event === 'approval_requested') {
    return (
      <span className="badge badge-accent">
        <Clock3 size={10} /> requested
      </span>
    )
  }
  if (entry.ok === true) {
    return (
      <span className="badge badge-success">
        <CheckCircle2 size={10} /> ok
      </span>
    )
  }
  if (entry.ok === false) {
    return (
      <span className="badge badge-danger">
        <XCircle size={10} /> failed
      </span>
    )
  }
  return <span className="badge badge-neutral">info</span>
}

function detailSummary(entry: AuditEntry): string {
  if (entry.error) return String(entry.error)
  if (entry.reason && entry.event?.startsWith('approval')) return String(entry.reason)
  if (entry.event === 'tool_call' && entry.result) return truncate(String(entry.result), 150)
  if (entry.args && Object.keys(entry.args).length > 0) return truncate(prettyJson(entry.args), 150)
  if (entry.result) return truncate(String(entry.result), 150)
  if (entry.content) return truncate(String(entry.content), 150)
  if (entry.model) return `model ${entry.model}`
  return '—'
}

function AuditRow({ entry, index }: { entry: AuditEntry; index: number }) {
  const [open, setOpen] = useState(false)
  const hasExtra = Boolean(
    entry.args || entry.result || entry.error || entry.reason || entry.session_id || entry.approval_id,
  )
  return (
    <>
      <tr className="align-top">
        <td className="mono whitespace-nowrap text-[11.5px] text-[var(--muted)]">
          {formatClock(entry.ts)}
        </td>
        <td>
          <span className="mono text-[11.5px] font-medium text-[var(--ink)]">{entry.event ?? '—'}</span>
        </td>
        <td>
          {entry.tool ? (
            <span className="mono inline-flex items-center gap-1.5 rounded-md border border-[var(--line)] bg-[var(--panel-2)] px-2 py-0.5 text-[11px] text-[var(--ink)]">
              <Wrench size={10} className="text-[var(--faint)]" />
              {entry.tool}
            </span>
          ) : (
            <span className="text-[11.5px] text-[var(--faint)]">—</span>
          )}
        </td>
        <td>{outcomeBadge(entry)}</td>
        <td className="max-w-[420px]">
          <button
            type="button"
            className="flex w-full items-start gap-2 text-left"
            onClick={() => hasExtra && setOpen((value) => !value)}
            disabled={!hasExtra}
            aria-expanded={open}
          >
            <span className="min-w-0 flex-1 break-words text-[11.5px] leading-relaxed text-[var(--muted)]">
              {detailSummary(entry)}
            </span>
            {hasExtra ? (
              <ChevronDown
                size={13}
                className={`mt-0.5 shrink-0 text-[var(--faint)] transition-transform ${open ? 'rotate-180' : ''}`}
              />
            ) : null}
          </button>
          {open ? (
            <div className="mt-2 space-y-2 rounded-[10px] border border-[var(--line)] bg-[var(--panel-2)] p-2.5">
              {entry.args && Object.keys(entry.args).length > 0 ? (
                <div>
                  <div className="mb-1 text-[10px] font-semibold uppercase tracking-[0.1em] text-[var(--faint)]">
                    args
                  </div>
                  <pre className="code-surface m-0 max-h-40 overflow-auto px-2.5 py-2 text-[11px]">
                    {prettyJson(entry.args)}
                  </pre>
                </div>
              ) : null}
              {entry.result ? (
                <div>
                  <div className="mb-1 text-[10px] font-semibold uppercase tracking-[0.1em] text-[var(--faint)]">
                    result
                  </div>
                  <pre className="code-surface m-0 max-h-56 overflow-auto whitespace-pre-wrap break-words px-2.5 py-2 text-[11px]">
                    {String(entry.result)}
                  </pre>
                </div>
              ) : null}
              {entry.error ? (
                <div className="text-[11.5px] text-[var(--danger)]">error: {String(entry.error)}</div>
              ) : null}
              <div className="mono flex flex-wrap gap-x-4 gap-y-1 text-[10.5px] text-[var(--faint)]">
                {entry.session_id ? <span>session {String(entry.session_id)}</span> : null}
                {entry.approval_id ? <span>approval {String(entry.approval_id).slice(0, 10)}…</span> : null}
                {entry.pid ? <span>pid {String(entry.pid)}</span> : null}
                {entry.user ? <span>user {String(entry.user)}</span> : null}
                <span>#{index + 1}</span>
              </div>
            </div>
          ) : null}
        </td>
        <td className="mono whitespace-nowrap text-right text-[11px] text-[var(--faint)]">
          {entry.duration_ms !== undefined ? formatDuration(entry.duration_ms) : '—'}
        </td>
      </tr>
    </>
  )
}

export function AuditView() {
  const [entries, setEntries] = useState<AuditEntry[]>([])
  const [total, setTotal] = useState(0)
  const [path, setPath] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [event, setEvent] = useState('')
  const [ok, setOk] = useState('')
  const [query, setQuery] = useState('')
  const [debouncedQuery, setDebouncedQuery] = useState('')
  const requestSeq = useRef(0)

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQuery(query.trim()), 250)
    return () => window.clearTimeout(timer)
  }, [query])

  const load = useCallback(
    async (showSpinner = true) => {
      const seq = ++requestSeq.current
      if (showSpinner) setLoading(true)
      try {
        const params: Record<string, string> = { limit: '500' }
        if (event) params.event = event
        if (ok) params.ok = ok
        if (debouncedQuery) params.q = debouncedQuery
        const data = await api.getAuditFiltered(params)
        if (seq !== requestSeq.current) return
        setEntries(data.entries)
        setTotal(data.total)
        setPath(data.path)
        setError(null)
      } catch (err) {
        if (seq !== requestSeq.current) return
        setError(err instanceof Error ? err.message : String(err))
      } finally {
        if (seq === requestSeq.current) setLoading(false)
      }
    },
    [event, ok, debouncedQuery],
  )

  useEffect(() => {
    void load(true)
  }, [load])

  useEffect(() => {
    const timer = window.setInterval(() => void load(false), 7000)
    return () => window.clearInterval(timer)
  }, [load])

  const stats = useMemo(() => {
    let toolCalls = 0
    let approvals = 0
    let failures = 0
    for (const entry of entries) {
      if (entry.event === 'tool_call') toolCalls += 1
      if (entry.event === 'approval_decision') approvals += 1
      if (entry.ok === false) failures += 1
    }
    return { toolCalls, approvals, failures }
  }, [entries])

  const hasFilters = Boolean(event || ok || debouncedQuery)

  return (
    <section className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto w-full max-w-[1180px] space-y-4 px-6 py-6">
        <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
          <div className="panel px-4 py-3.5">
            <div className="text-[10.5px] font-semibold uppercase tracking-[0.11em] text-[var(--faint)]">
              Matching entries
            </div>
            <div className="mono mt-1 text-[22px] font-semibold text-[var(--ink)]">{total}</div>
            <div className="mt-0.5 text-[11px] text-[var(--muted)]">newest first</div>
          </div>
          <div className="panel px-4 py-3.5">
            <div className="text-[10.5px] font-semibold uppercase tracking-[0.11em] text-[var(--faint)]">
              Tool calls shown
            </div>
            <div className="mono mt-1 text-[22px] font-semibold text-[var(--ink)]">{stats.toolCalls}</div>
            <div className="mt-0.5 text-[11px] text-[var(--muted)]">MCP executions</div>
          </div>
          <div className="panel px-4 py-3.5">
            <div className="text-[10.5px] font-semibold uppercase tracking-[0.11em] text-[var(--faint)]">
              Approval decisions
            </div>
            <div className="mono mt-1 text-[22px] font-semibold text-[var(--ink)]">{stats.approvals}</div>
            <div className="mt-0.5 text-[11px] text-[var(--muted)]">approved / denied</div>
          </div>
          <div className="panel px-4 py-3.5">
            <div className="text-[10.5px] font-semibold uppercase tracking-[0.11em] text-[var(--faint)]">
              Failures shown
            </div>
            <div
              className="mono mt-1 text-[22px] font-semibold"
              style={{ color: stats.failures ? 'var(--danger)' : 'var(--ink)' }}
            >
              {stats.failures}
            </div>
            <div className="mt-0.5 text-[11px] text-[var(--muted)]">ok=false entries</div>
          </div>
        </div>

        <div className="panel overflow-hidden">
          <div className="flex flex-wrap items-center gap-2 border-b border-[var(--line)] px-4 py-3">
            <div className="relative min-w-[200px] flex-1">
              <Search
                size={14}
                className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[var(--faint)]"
              />
              <input
                className="input !pl-8"
                value={query}
                onChange={(changeEvent) => setQuery(changeEvent.target.value)}
                placeholder="Search tools, arguments, results, session ids…"
                aria-label="Search audit log"
              />
            </div>
            <select
              className="input !w-auto"
              value={event}
              onChange={(changeEvent) => setEvent(changeEvent.target.value)}
              aria-label="Filter by event"
            >
              {EVENT_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
            <select
              className="input !w-auto"
              value={ok}
              onChange={(changeEvent) => setOk(changeEvent.target.value)}
              aria-label="Filter by outcome"
            >
              <option value="">Any outcome</option>
              <option value="true">ok / allowed</option>
              <option value="false">failed / denied</option>
            </select>
            {hasFilters ? (
              <button
                type="button"
                className="btn btn-ghost"
                onClick={() => {
                  setEvent('')
                  setOk('')
                  setQuery('')
                }}
              >
                Clear
              </button>
            ) : null}
            <button
              type="button"
              className="icon-btn border border-[var(--line)]"
              onClick={() => void load(true)}
              disabled={loading}
              aria-label="Refresh audit log"
              title="Refresh audit log"
            >
              <RefreshCw size={14} className={loading ? 'animate-spin' : ''} />
            </button>
          </div>

          {error ? (
            <div className="m-4 rounded-[10px] border border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-[var(--danger-soft)] px-3.5 py-3 text-[12.5px] text-[var(--danger)]">
              Could not load the audit log: {error}
            </div>
          ) : entries.length === 0 ? (
            <div className="flex flex-col items-center justify-center px-6 py-16 text-center">
              <span className="flex h-12 w-12 items-center justify-center rounded-[14px] border border-[var(--line)] bg-[var(--panel-2)] text-[var(--faint)]">
                {loading ? <RefreshCw size={18} className="animate-spin" /> : <ScrollText size={20} />}
              </span>
              <div className="mt-3 text-[14px] font-semibold text-[var(--ink)]">
                {loading ? 'Loading audit log…' : hasFilters ? 'No entries match these filters' : 'No audit entries yet'}
              </div>
              <div className="mt-1 max-w-[380px] text-[12px] leading-relaxed text-[var(--muted)]">
                {hasFilters
                  ? 'Try clearing filters or searching for a different tool name.'
                  : 'Every tool call, approval request and decision will be appended here as it happens.'}
              </div>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="data-table w-full border-collapse">
                <thead>
                  <tr>
                    <th>Time</th>
                    <th>Event</th>
                    <th>Tool</th>
                    <th>Outcome</th>
                    <th>Details</th>
                    <th className="text-right">Duration</th>
                  </tr>
                </thead>
                <tbody>
                  {entries.map((entry, index) => (
                    <AuditRow key={`${entry.ts ?? 'x'}-${index}`} entry={entry} index={index} />
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--line)] bg-[var(--panel-2)] px-4 py-2.5 text-[10.5px] text-[var(--faint)]">
            <span className="mono inline-flex items-center gap-1.5 truncate" title={path}>
              <FileJson size={11} />
              {path || 'logs/audit.jsonl'}
            </span>
            <span>
              Showing {entries.length} of {total} matching entries · auto-refresh every 7s
            </span>
          </div>
        </div>
      </div>
    </section>
  )
}
