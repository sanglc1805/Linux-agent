import { useEffect, useMemo, useState } from 'react'
import { Check, Clock3, FileDiff, LoaderCircle, ShieldAlert, Square, X } from 'lucide-react'
import type { ApprovalRequest } from '../types'
import { formatDuration, hasDiffLines, prettyJson, summarizeArgs } from '../format'
import { useT } from '../i18n'
import { DiffView } from './DiffView'

interface ApprovalModalProps {
  request: ApprovalRequest
  busy: 'approve' | 'deny' | null
  error: string | null
  onDecide: (decision: 'approve' | 'deny', always: boolean) => void
  onCancel?: () => void
  cancelling?: boolean
}

export function ApprovalModal({
  request,
  busy,
  error,
  onDecide,
  onCancel,
  cancelling = false,
}: ApprovalModalProps) {
  const t = useT()
  const [now, setNow] = useState(() => Date.now())

  useEffect(() => {
    setNow(Date.now())
    const timer = window.setInterval(() => setNow(Date.now()), 250)
    return () => window.clearInterval(timer)
  }, [request.approval_id])

  const remainingMs = Math.max(0, request.expires_at - now)
  const expired = remainingMs <= 0
  const remaining = useMemo(() => formatDuration(remainingMs), [remainingMs])
  const isDiff = hasDiffLines(request.preview)
  const argsSummary = summarizeArgs(request.args)

  return (
    <div
      className="modal-backdrop fixed inset-0 z-50 flex items-center justify-center p-5"
      role="dialog"
      aria-modal="true"
      aria-labelledby="approval-title"
    >
      <div className="modal-card flex max-h-[88vh] w-full max-w-[720px] flex-col">
        <div className="modal-accent shrink-0" />
        <div className="flex items-start gap-3 border-b border-[var(--line)] px-5 py-4">
          <span className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-[11px] border border-[color-mix(in_srgb,var(--accent)_38%,transparent)] bg-[var(--accent-soft)] text-[var(--accent)]">
            <ShieldAlert size={18} />
          </span>
          <div className="min-w-0 flex-1">
            <h2 id="approval-title" className="text-[15.5px] font-bold tracking-[-0.02em] text-[var(--ink)]">
              {t('approval.title')}
            </h2>
            <p className="mt-0.5 text-[12px] text-[var(--muted)]">{t('approval.subtitle')}</p>
          </div>
          <div
            className="countdown-box mono flex shrink-0 items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-[11.5px] font-medium"
            data-expired={expired}
            title={t('approval.timeoutTitle')}
          >
            <Clock3 size={12} />
            {expired ? t('approval.expired') : t('approval.left', { time: remaining })}
          </div>
        </div>

        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
          <div className="flex flex-wrap items-center gap-2">
            <span className="mono rounded-lg border border-[var(--line)] bg-[var(--panel-2)] px-2.5 py-1 text-[12.5px] font-semibold text-[var(--ink)]">
              {request.tool}
            </span>
            <span className="badge badge-accent">{t('approval.writeTool')}</span>
            <span className="badge badge-neutral">{t('approval.oneTime')}</span>
          </div>

          {request.description ? (
            <p className="text-[12.5px] leading-relaxed text-[var(--muted)]">{request.description}</p>
          ) : null}

          <div>
            <div className="mb-1.5 text-[10.5px] font-semibold uppercase tracking-[0.11em] text-[var(--faint)]">
              {t('approval.arguments')}
            </div>
            <pre className="code-surface m-0 max-h-40 overflow-auto whitespace-pre-wrap break-words px-3 py-2.5 text-[11.5px]">
              {Object.keys(request.args).length > 0 ? prettyJson(request.args) : '{}'}
            </pre>
            <div className="mono mt-1.5 truncate text-[10.5px] text-[var(--faint)]" title={argsSummary}>
              {argsSummary}
            </div>
          </div>

          <div>
            <div className="mb-1.5 flex items-center gap-1.5 text-[10.5px] font-semibold uppercase tracking-[0.11em] text-[var(--faint)]">
              {isDiff ? <FileDiff size={11} /> : null}
              {isDiff ? t('approval.dryRunDiff') : t('approval.dryRun')}
            </div>
            {request.preview ? (
              isDiff ? (
                <DiffView text={request.preview} className="max-h-64 rounded-[11px] border border-[var(--line)] py-2" />
              ) : (
                <pre className="code-surface m-0 max-h-64 overflow-auto whitespace-pre-wrap break-words px-3 py-2.5 text-[11.5px]">
                  {request.preview}
                </pre>
              )
            ) : (
              <div className="panel-inset px-3 py-3 text-[12px] text-[var(--faint)]">
                {t('approval.noPreview')}
              </div>
            )}
          </div>

          {error ? (
            <div className="rounded-[10px] border border-[color-mix(in_srgb,var(--danger)_35%,transparent)] bg-[var(--danger-soft)] px-3 py-2 text-[12px] text-[var(--danger)]">
              {error}
            </div>
          ) : null}

          <div className="flex gap-2.5 rounded-[12px] border border-[var(--line)] bg-[var(--panel-2)] px-3.5 py-2.5 text-[11.5px] leading-relaxed text-[var(--muted)]">
            <ShieldAlert size={14} className="mt-0.5 shrink-0 text-[var(--accent)]" />
            <span>{t('approval.note')}</span>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-end gap-2 border-t border-[var(--line)] bg-[var(--panel-2)] px-5 py-3.5">
          <div className="mr-auto flex items-center gap-2">
            <button
              type="button"
              className="btn btn-outline"
              onClick={() => onDecide('deny', false)}
              disabled={busy !== null || expired || cancelling}
            >
              <X size={14} />
              {t('approval.deny')}
            </button>
            {onCancel ? (
              <button
                type="button"
                className="btn btn-danger"
                onClick={onCancel}
                disabled={cancelling}
                title={t('chat.stop')}
              >
                {cancelling ? (
                  <LoaderCircle size={13} className="animate-spin" />
                ) : (
                  <Square size={12} />
                )}
                {cancelling ? t('chat.stopping') : t('chat.stop')}
              </button>
            ) : null}
          </div>
          <button
            type="button"
            className="btn btn-outline"
            onClick={() => onDecide('approve', true)}
            disabled={busy !== null || expired || cancelling}
            title={t('approval.sessionTitle')}
          >
            {busy === 'approve' ? t('approval.approving') : t('approval.approveSession')}
          </button>
          <button
            type="button"
            className="btn btn-accent"
            onClick={() => onDecide('approve', false)}
            disabled={busy !== null || expired || cancelling}
          >
            <Check size={14} />
            {busy === 'approve' ? t('approval.approving') : t('approval.approveOnce')}
          </button>
        </div>
      </div>
    </div>
  )
}
