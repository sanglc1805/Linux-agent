import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import {
  ArrowUp,
  CircleAlert,
  CircleSlash,
  Gauge,
  HardDrive,
  History,
  ListChecks,
  LoaderCircle,
  MessageSquarePlus,
  RefreshCw,
  RotateCcw,
  Server,
  ShieldAlert,
  SlidersHorizontal,
  Sparkles,
  Square,
  Terminal,
} from 'lucide-react'
import type { ChatItem } from '../chatState'
import type { HostSnapshot, PolicySummary } from '../types'
import { formatClock } from '../format'
import { useT } from '../i18n'
import { Markdown } from './Markdown'
import { TimelineTool } from './ToolCard'

interface ChatViewProps {
  sessionId: string | null
  items: ChatItem[]
  running: boolean
  sending: boolean
  hasSession: boolean
  host: HostSnapshot | null
  policy: PolicySummary | null
  llmError: string | null
  creating: boolean
  draft: string
  onDraftChange: (value: string) => void
  onSend: (text?: string) => void
  onCreate: () => void
  hasOlder: boolean
  loadingOlder: boolean
  eventCount: number
  onLoadOlder: () => void
  turnBusy: 'cancel' | 'retry' | 'regenerate' | null
  canRetry: boolean
  onCancel: () => void
  onRetry: () => void
  onRegenerate: () => void
}

interface Suggestion {
  labelKey: string
  detailKey: string
  promptKey: string
  icon: typeof Gauge
}

const SUGGESTIONS: Suggestion[] = [
  {
    labelKey: 'sugg.health.label',
    detailKey: 'sugg.health.detail',
    promptKey: 'sugg.health.prompt',
    icon: Gauge,
  },
  {
    labelKey: 'sugg.nginx.label',
    detailKey: 'sugg.nginx.detail',
    promptKey: 'sugg.nginx.prompt',
    icon: Server,
  },
  {
    labelKey: 'sugg.failed.label',
    detailKey: 'sugg.failed.detail',
    promptKey: 'sugg.failed.prompt',
    icon: ListChecks,
  },
  {
    labelKey: 'sugg.change.label',
    detailKey: 'sugg.change.detail',
    promptKey: 'sugg.change.prompt',
    icon: SlidersHorizontal,
  },
]

function UserMessage({ item }: { item: Extract<ChatItem, { kind: 'user' }> }) {
  return (
    <div className="fade-in flex justify-end">
      <div className="flex max-w-[82%] flex-col items-end">
        <div className="user-bubble text-[14px] leading-relaxed text-[var(--ink)]">{item.content}</div>
        <div className="mt-1 pr-1 text-[10.5px] text-[var(--faint)]">{formatClock(item.ts)}</div>
      </div>
    </div>
  )
}

function AssistantMessage({ item }: { item: Extract<ChatItem, { kind: 'assistant' }> }) {
  const t = useT()
  return (
    <div className="fade-in flex gap-3">
      <span className="assistant-avatar mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-[10px]">
        <Terminal size={15} />
      </span>
      <div className="min-w-0 flex-1 pt-0.5">
        <div className="mb-1 flex items-center gap-2">
          <span className="text-[12.5px] font-bold tracking-[-0.015em] text-[var(--ink)]">Linux Agent</span>
          <span className="text-[10.5px] text-[var(--faint)]">{formatClock(item.ts)}</span>
          {!item.final ? <span className="badge badge-neutral">{t('tool.running')}</span> : null}
        </div>
        <Markdown content={item.content} />
      </div>
    </div>
  )
}

function WorkingIndicator() {
  const t = useT()
  return (
    <div className="fade-in flex gap-3" aria-live="polite">
      <span className="assistant-avatar mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-[10px]">
        <Terminal size={15} />
      </span>
      <div className="flex items-center gap-2.5 pt-1.5 text-[12.5px] text-[var(--muted)]">
        <span className="flex items-center gap-1">
          <span className="thinking-dot" />
          <span className="thinking-dot" />
          <span className="thinking-dot" />
        </span>
        {t('chat.working')}
      </div>
    </div>
  )
}

