import { useEffect, useState } from 'react'
import {
  Ban,
  CheckCircle2,
  ChevronDown,
  CircleSlash,
  Clock3,
  FileDiff,
  LoaderCircle,
  ShieldAlert,
  Wrench,
  XCircle,
} from 'lucide-react'
import type { ToolItem, ToolStatus } from '../chatState'
import { formatDuration, hasDiffLines, prettyJson, truncate, summarizeArgs } from '../format'
import { useT } from '../i18n'
import { DiffView } from './DiffView'

const STATUS_KEY: Record<ToolStatus, string> = {
  awaiting_approval: 'tool.awaiting_approval',
  running: 'tool.running',
  success: 'tool.success',
  error: 'tool.error',
  denied: 'tool.denied',
  cancelled: 'tool.cancelled',
}

function StatusIcon({ status, size = 13 }: { status: ToolStatus; size?: number }) {
  switch (status) {
    case 'success':
      return <CheckCircle2 size={size} />
    case 'error':
      return <XCircle size={size} />
    case 'denied':
      return <Ban size={size} />
    case 'cancelled':
      return <CircleSlash size={size} />
    case 'awaiting_approval':
      return <Clock3 size={size} />
    case 'running':
    default:
      return <LoaderCircle size={size} className="animate-spin" />
  }
}

function statusTone(status: ToolStatus): string {
  switch (status) {
    case 'success':
      return 'text-[var(--success)]'
    case 'error':
      return 'text-[var(--danger)]'
    case 'awaiting_approval':
      return 'text-[var(--accent)]'
    case 'running':
      return 'text-[var(--primary)]'
    case 'cancelled':
      return 'text-[var(--faint)]'
    default:
      return 'text-[var(--muted)]'
  }
}

function ToolCard({ item }: { item: ToolItem }) {
  const t = useT()
  const [open, setOpen] = useState(false)
  const isDryRun = item.mutating && item.args.dry_run !== false
  const summary = summarizeArgs(item.args)

  useEffect(() => {
    if (item.status === 'error' || item.status === 'denied') setOpen(true)
  }, [item.status])

  const output = item.output ?? ''

  return (
    <div className="tool-card overflow-hidden" data-status={item.status}>
      <button
        type="button"
        className="flex w-full items-start gap-3 px-3.5 py-3 text-left"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
      >
        <span
          className={`mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-[var(--line)] bg-[var(--panel-2)] ${statusTone(item.status)}`}
        >
          <StatusIcon status={item.status} size={14} />
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-center gap-2">
            <span className="mono text-[12.5px] font-semibold text-[var(--ink)]">{item.tool}</span>
            <span className={`badge ${item.mutating ? 'badge-accent' : 'badge-neutral'}`}>
              {item.mutating ? <Wrench size={10} /> : null}
              {item.mutating ? t('tool.write') : t('tool.read')}
            </span>
            {isDryRun ? <span className="badge badge-neutral">{t('tool.dryRun')}</span> : null}
            {item.requiresApproval && item.status === 'awaiting_approval' ? (
              <span className="badge badge-accent">
                <ShieldAlert size={10} />
                {t('tool.approval')}
              </span>
            ) : null}
          </span>
          <span className="mt-1 flex items-center gap-2 text-[11.5px] text-[var(--muted)]">
            <span className={statusTone(item.status)}>{t(STATUS_KEY[item.status])}</span>
            {item.durationMs !== undefined ? (
              <>
                <span className="text-[var(--faint)]">·</span>
                <span className="mono">{formatDuration(item.durationMs)}</span>
              </>
            ) : null}
            {item.reason ? (
              <>
                <span className="text-[var(--faint)]">·</span>
                <span className="truncate text-[var(--faint)]" title={item.reason}>
                  {truncate(item.reason, 72)}
                </span>
              </>
            ) : null}
          </span>
          {!open ? (
            <span className="mono mt-1.5 block truncate text-[11px] text-[var(--faint)]" title={summary}>
              {truncate(summary, 96)}
            </span>
          ) : null}
        </span>
        <ChevronDown
          size={15}
          className={`mt-1 shrink-0 text-[var(--faint)] transition-transform duration-150 ${open ? 'rotate-180' : ''}`}
        />
      </button>

      {open ? (
        <div className="border-t border-[var(--line)] px-3.5 pb-3.5 pt-3">
          <div className="space-y-3">
            <div>
              <div className="mb-1.5 text-[10.5px] font-semibold uppercase tracking-[0.11em] text-[var(--faint)]">
                {t('tool.arguments')}
              </div>
              <pre className="code-surface m-0 overflow-auto px-3 py-2.5 text-[11.5px]">
                {prettyJson(item.args)}
              </pre>
            </div>
            {output ? (
              <div>
                <div className="mb-1.5 flex items-center gap-1.5 text-[10.5px] font-semibold uppercase tracking-[0.11em] text-[var(--faint)]">
                  {hasDiffLines(output) ? <FileDiff size={11} /> : null}
                  {hasDiffLines(output) ? t('tool.resultDiff') : t('tool.result')}
                </div>
                {hasDiffLines(output) ? (
                  <DiffView text={output} className="max-h-72 rounded-[11px] border border-[var(--line)] py-2" />
                ) : (
                  <pre className="code-surface m-0 max-h-72 overflow-auto whitespace-pre-wrap break-words px-3 py-2.5 text-[11.5px]">
                    {output}
                  </pre>
                )}
              </div>
            ) : (
              <div className="text-[11.5px] text-[var(--faint)]">{t('tool.noResult')}</div>
            )}
          </div>
        </div>
      ) : null}
    </div>
  )
}

export function TimelineTool({ item }: { item: ToolItem }) {
  return (
    <div className="relative pl-8 pb-2.5">
      <span className="timeline-rail absolute bottom-0 left-[10px] top-0 w-px" aria-hidden="true" />
      <span className="tool-node absolute left-0 top-2.5 z-10" data-status={item.status}>
        <StatusIcon status={item.status} size={12} />
      </span>
      <ToolCard item={item} />
    </div>
  )
}
