import { useEffect, useRef, useState } from 'react'
import {
  ChevronDown,
  Download,
  FileJson,
  Moon,
  RefreshCw,
  ScrollText,
  ShieldAlert,
  ShieldCheck,
  Sun,
} from 'lucide-react'
import type {
  ExportFormat,
  HostSnapshot,
  PolicySummary,
  SessionSummary,
  Theme,
  View,
} from '../types'
import { useT } from '../i18n'

interface TopBarProps {
  view: View
  session: SessionSummary | null
  host: HostSnapshot | null
  policy: PolicySummary | null
  theme: Theme
  onToggleTheme: () => void
  onExport: (format: ExportFormat) => void
  exporting: boolean
  hasSession: boolean
}

export function TopBar({
  view,
  session,
  host,
  policy,
  theme,
  onToggleTheme,
  onExport,
  exporting,
  hasSession,
}: TopBarProps) {
  const t = useT()
  const [exportOpen, setExportOpen] = useState(false)
  const exportRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!exportOpen) return
    const onPointerDown = (event: MouseEvent) => {
      if (exportRef.current && !exportRef.current.contains(event.target as Node)) {
        setExportOpen(false)
      }
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setExportOpen(false)
    }
    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [exportOpen])

  useEffect(() => {
    setExportOpen(false)
  }, [view, session?.id])

  let title = t('topbar.chat')
  let subtitle = t('topbar.chatSubtitle')
  if (view === 'chat') {
    title = session?.title ?? t('topbar.newConversation')
    subtitle = session
      ? t('topbar.summary', {
          count: session.message_count,
          model: policy?.model ?? t('chat.modelLoading'),
        })
      : t('topbar.newSubtitle')
  } else if (view === 'audit') {
    title = t('topbar.audit')
    subtitle = t('topbar.auditSubtitle')
  } else if (view === 'system') {
    title = t('topbar.system')
    subtitle = host
      ? `${host.hostname} · ${host.os} · ${t('topbar.systemSubtitle')}`
      : t('topbar.systemSubtitle')
  } else if (view === 'settings') {
    title = t('topbar.settings')
    subtitle = t('topbar.settingsSubtitle')
  }

  return (
    <header className="topbar flex h-[62px] shrink-0 items-center justify-between gap-4 px-6">
      <div className="min-w-0">
        <h1 className="truncate text-[15.5px] font-bold tracking-[-0.025em] text-[var(--ink)]">{title}</h1>
        <p className="truncate text-[11.5px] text-[var(--muted)]">{subtitle}</p>
      </div>

      <div className="flex shrink-0 items-center gap-2">
        <span className="badge badge-neutral hidden sm:inline-flex">
          <span className="h-1.5 w-1.5 rounded-full bg-[var(--success)]" />
          {t('topbar.localSession')}
        </span>
        {policy ? (
          <span className={`badge hidden sm:inline-flex ${policy.write_enabled ? 'badge-success' : 'badge-accent'}`}>
            {policy.write_enabled ? <ShieldCheck size={11} /> : <ShieldAlert size={11} />}
            {t('topbar.writeGate')} {policy.write_enabled ? t('topbar.writeOn') : t('topbar.writeOff')}
          </span>
        ) : null}

        {hasSession ? (
          <div className="relative" ref={exportRef}>
            <button
              type="button"
              className="btn btn-outline !px-2.5 !py-1.5 !text-[12px]"
              onClick={() => setExportOpen((value) => !value)}
              disabled={exporting}
              aria-haspopup="menu"
              aria-expanded={exportOpen}
              title={t('topbar.export')}
            >
              {exporting ? (
                <RefreshCw size={13} className="animate-spin" />
              ) : (
                <Download size={13} />
              )}
              <span className="hidden md:inline">
                {exporting ? t('topbar.exporting') : t('topbar.export')}
              </span>
              <ChevronDown
                size={12}
                className={`transition-transform ${exportOpen ? 'rotate-180' : ''}`}
              />
            </button>
            {exportOpen ? (
              <div
                role="menu"
                className="panel absolute right-0 top-[calc(100%+6px)] z-30 w-[196px] overflow-hidden p-1 shadow-xl"
              >
                <button
                  type="button"
                  role="menuitem"
                  className="flex w-full items-center gap-2 rounded-[9px] px-2.5 py-2 text-left text-[12px] text-[var(--ink)] transition hover:bg-[var(--panel-2)]"
                  onClick={() => {
                    setExportOpen(false)
                    onExport('markdown')
                  }}
                >
                  <ScrollText size={13} className="text-[var(--primary)]" />
                  {t('topbar.exportMarkdown')}
                </button>
                <button
                  type="button"
                  role="menuitem"
                  className="flex w-full items-center gap-2 rounded-[9px] px-2.5 py-2 text-left text-[12px] text-[var(--ink)] transition hover:bg-[var(--panel-2)]"
                  onClick={() => {
                    setExportOpen(false)
                    onExport('json')
                  }}
                >
                  <FileJson size={13} className="text-[var(--primary)]" />
                  {t('topbar.exportJson')}
                </button>
              </div>
            ) : null}
          </div>
        ) : null}

        <button
          type="button"
          className="icon-btn"
          onClick={onToggleTheme}
          aria-label={t('topbar.themeSwitch', {
            theme: theme === 'dark' ? t('topbar.themeLight') : t('topbar.themeDark'),
          })}
          title={t('topbar.themeSwitch', {
            theme: theme === 'dark' ? t('topbar.themeLight') : t('topbar.themeDark'),
          })}
        >
          {theme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
        </button>
      </div>
    </header>
  )
}