export function ChatView({
  sessionId,
  items,
  running,
  sending,
  hasSession,
  host,
  policy,
  llmError,
  creating,
  draft,
  onDraftChange,
  onSend,
  onCreate,
  hasOlder,
  loadingOlder,
  eventCount,
  onLoadOlder,
  turnBusy,
  canRetry,
  onCancel,
  onRetry,
  onRegenerate,
}: ChatViewProps) {
  const t = useT()
  const bottomRef = useRef<HTMLDivElement | null>(null)
  const contentRef = useRef<HTMLDivElement | null>(null)
  const textareaRef = useRef<HTMLTextAreaElement | null>(null)
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const followRef = useRef(true)
  const lastKeyRef = useRef<string | undefined>(undefined)
  const prependAnchorRef = useRef<{ height: number; top: number; firstKey?: string } | null>(null)
  const [showJump, setShowJump] = useState(false)

  const scrollToBottom = (smooth = false) => {
    bottomRef.current?.scrollIntoView({ behavior: smooth ? 'smooth' : 'auto', block: 'end' })
  }

  useEffect(() => {
    if (followRef.current) scrollToBottom()
  }, [items.length, running])

  // Reset follow mode and jump to the newest event whenever the conversation changes.
  useEffect(() => {
    followRef.current = true
    prependAnchorRef.current = null
    setShowJump(false)
    const frame = window.requestAnimationFrame(() => scrollToBottom())
    return () => window.cancelAnimationFrame(frame)
  }, [sessionId])

  // Only auto-follow when the tail of the timeline changes (not when older pages are prepended).
  useEffect(() => {
    const last = items[items.length - 1]
    const key = last?.key
    if (lastKeyRef.current === key) return
    lastKeyRef.current = key
    if (last && (last.kind === 'user' || last.kind === 'assistant' || last.kind === 'error')) {
      followRef.current = true
      scrollToBottom()
    }
  }, [items])

  // Keep the viewport anchored on the same message after older events are prepended.
  const firstKey = items[0]?.key
  useLayoutEffect(() => {
    const node = scrollRef.current
    const anchor = prependAnchorRef.current
    if (!node || !anchor) return
    if (anchor.firstKey !== firstKey) {
      node.scrollTop = node.scrollHeight - anchor.height + anchor.top
      prependAnchorRef.current = null
    }
  }, [firstKey, items.length])

  useEffect(() => {
    const node = contentRef.current
    if (!node || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(() => {
      if (followRef.current) scrollToBottom()
    })
    observer.observe(node)
    return () => observer.disconnect()
  }, [items.length === 0])

  useEffect(() => {
    const node = textareaRef.current
    if (!node) return
    node.style.height = 'auto'
    node.style.height = `${Math.min(200, node.scrollHeight)}px`
  }, [draft])

  useEffect(() => {
    textareaRef.current?.focus()
  }, [hasSession])

  const handleScroll = () => {
    const node = scrollRef.current
    if (!node) return
    const distance = node.scrollHeight - node.scrollTop - node.clientHeight
    followRef.current = distance < 180
    setShowJump(distance > 260)
  }

  const requestOlder = () => {
    const node = scrollRef.current
    if (!node) return
    prependAnchorRef.current = {
      height: node.scrollHeight,
      top: node.scrollTop,
      firstKey,
    }
    onLoadOlder()
  }

  const submit = () => {
    const text = draft.trim()
    if (!text || running || sending || !hasSession) return
    onSend(text)
  }

  const nginx = host?.nginx
  const memory = host?.memory
  const disk = host?.disk

  const showEmpty = items.length === 0 && eventCount === 0

  return (
    <section className="relative flex min-w-0 flex-1 flex-col">
      <div
        ref={scrollRef}
        onScroll={handleScroll}
        className="chat-backdrop min-h-0 flex-1 overflow-y-auto"
      >
        {showEmpty ? (
          <div className="mx-auto flex min-h-full w-full max-w-[860px] flex-col justify-center px-6 py-10">
            <div className="welcome-hero fade-in px-7 py-7 sm:px-9 sm:py-8">
              <div className="flex items-center gap-2.5">
                <span className="badge badge-primary">
                  <Sparkles size={11} />
                  {t('chat.badge')}
                </span>
                <span className="badge badge-neutral">{policy?.model ?? t('chat.modelLoading')}</span>
              </div>
              <h2 className="mt-4 max-w-[560px] text-[27px] font-extrabold leading-[1.14] tracking-[-0.035em] text-[var(--ink)] sm:text-[31px]">
                {t('chat.welcomeTitle', { host: host?.hostname ?? 'this host' })}
              </h2>
              <p className="mt-3 max-w-[560px] text-[13.5px] leading-relaxed text-[var(--muted)]">
                {t('chat.welcomeBody')}
              </p>

              <div className="mt-5 flex flex-wrap gap-2">
                <span className="panel-inset inline-flex items-center gap-2 px-2.5 py-1.5 text-[11.5px] text-[var(--muted)]">
                  <Server size={12} className={nginx?.active ? 'text-[var(--success)]' : 'text-[var(--danger)]'} />
                  nginx <strong className="font-semibold text-[var(--ink)]">{nginx?.state ?? '…'}</strong>
                </span>
                <span className="panel-inset inline-flex items-center gap-2 px-2.5 py-1.5 text-[11.5px] text-[var(--muted)]">
                  <Gauge size={12} className="text-[var(--primary)]" />
                  memory <strong className="font-semibold text-[var(--ink)]">{memory ? `${memory.percent}%` : '…'}</strong>
                </span>
                <span className="panel-inset inline-flex items-center gap-2 px-2.5 py-1.5 text-[11.5px] text-[var(--muted)]">
                  <HardDrive size={12} className="text-[var(--primary)]" />
                  disk / <strong className="font-semibold text-[var(--ink)]">{disk ? `${disk.percent}%` : '…'}</strong>
                </span>
                <span
                  className={`panel-inset inline-flex items-center gap-2 px-2.5 py-1.5 text-[11.5px] ${
                    policy?.write_enabled ? 'text-[var(--success)]' : 'text-[var(--accent)]'
                  }`}
                >
                  <ShieldAlert size={12} />
                  {t('chat.writeGate', {
                    state: policy?.write_enabled ? t('chat.stateOn') : t('chat.stateOff'),
                  })}
                </span>
              </div>
            </div>

            <div className="mt-5 grid gap-2.5 sm:grid-cols-2">
              {SUGGESTIONS.map((suggestion, index) => {
                const Icon = suggestion.icon
                return (
                  <button
                    key={suggestion.labelKey}
                    type="button"
                    className="suggestion-card fade-in group flex items-start gap-3"
                    style={{ animationDelay: `${60 + index * 45}ms` }}
                    onClick={() => {
                      if (!hasSession) {
                        onCreate()
                        return
                      }
                      onSend(t(suggestion.promptKey))
                    }}
                    disabled={sending || running || creating}
                  >
                    <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-[10px] border border-[var(--line)] bg-[var(--panel-2)] text-[var(--primary)] transition group-hover:border-[var(--line-strong)]">
                      <Icon size={15} />
                    </span>
                    <span className="min-w-0">
                      <span className="block text-[13px] font-semibold tracking-[-0.01em] text-[var(--ink)]">
                        {t(suggestion.labelKey)}
                      </span>
                      <span className="mt-0.5 block text-[11.5px] leading-snug text-[var(--muted)]">
                        {t(suggestion.detailKey)}
                      </span>
                    </span>
                  </button>
                )
              })}
            </div>

            {llmError ? (
              <div className="mt-4 flex gap-2.5 rounded-[12px] border border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-[var(--danger-soft)] px-3.5 py-2.5 text-[12px] text-[var(--danger)]">
                <CircleAlert size={14} className="mt-0.5 shrink-0" />
                <span>{t('chat.llmUnavailable', { error: llmError })}</span>
              </div>
            ) : null}
          </div>
        ) : (
          <div ref={contentRef} className="mx-auto w-full max-w-[860px] px-6 pb-10 pt-7">
            {hasOlder ? (
              <div className="mb-5 flex justify-center">
                <button
                  type="button"
                  className="btn btn-outline !px-3 !py-1.5 !text-[11.5px]"
                  onClick={requestOlder}
                  disabled={loadingOlder}
                  title={t('chat.eventCount', { count: eventCount })}
                >
                  {loadingOlder ? (
                    <LoaderCircle size={12} className="animate-spin" />
                  ) : (
                    <History size={12} />
                  )}
                  {loadingOlder ? t('chat.loadingOlder') : t('chat.loadOlder')}
                </button>
              </div>
            ) : null}

            <div className="space-y-5">
              {items.length === 0 ? (
                <div className="panel-soft px-4 py-5 text-center text-[12px] text-[var(--faint)]">
                  {t('chat.noVisible')}
                </div>
              ) : null}
              {items.map((item) => {
                if (item.kind === 'user') return <UserMessage key={item.key} item={item} />
                if (item.kind === 'assistant') return <AssistantMessage key={item.key} item={item} />
                if (item.kind === 'tool') return <TimelineTool key={item.key} item={item} />
                if (item.kind === 'cancelled') {
                  return (
                    <div
                      key={item.key}
                      className="fade-in flex items-start gap-2.5 rounded-[12px] border border-[var(--line)] bg-[var(--panel-2)] px-3.5 py-3 text-[12.5px] text-[var(--muted)]"
                    >
                      <CircleSlash size={15} className="mt-0.5 shrink-0 text-[var(--faint)]" />
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold text-[var(--ink)]">{t('chat.cancelledTitle')}</span>
                          <span className="badge badge-neutral">{t('tool.cancelled')}</span>
                          <span className="text-[10.5px] text-[var(--faint)]">{formatClock(item.ts)}</span>
                        </div>
                        <div className="mt-0.5 break-words">
                          {item.message || t('chat.cancelledDefault')}
                        </div>
                      </div>
                    </div>
                  )
                }
                return (
                  <div
                    key={item.key}
                    className="fade-in flex items-start gap-2.5 rounded-[12px] border border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-[var(--danger-soft)] px-3.5 py-3 text-[12.5px] text-[var(--danger)]"
                  >
                    <CircleAlert size={15} className="mt-0.5 shrink-0" />
                    <div className="min-w-0 flex-1">
                      <div className="font-semibold">{t('chat.agentError')}</div>
                      <div className="mt-0.5 break-words">{item.message}</div>
                    </div>
                  </div>
                )
              })}
              {running ? <WorkingIndicator /> : null}
              <div ref={bottomRef} className="h-px" />
            </div>
          </div>
        )}
      </div>

      {showJump && !showEmpty ? (
        <button
          type="button"
          className="absolute bottom-[128px] right-5 z-10 rounded-full border border-[var(--line-strong)] bg-[var(--panel)] px-3 py-1.5 text-[11.5px] font-medium text-[var(--muted)] shadow-lg transition hover:text-[var(--ink)]"
          onClick={() => {
            followRef.current = true
            scrollToBottom(true)
          }}
        >
          {t('chat.jump')}
        </button>
      ) : null}

      <div className="composer-shell relative z-10 shrink-0 px-6 pb-5 pt-2">
        <div className="mx-auto w-full max-w-[860px]">
          {!hasSession ? (
            <div className="panel mb-3 flex flex-wrap items-center justify-between gap-3 px-4 py-3">
              <div className="text-[12.5px] text-[var(--muted)]">{t('chat.newConversationNeeded')}</div>
              <button type="button" className="btn btn-primary" onClick={onCreate} disabled={creating}>
                <MessageSquarePlus size={14} />
                {creating ? t('sidebar.starting') : t('sidebar.new')}
              </button>
            </div>
          ) : null}

          {running ? (
            <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2 px-1 text-[11.5px] text-[var(--muted)]">
              <span className="flex items-center gap-2">
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[var(--accent)]" />
                {t('chat.workingBanner')}
              </span>
              <button
                type="button"
                className="btn btn-danger !px-2.5 !py-1.5 !text-[11.5px]"
                onClick={onCancel}
                disabled={turnBusy === 'cancel'}
              >
                {turnBusy === 'cancel' ? (
                  <LoaderCircle size={12} className="animate-spin" />
                ) : (
                  <Square size={11} />
                )}
                {turnBusy === 'cancel' ? t('chat.stopping') : t('chat.stop')}
              </button>
            </div>
          ) : hasSession && canRetry ? (
            <div className="mb-2 flex flex-wrap items-center gap-2 px-1">
              <button
                type="button"
                className="btn btn-outline !px-2.5 !py-1.5 !text-[11.5px]"
                onClick={onRetry}
                disabled={turnBusy !== null}
              >
                {turnBusy === 'retry' ? (
                  <LoaderCircle size={12} className="animate-spin" />
                ) : (
                  <RotateCcw size={12} />
                )}
                {t('chat.retry')}
              </button>
              <button
                type="button"
                className="btn btn-outline !px-2.5 !py-1.5 !text-[11.5px]"
                onClick={onRegenerate}
                disabled={turnBusy !== null}
              >
                {turnBusy === 'regenerate' ? (
                  <LoaderCircle size={12} className="animate-spin" />
                ) : (
                  <RefreshCw size={12} />
                )}
                {t('chat.regenerate')}
              </button>
            </div>
          ) : null}

          <div className="composer-box flex items-end gap-2.5 p-2.5">
            <textarea
              ref={textareaRef}
              value={draft}
              onChange={(event) => onDraftChange(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.shiftKey) {
                  event.preventDefault()
                  submit()
                }
              }}
              rows={1}
              maxLength={8000}
              placeholder={
                hasSession
                  ? running
                    ? t('chat.waitTurn')
                    : t('chat.placeholder')
                  : t('chat.noSession')
              }
              disabled={!hasSession || sending}
              aria-label="Message Linux Agent"
              className="max-h-[200px] min-h-[40px] flex-1 resize-none border-0 bg-transparent px-2 py-1.5 text-[14px] leading-relaxed text-[var(--ink)] outline-none placeholder:text-[var(--faint)] disabled:opacity-60"
            />
            {running ? (
              <button
                type="button"
                className="btn btn-danger h-[38px] w-[38px] shrink-0 !p-0"
                onClick={onCancel}
                disabled={turnBusy === 'cancel'}
                aria-label={t('chat.stop')}
                title={t('chat.stop')}
              >
                {turnBusy === 'cancel' ? (
                  <LoaderCircle size={16} className="animate-spin" />
                ) : (
                  <Square size={14} />
                )}
              </button>
            ) : (
              <button
                type="button"
                className="btn btn-primary h-[38px] w-[38px] shrink-0 !p-0"
                onClick={submit}
                disabled={!hasSession || sending || !draft.trim()}
                aria-label={t('chat.send')}
                title={`${t('chat.send')} (Enter)`}
              >
                {sending ? <LoaderCircle size={16} className="animate-spin" /> : <ArrowUp size={17} />}
              </button>
            )}
          </div>
          <div className="mt-2 flex flex-wrap items-center justify-between gap-2 px-1 text-[10.5px] text-[var(--faint)]">
            <span>
              {t('chat.enterHint', { model: policy?.model ?? '—' })}
            </span>
            <span>
              {t('chat.timeoutHint', { seconds: policy?.approval_timeout_seconds ?? 120 })}
            </span>
          </div>
        </div>
      </div>
    </section>
  )
}
