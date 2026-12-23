import { useEffect, useRef, useState } from 'react'
import {
  Cpu,
  MessageSquare,
  Pencil,
  Pin,
  PinOff,
  Plus,
  RotateCcw,
  Search,
  Settings,
  ScrollText,
  ShieldCheck,
  ShieldAlert,
  Trash2,
  X,
} from 'lucide-react'
import type { HostSnapshot, PolicySummary, SessionSummary, View } from '../types'
import { timeAgo } from '../format'
import { useT } from '../i18n'
import { BrandMark } from './BrandMark'

interface SidebarProps {
  view: View
  onView: (view: View) => void
  sessions: SessionSummary[]
  activeId: string | null
  onSelect: (id: string) => void
  onNew: () => void
  creating: boolean
  host: HostSnapshot | null
  policy: PolicySummary | null
  connected: boolean
  query: string
  onQueryChange: (value: string) => void
  showTrash: boolean
  onToggleTrash: () => void
  onRename: (id: string, title: string) => void
  onTogglePin: (id: string, pinned: boolean) => void
  onDelete: (id: string) => void
  onRestore: (id: string) => void
  onDeleteForever: (id: string) => void
}

export function Sidebar({
  view,
  onView,
  sessions,
  activeId,
  onSelect,
  onNew,
  creating,
  host,
  policy,
  connected,
  query,
  onQueryChange,
  showTrash,
  onToggleTrash,
  onRename,
  onTogglePin,
  onDelete,
  onRestore,
  onDeleteForever,
}: SidebarProps) {
  const t = useT()
  const [editingId, setEditingId] = useState<string | null>(null)
  const [editTitle, setEditTitle] = useState('')
  const editInputRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    if (editingId) {
      editInputRef.current?.focus()
      editInputRef.current?.select()
    }
  }, [editingId])

  useEffect(() => {
    setEditingId(null)
  }, [showTrash, view])

  const navItems: Array<{ view: View; label: string; icon: typeof MessageSquare }> = [
    { view: 'chat', label: t('nav.chat'), icon: MessageSquare },
    { view: 'audit', label: t('nav.audit'), icon: ScrollText },
    { view: 'system', label: t('nav.system'), icon: Cpu },
    { view: 'settings', label: t('nav.settings'), icon: Settings },
  ]

  const startRename = (session: SessionSummary) => {
    setEditingId(session.id)
    setEditTitle(session.title)
  }

  const commitRename = (session: SessionSummary) => {
    const next = editTitle.trim()
    setEditingId(null)
    if (next && next !== session.title) onRename(session.id, next)
  }

  return (
    <aside className="sidebar flex flex-col">
      <div className="flex items-center gap-3 px-5 pb-4 pt-5">
        <BrandMark size={38} />
        <div className="sidebar-hide-narrow min-w-0">
          <div className="text-[15px] font-bold tracking-[-0.03em] text-[var(--ink)]">Linux Agent</div>
          <div className="text-[11px] text-[var(--faint)]">{t('app.tagline')}</div>
        </div>
      </div>

      <div className="px-4 pb-4">
        <button
          type="button"
          className="btn btn-outline w-full !justify-start"
          onClick={onNew}
          disabled={creating}
          aria-label={t('sidebar.new')}
        >
          <Plus size={15} />
          <span className="sidebar-hide-narrow">
            {creating ? t('sidebar.starting') : t('sidebar.new')}
          </span>
        </button>
      </div>

      <div className="px-4 pb-3">
        <div className="sidebar-hide-narrow mb-2 px-2 text-[10.5px] font-semibold uppercase tracking-[0.13em] text-[var(--faint)]">
          {t('nav.workspace')}
        </div>
        <nav className="space-y-1" aria-label={t('nav.workspace')}>
          {navItems.map((item) => {
            const Icon = item.icon
            const active = view === item.view
            return (
              <button
                key={item.view}
                type="button"
                onClick={() => onView(item.view)}
                className={`flex w-full items-center gap-2.5 rounded-[10px] border px-2.5 py-2 text-left text-[13px] font-medium transition-colors ${
                  active
                    ? 'border-[var(--line)] bg-[var(--panel-2)] text-[var(--ink)]'
                    : 'border-transparent text-[var(--muted)] hover:bg-[var(--panel-2)] hover:text-[var(--ink)]'
                }`}
                title={item.label}
              >
                <Icon size={15} className={active ? 'text-[var(--primary)]' : ''} />
                <span className="sidebar-hide-narrow flex-1">{item.label}</span>
              </button>
            )
          })}
        </nav>
      </div>

      <div className="mx-4 h-px bg-[var(--line)]" />

      <div className="flex min-h-0 flex-1 flex-col px-4 pb-3 pt-4">
        <div className="sidebar-hide-narrow mb-2 flex items-center justify-between px-2">
          <span className="text-[10.5px] font-semibold uppercase tracking-[0.13em] text-[var(--faint)]">
            {showTrash ? t('sidebar.trash') : t('sidebar.conversations')}
          </span>
          <div className="flex items-center gap-1.5">
            <span className="mono text-[10px] text-[var(--faint)]">{sessions.length}</span>
            <button
              type="button"
              onClick={onToggleTrash}
              className={`flex h-5 w-5 items-center justify-center rounded-md transition hover:bg-[var(--panel-3)] ${
                showTrash ? 'text-[var(--primary)]' : 'text-[var(--faint)] hover:text-[var(--ink)]'
              }`}
              title={showTrash ? t('sidebar.backToActive') : t('sidebar.trash')}
              aria-label={showTrash ? t('sidebar.backToActive') : t('sidebar.trash')}
              aria-pressed={showTrash}
            >
              {showTrash ? <RotateCcw size={11} /> : <Trash2 size={11} />}
            </button>
          </div>
        </div>

        {showTrash ? (
          <button
            type="button"
            onClick={onToggleTrash}
            className="sidebar-hide-narrow mb-2 flex items-center gap-1.5 rounded-[9px] border border-[var(--line)] bg-[var(--panel-2)] px-2.5 py-1.5 text-[11px] font-medium text-[var(--muted)] transition hover:text-[var(--ink)]"
          >
            <RotateCcw size={11} />
            {t('sidebar.backToActive')}
          </button>
        ) : null}

        <div className="sidebar-hide-narrow relative mb-2.5">
          <Search
            size={12}
            className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--faint)]"
          />
          <input
            className="input !py-1.5 !pl-7 !pr-7 !text-[12px]"
            value={query}
            onChange={(event) => onQueryChange(event.target.value)}
            placeholder={t('sidebar.search')}
            aria-label={t('sidebar.search')}
          />
          {query ? (
            <button
              type="button"
              onClick={() => onQueryChange('')}
              className="absolute right-1.5 top-1/2 flex h-5 w-5 -translate-y-1/2 items-center justify-center rounded-md text-[var(--faint)] transition hover:bg-[var(--panel-3)] hover:text-[var(--ink)]"
              title={t('sidebar.clearSearch')}
              aria-label={t('sidebar.clearSearch')}
            >
              <X size={11} />
            </button>
          ) : null}
        </div>

        <div className="min-h-0 flex-1 space-y-1 overflow-y-auto pr-0.5">
          {sessions.length === 0 ? (
            <div className="sidebar-hide-narrow px-2 py-4 text-[12px] leading-relaxed text-[var(--faint)]">
              {showTrash
                ? t('sidebar.emptyTrash')
                : query.trim()
                  ? t('sidebar.emptySearch')
                  : t('sidebar.empty')}
            </div>
          ) : null}

          {sessions.map((session) => {
            const active = session.id === activeId
            const deleted = Boolean(session.deleted_at)

            if (deleted) {
              return (
                <div
                  key={session.id}
                  className="sidebar-session rounded-[11px] px-3 py-2.5"
                  data-active={false}
                >
                  <div className="flex items-center gap-1.5 pr-[52px]">
                    <span className="sidebar-hide-narrow truncate text-[12.5px] font-semibold text-[var(--muted)]">
                      {session.title}
                    </span>
                  </div>
                  <div className="sidebar-hide-narrow mt-1 flex items-center gap-1.5 text-[10.5px] text-[var(--faint)]">
                    <span className="badge badge-danger !px-1.5 !py-0 !text-[9px]">
                      {t('sidebar.deleted')}
                    </span>
                    <span>{timeAgo(session.deleted_at ?? session.updated_at)}</span>
                  </div>
                  <div className="absolute right-1.5 top-2.5 flex items-center gap-0.5">
                    <button
                      type="button"
                      onClick={() => onRestore(session.id)}
                      className="flex h-6 w-6 items-center justify-center rounded-md text-[var(--muted)] transition hover:bg-[var(--panel-3)] hover:text-[var(--success)]"
                      title={t('sidebar.restore')}
                      aria-label={`${t('sidebar.restore')} ${session.title}`}
                    >
                      <RotateCcw size={12} />
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        if (window.confirm(t('sidebar.deleteForeverConfirm', { title: session.title }))) {
                          onDeleteForever(session.id)
                        }
                      }}
                      className="flex h-6 w-6 items-center justify-center rounded-md text-[var(--faint)] transition hover:bg-[var(--panel-3)] hover:text-[var(--danger)]"
                      title={t('sidebar.deleteForever')}
                      aria-label={`${t('sidebar.deleteForever')} ${session.title}`}
                    >
                      <Trash2 size={12} />
                    </button>
                  </div>
                </div>
              )
            }

            if (editingId === session.id) {
              return (
                <div
                  key={session.id}
                  className="sidebar-session rounded-[11px] border-[var(--line)] bg-[var(--panel-2)] px-2.5 py-2"
                >
                  <input
                    ref={editInputRef}
                    className="input !py-1 !text-[12px]"
                    value={editTitle}
                    maxLength={120}
                    onChange={(event) => setEditTitle(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter') {
                        event.preventDefault()
                        commitRename(session)
                      } else if (event.key === 'Escape') {
                        event.preventDefault()
                        setEditingId(null)
                      }
                    }}
                    onBlur={() => commitRename(session)}
                    aria-label={t('sidebar.rename')}
                  />
                  <div className="sidebar-hide-narrow mt-1 px-0.5 text-[9.5px] text-[var(--faint)]">
                    {t('sidebar.renameHint')}
                  </div>
                </div>
              )
            }

            return (
              <div key={session.id} className="sidebar-session group rounded-[11px]" data-active={active}>
                <button
                  type="button"
                  onClick={() => onSelect(session.id)}
                  onDoubleClick={() => startRename(session)}
                  className="block w-full px-3 py-2.5 text-left"
                  title={session.title}
                >
                  <div className="flex items-center gap-1.5 pr-[64px]">
                    {session.pinned ? (
                      <Pin
                        size={11}
                        className="shrink-0 text-[var(--accent)]"
                        fill="currentColor"
                        aria-label={t('sidebar.pin')}
                      />
                    ) : null}
                    <span className="sidebar-hide-narrow truncate text-[12.5px] font-semibold text-[var(--ink)]">
                      {session.title}
                    </span>
                    {session.running ? (
                      <span className="h-1.5 w-1.5 shrink-0 animate-pulse rounded-full bg-[var(--accent)]" />
                    ) : null}
                  </div>
                  <div className="sidebar-hide-narrow mt-1 flex items-center gap-1.5 text-[10.5px] text-[var(--faint)]">
                    <span>{timeAgo(session.updated_at)}</span>
                    <span>·</span>
                    <span>{t('sidebar.msgs', { count: session.message_count })}</span>
                  </div>
                </button>
                <div
                  className={`absolute right-1.5 top-2 flex items-center gap-0.5 transition group-hover:opacity-100 focus-within:opacity-100 ${
                    active ? 'opacity-70' : 'opacity-0'
                  }`}
                >
                  <button
                    type="button"
                    onClick={(event) => {
                      event.stopPropagation()
                      onTogglePin(session.id, !session.pinned)
                    }}
                    className={`flex h-6 w-6 items-center justify-center rounded-md transition hover:bg-[var(--panel-3)] ${
                      session.pinned ? 'text-[var(--accent)]' : 'text-[var(--faint)] hover:text-[var(--ink)]'
                    }`}
                    title={session.pinned ? t('sidebar.unpin') : t('sidebar.pin')}
                    aria-label={`${session.pinned ? t('sidebar.unpin') : t('sidebar.pin')} ${session.title}`}
                  >
                    {session.pinned ? <PinOff size={11} /> : <Pin size={11} />}
                  </button>
                  <button
                    type="button"
                    onClick={(event) => {
                      event.stopPropagation()
                      startRename(session)
                    }}
                    className="flex h-6 w-6 items-center justify-center rounded-md text-[var(--faint)] transition hover:bg-[var(--panel-3)] hover:text-[var(--ink)]"
                    title={t('sidebar.rename')}
                    aria-label={`${t('sidebar.rename')} ${session.title}`}
                  >
                    <Pencil size={11} />
                  </button>
                  <button
                    type="button"
                    onClick={(event) => {
                      event.stopPropagation()
                      if (window.confirm(t('sidebar.deleteConfirm', { title: session.title }))) {
                        onDelete(session.id)
                      }
                    }}
                    className="flex h-6 w-6 items-center justify-center rounded-md text-[var(--faint)] transition hover:bg-[var(--panel-3)] hover:text-[var(--danger)]"
                    title={t('sidebar.delete')}
                    aria-label={`${t('sidebar.delete')} ${session.title}`}
                  >
                    <Trash2 size={11} />
                  </button>
                </div>
              </div>
            )
          })}
        </div>
      </div>

      <div className="p-4 pt-1">
        <div className="panel-soft sidebar-hide-narrow p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] font-semibold text-[var(--muted)]">{t('sidebar.backend')}</span>
            <span className="flex items-center gap-1.5 text-[10.5px] font-medium text-[var(--muted)]">
              <span
                className={`h-1.5 w-1.5 rounded-full ${connected ? 'bg-[var(--success)]' : 'animate-pulse bg-[var(--accent)]'}`}
              />
              {connected ? t('sidebar.connected') : t('sidebar.reconnecting')}
            </span>
          </div>
          <div className="mono mt-2 truncate text-[10.5px] text-[var(--faint)]" title={host?.hostname}>
            {host?.hostname ?? 'host'} · {policy?.model ?? 'model'}
          </div>
          <div className="mt-2.5 flex flex-wrap gap-1.5">
            <span className={`badge ${policy?.write_enabled ? 'badge-success' : 'badge-accent'}`}>
              {policy?.write_enabled ? <ShieldCheck size={10} /> : <ShieldAlert size={10} />}
              {policy?.write_enabled ? t('sidebar.writeOn') : t('sidebar.writeOff')}
            </span>
            <span className="badge badge-neutral">MCP stdio</span>
          </div>
        </div>
      </div>
    </aside>
  )
}
