import { useCallback, useEffect, useRef, useState } from 'react'
import { CircleAlert, RefreshCw } from 'lucide-react'
import { ApiError, api } from './api'
import {
  applyAgentEvent,
  emptyChatState,
  prependEvents,
  reduceEvents,
  type ChatState,
} from './chatState'
import { errorMessage } from './errors'
import { LanguageProvider, translate } from './i18n'
import type {
  AgentEvent,
  ExportFormat,
  HostSnapshot,
  Language,
  PolicySummary,
  SessionDetail,
  SessionSummary,
  SettingsPayload,
  Theme,
  ToolInfo,
  View,
} from './types'
import { ApprovalModal } from './components/ApprovalModal'
import { AuditView } from './components/AuditView'
import { BrandMark } from './components/BrandMark'
import { ChatView } from './components/ChatView'
import { HostPanel } from './components/HostPanel'
import { SettingsView } from './components/SettingsView'
import { Sidebar } from './components/Sidebar'
import { SystemView } from './components/SystemView'
import { TopBar } from './components/TopBar'

const THEME_KEY = 'linux-agent-theme'
const LANGUAGE_KEY = 'linux-agent-language'

function initialTheme(): Theme {
  try {
    const stored = window.localStorage.getItem(THEME_KEY)
    if (stored === 'light' || stored === 'dark') return stored
  } catch {
    // ignore storage access errors
  }
  return window.matchMedia?.('(prefers-color-scheme: light)').matches ? 'light' : 'dark'
}

function initialLanguage(): Language {
  try {
    const stored = window.localStorage.getItem(LANGUAGE_KEY)
    if (stored === 'en' || stored === 'vi') return stored
  } catch {
    // ignore storage access errors
  }
  return 'en'
}

function lastSeq(events: AgentEvent[]): number {
  return events.reduce((max, event) => Math.max(max, Number(event.seq) || 0), 0)
}

function summaryFromDetail(detail: SessionDetail): SessionSummary {
  const {
    events: _events,
    agent_settings: _agentSettings,
    has_older: _hasOlder,
    oldest_seq: _oldestSeq,
    event_count: _eventCount,
    ...summary
  } = detail
  return summary
}

export default function App() {
  const [theme, setTheme] = useState<Theme>(initialTheme)
  const [language, setLanguage] = useState<Language>(initialLanguage)
  const [view, setView] = useState<View>('chat')
  const [boot, setBoot] = useState<'loading' | 'ready' | 'error'>('loading')
  const [bootError, setBootError] = useState<string | null>(null)

  const [host, setHost] = useState<HostSnapshot | null>(null)
  const [policy, setPolicy] = useState<PolicySummary | null>(null)
  const [tools, setTools] = useState<ToolInfo[]>([])
  const [settings, setSettings] = useState<SettingsPayload | null>(null)
  const [sessions, setSessions] = useState<SessionSummary[]>([])
  const [activeId, setActiveId] = useState<string | null>(null)
  const [activeSummary, setActiveSummary] = useState<SessionSummary | null>(null)
  const [chat, setChat] = useState<ChatState>(emptyChatState)

  const [hasOlder, setHasOlder] = useState(false)
  const [oldestSeq, setOldestSeq] = useState<number | null>(null)
  const [eventCount, setEventCount] = useState(0)
  const [loadingOlder, setLoadingOlder] = useState(false)
  const [streamEpoch, setStreamEpoch] = useState(0)

  const [query, setQuery] = useState('')
  const [showTrash, setShowTrash] = useState(false)

  const [connected, setConnected] = useState(true)
  const [draft, setDraft] = useState('')
  const [creating, setCreating] = useState(false)
  const [sending, setSending] = useState(false)
  const [loadingSession, setLoadingSession] = useState(false)
  const [refreshingHost, setRefreshingHost] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [approvalBusy, setApprovalBusy] = useState<'approve' | 'deny' | null>(null)
  const [approvalError, setApprovalError] = useState<string | null>(null)
  const [turnBusy, setTurnBusy] = useState<'cancel' | 'retry' | 'regenerate' | null>(null)
  const [toast, setToast] = useState<{ text: string; tone: 'info' | 'error' } | null>(null)

  const cursorRef = useRef(0)
  const refreshTimer = useRef<number | null>(null)
  const toastTimer = useRef<number | null>(null)
  const listRequestRef = useRef(0)
  const loadingOlderRef = useRef(false)
  const queryRef = useRef(query)
  const showTrashRef = useRef(showTrash)
  const activeIdRef = useRef<string | null>(activeId)

  const t = useCallback(
    (key: string, vars?: Record<string, string | number>) => translate(language, key, vars),
    [language],
  )

  const showToast = useCallback((text: string, tone: 'info' | 'error' = 'info') => {
    setToast({ text, tone })
    if (toastTimer.current) window.clearTimeout(toastTimer.current)
    toastTimer.current = window.setTimeout(() => setToast(null), 4200)
  }, [])

  useEffect(() => {
    document.documentElement.dataset.theme = theme
    try {
      window.localStorage.setItem(THEME_KEY, theme)
    } catch {
      // ignore storage errors
    }
  }, [theme])

  useEffect(() => {
    document.documentElement.lang = language
    try {
      window.localStorage.setItem(LANGUAGE_KEY, language)
    } catch {
      // ignore storage errors
    }
  }, [language])

  useEffect(() => {
    activeIdRef.current = activeId
  }, [activeId])

  const refreshSessionsNow = useCallback(async (): Promise<SessionSummary[] | null> => {
    const requestId = ++listRequestRef.current
    try {
      const data = await api.listSessions({
        query: queryRef.current,
        includeDeleted: showTrashRef.current,
      })
      if (requestId === listRequestRef.current) setSessions(data.sessions)
      return data.sessions
    } catch {
      return null
    }
  }, [])

  const scheduleSessionRefresh = useCallback(() => {
    if (refreshTimer.current) window.clearTimeout(refreshTimer.current)
    refreshTimer.current = window.setTimeout(() => {
      void refreshSessionsNow()
    }, 140)
  }, [refreshSessionsNow])

  const applyDetail = useCallback((detail: SessionDetail, resetCursor: boolean) => {
    const events = detail.events ?? []
    const maxSeq = lastSeq(events)
    cursorRef.current = resetCursor ? maxSeq : Math.max(cursorRef.current, maxSeq)
    setChat(reduceEvents(events))
    setHasOlder(Boolean(detail.has_older))
    setOldestSeq(
      detail.oldest_seq ?? (events.length > 0 ? Number(events[0].seq) : null),
    )
    setEventCount(Number(detail.event_count ?? events.length))
    loadingOlderRef.current = false
    setLoadingOlder(false)
    const summary = summaryFromDetail(detail)
    setActiveSummary(summary)
    setSessions((previous) =>
      previous.map((item) => (item.id === summary.id ? summary : item)),
    )
  }, [])

  const bootApp = useCallback(async () => {
    setBoot('loading')
    setBootError(null)
    try {
      const data = await api.getBootstrap()
      setHost(data.host)
      setPolicy(data.policy)
      setTools(data.tools)
      setSettings(data.settings)
      setSessions(data.sessions)

      let detail: SessionDetail
      if (data.sessions.length > 0) {
        detail = (await api.getSession(data.sessions[0].id)).session
      } else {
        detail = (await api.createSession()).session
        setSessions([summaryFromDetail(detail)])
      }
      applyDetail(detail, true)
      setActiveId(detail.id)
      setConnected(true)
      setView('chat')
      setBoot('ready')
    } catch (error) {
      setBoot('error')
      setBootError(errorMessage(error))
    }
  }, [applyDetail])

  useEffect(() => {
    void bootApp()
  }, [bootApp])

  // Debounced search / trash listing for the sidebar.
  useEffect(() => {
    if (boot !== 'ready') return
    const timer = window.setTimeout(
      () => {
        void refreshSessionsNow()
      },
      query.trim() ? 220 : 60,
    )
    return () => window.clearTimeout(timer)
  }, [boot, query, showTrash, refreshSessionsNow])

  // Event stream for the active conversation. Reconnects with the last seq cursor.
  useEffect(() => {
    if (boot !== 'ready' || !activeId) return
    const sessionId = activeId
    const controller = new AbortController()
    let stopped = false
    let retryTimer: number | null = null

    const handleEvent = (event: AgentEvent) => {
      if (stopped) return
      if (event.seq <= cursorRef.current) return
      cursorRef.current = event.seq
      setConnected(true)
      setEventCount((previous) => previous + 1)
      setChat((previous) => applyAgentEvent(previous, event))

      if (event.type === 'user_message') {
        setActiveSummary((previous) =>
          previous && previous.id === sessionId
            ? {
                ...previous,
                running: true,
                title:
                  previous.title === 'New conversation'
                    ? String(event.content ?? '')
                        .replace(/\s+/g, ' ')
                        .trim()
                        .slice(0, 64) || 'New conversation'
                    : previous.title,
              }
            : previous,
        )
        scheduleSessionRefresh()
      } else if (event.type === 'turn_finished') {
        setActiveSummary((previous) =>
          previous && previous.id === sessionId ? { ...previous, running: false } : previous,
        )
        scheduleSessionRefresh()
      } else if (
        event.type === 'turn_cancelled' ||
        event.type === 'assistant_message' ||
        event.type === 'approval_requested' ||
        event.type === 'approval_resolved' ||
        event.type === 'error'
      ) {
        scheduleSessionRefresh()
      }
    }

    const run = async () => {
      while (!stopped) {
        try {
          await api.streamEvents(sessionId, cursorRef.current, handleEvent, controller.signal)
        } catch {
          if (stopped) break
          setConnected(false)
        }
        if (stopped) break
        await new Promise<void>((resolve) => {
          retryTimer = window.setTimeout(resolve, 1400)
        })
        if (stopped) break
        // If the stream ended cleanly on the server side, keep the cursor and reconnect.
      }
    }

    void run()
    return () => {
      stopped = true
      controller.abort()
      if (retryTimer) window.clearTimeout(retryTimer)
    }
  }, [boot, activeId, streamEpoch, scheduleSessionRefresh])

  useEffect(
    () => () => {
      if (refreshTimer.current) window.clearTimeout(refreshTimer.current)
      if (toastTimer.current) window.clearTimeout(toastTimer.current)
    },
    [],
  )

  useEffect(() => {
    if (!chat.pendingApproval) setApprovalError(null)
  }, [chat.pendingApproval])

  // Refresh keyring/settings state whenever the settings view opens.
  useEffect(() => {
    if (boot !== 'ready' || view !== 'settings') return
    let cancelled = false
    void api
      .getSettings()
      .then((data) => {
        if (cancelled) return
        setSettings(data.settings)
        setPolicy(data.policy)
      })
      .catch(() => {
        // keep the last known settings
      })
    return () => {
      cancelled = true
    }
  }, [boot, view])

  const selectSession = useCallback(
    async (id: string, force = false) => {
      if (!force && id === activeId) {
        setView('chat')
        return
      }
      setView('chat')
      setLoadingSession(true)
      try {
        const detail = (await api.getSession(id)).session
        applyDetail(detail, true)
        setActiveId(id)
        setApprovalError(null)
      } catch (error) {
        showToast(errorMessage(error), 'error')
        void refreshSessionsNow()
      } finally {
        setLoadingSession(false)
      }
    },
    [activeId, applyDetail, refreshSessionsNow, showToast],
  )

  const createSession = useCallback(async () => {
    setCreating(true)
    try {
      const detail = (await api.createSession()).session
      const summary = summaryFromDetail(detail)
      queryRef.current = ''
      setQuery('')
      showTrashRef.current = false
      setShowTrash(false)
      setSessions((previous) => [
        summary,
        ...previous.filter((item) => item.id !== summary.id),
      ])
      applyDetail(detail, true)
      setActiveId(detail.id)
      setApprovalError(null)
      setView('chat')
      setDraft('')
      void refreshSessionsNow()
    } catch (error) {
      showToast(errorMessage(error), 'error')
    } finally {
      setCreating(false)
    }
  }, [applyDetail, refreshSessionsNow, showToast])

  const sendMessage = useCallback(
    async (textOverride?: string) => {
      if (!activeId) return
      const text = (textOverride ?? draft).trim()
      if (!text) return
      setSending(true)
      try {
        const response = await api.sendMessage(activeId, text)
        setDraft('')
        const summary = response.session
        setActiveSummary((previous) =>
          previous && previous.id === activeId ? { ...previous, ...summary } : previous,
        )
        setSessions((previous) =>
          previous.map((item) =>
            item.id === activeId ? { ...item, ...summary } : item,
          ),
        )
      } catch (error) {
        showToast(errorMessage(error), 'error')
        scheduleSessionRefresh()
      } finally {
        setSending(false)
      }
    },
    [activeId, draft, scheduleSessionRefresh, showToast],
  )

  const cancelTurn = useCallback(async () => {
    if (!activeId || turnBusy !== null) return
    setTurnBusy('cancel')
    try {
      const result = await api.cancelSession(activeId)
      setActiveSummary((previous) =>
        previous && previous.id === activeId ? { ...previous, ...result.session } : previous,
      )
      setSessions((previous) =>
        previous.map((item) =>
          item.id === activeId ? { ...item, ...result.session } : item,
        ),
      )
      showToast(result.cancelled ? t('toast.cancelled') : t('toast.nothingToStop'))
      scheduleSessionRefresh()
    } catch (error) {
      showToast(errorMessage(error), 'error')
    } finally {
      setTurnBusy(null)
    }
  }, [activeId, turnBusy, scheduleSessionRefresh, showToast, t])

  const restartTurn = useCallback(
    async (kind: 'retry' | 'regenerate') => {
      if (!activeId || turnBusy !== null) return
      const sessionId = activeId
      setTurnBusy(kind)
      try {
        const response =
          kind === 'retry'
            ? await api.retryLast(sessionId)
            : await api.regenerateLast(sessionId)
        const summary = response.session
        setActiveSummary((previous) =>
          previous && previous.id === sessionId ? { ...previous, ...summary } : previous,
        )
        setSessions((previous) =>
          previous.map((item) =>
            item.id === sessionId ? { ...item, ...summary } : item,
          ),
        )
        showToast(t(kind === 'retry' ? 'toast.retrying' : 'toast.regenerating'))
        try {
          const detail = (await api.getSession(sessionId)).session
          if (activeIdRef.current === sessionId) {
            applyDetail(detail, true)
          }
        } catch {
          // The event stream will still deliver the newly written events.
        }
        if (activeIdRef.current === sessionId) {
          setStreamEpoch((value) => value + 1)
          setApprovalError(null)
        }
        scheduleSessionRefresh()
      } catch (error) {
        showToast(errorMessage(error), 'error')
        scheduleSessionRefresh()
      } finally {
        setTurnBusy(null)
      }
    },
    [activeId, applyDetail, scheduleSessionRefresh, showToast, t, turnBusy],
  )

  const loadOlder = useCallback(async () => {
    if (!activeId || !hasOlder || loadingOlderRef.current) return
    const sessionId = activeId
    const before = oldestSeq
    if (!before || before <= 1) {
      setHasOlder(false)
      return
    }
    loadingOlderRef.current = true
    setLoadingOlder(true)
    try {
      const page = await api.getEventHistory(sessionId, before)
      if (activeIdRef.current !== sessionId) return
      if (page.events.length === 0) {
        setHasOlder(false)
        showToast(t('toast.noOlder'))
        return
      }
      setChat((previous) => prependEvents(previous, page.events))
      setHasOlder(Boolean(page.has_older))
      setOldestSeq(page.oldest_seq ?? Number(page.events[0].seq) ?? before)
      showToast(t('toast.loadedOlder', { count: page.events.length }))
    } catch (error) {
      showToast(errorMessage(error), 'error')
    } finally {
      loadingOlderRef.current = false
      setLoadingOlder(false)
    }
  }, [activeId, hasOlder, oldestSeq, showToast, t])

  const refreshHost = useCallback(async () => {
    setRefreshingHost(true)
    try {
      const data = await api.getState(true)
      setHost(data.host)
      setPolicy(data.policy)
      showToast(t('toast.hostRefreshed'))
    } catch (error) {
      showToast(errorMessage(error), 'error')
    } finally {
      setRefreshingHost(false)
    }
  }, [showToast, t])

  const decideApproval = useCallback(
    async (decision: 'approve' | 'deny', always: boolean) => {
      if (!activeId || !chat.pendingApproval) return
      setApprovalBusy(decision)
      setApprovalError(null)
      try {
        await api.decideApproval(
          activeId,
          chat.pendingApproval.approval_id,
          decision,
          always,
        )
      } catch (error) {
        const message = errorMessage(error)
        if (error instanceof ApiError && [404, 409, 410].includes(error.status)) {
          // The request was already resolved or expired: resync from the server.
          try {
            const detail = (await api.getSession(activeId)).session
            applyDetail(detail, false)
          } catch {
            // ignore secondary failure
          }
          showToast(message, 'error')
        } else {
          setApprovalError(message)
        }
      } finally {
        setApprovalBusy(null)
      }
    },
    [activeId, applyDetail, chat.pendingApproval, showToast],
  )

  const updateSessionMeta = useCallback(
    async (id: string, patch: { title?: string; pinned?: boolean }) => {
      const response = await api.updateSession(id, patch)
      const summary = response.session
      setActiveSummary((previous) =>
        previous && previous.id === id ? { ...previous, ...summary } : previous,
      )
      setSessions((previous) =>
        previous.map((item) => (item.id === id ? { ...item, ...summary } : item)),
      )
      return summary
    },
    [],
  )

  const renameSession = useCallback(
    async (id: string, title: string) => {
      try {
        await updateSessionMeta(id, { title })
        showToast(t('toast.sessionRenamed'))
        void refreshSessionsNow()
      } catch (error) {
        showToast(errorMessage(error), 'error')
        void refreshSessionsNow()
      }
    },
    [refreshSessionsNow, showToast, t, updateSessionMeta],
  )

  const togglePin = useCallback(
    async (id: string, pinned: boolean) => {
      try {
        await updateSessionMeta(id, { pinned })
        void refreshSessionsNow()
      } catch (error) {
        showToast(errorMessage(error), 'error')
        void refreshSessionsNow()
      }
    },
    [refreshSessionsNow, showToast, updateSessionMeta],
  )

  const deleteSession = useCallback(
    async (id: string) => {
      try {
        await api.deleteSession(id)
      } catch (error) {
        showToast(errorMessage(error), 'error')
        void refreshSessionsNow()
        return
      }
      showToast(t('toast.sessionMoved'))
      if (id === activeId) {
        setActiveId(null)
        setActiveSummary(null)
        setChat(emptyChatState)
        cursorRef.current = 0
        setHasOlder(false)
        setOldestSeq(null)
        setEventCount(0)
        let fresh: SessionSummary[] | null = null
        try {
          fresh = (await api.listSessions()).sessions
        } catch {
          fresh = null
        }
        if (fresh && fresh.length > 0) {
          await selectSession(fresh[0].id, true)
        } else {
          await createSession()
        }
      }
      void refreshSessionsNow()
    },
    [activeId, createSession, refreshSessionsNow, selectSession, showToast, t],
  )

  const restoreSession = useCallback(
    async (id: string) => {
      try {
        await api.restoreSession(id)
        showToast(t('toast.sessionRestored'))
        void refreshSessionsNow()
      } catch (error) {
        showToast(errorMessage(error), 'error')
        void refreshSessionsNow()
      }
    },
    [refreshSessionsNow, showToast, t],
  )

  const deleteForever = useCallback(
    async (id: string) => {
      try {
        await api.deleteSession(id, true)
        showToast(t('toast.sessionDeleted'))
        void refreshSessionsNow()
      } catch (error) {
        showToast(errorMessage(error), 'error')
        void refreshSessionsNow()
      }
    },
    [refreshSessionsNow, showToast, t],
  )

  const exportActiveSession = useCallback(
    async (format: ExportFormat) => {
      if (!activeId) return
      setExporting(true)
      try {
        const { blob, filename } = await api.exportSession(activeId, format)
        const url = URL.createObjectURL(blob)
        const anchor = document.createElement('a')
        anchor.href = url
        anchor.download = filename
        document.body.appendChild(anchor)
        anchor.click()
        anchor.remove()
        window.setTimeout(() => URL.revokeObjectURL(url), 1000)
        showToast(t('toast.exported', { filename }))
      } catch (error) {
        showToast(errorMessage(error), 'error')
      } finally {
        setExporting(false)
      }
    },
    [activeId, showToast, t],
  )

  const updateSettings = useCallback(
    async (patch: Record<string, unknown>) => {
      const response = await api.updateSettings(patch)
      setSettings(response.settings)
      setPolicy(response.policy)
      void refreshSessionsNow()
      showToast(t('toast.settingsSaved'))
    },
    [refreshSessionsNow, showToast, t],
  )

  const saveApiKey = useCallback(
    async (provider: string, key: string) => {
      const response = await api.saveApiKey(provider, key)
      setSettings(response.settings)
      void refreshSessionsNow()
      showToast(t('toast.keySaved'))
    },
    [refreshSessionsNow, showToast, t],
  )

  const removeApiKey = useCallback(
    async (provider: string) => {
      const response = await api.removeApiKey(provider)
      setSettings(response.settings)
      void refreshSessionsNow()
      showToast(t('toast.keyRemoved'))
    },
    [refreshSessionsNow, showToast, t],
  )

  const setWriteGate = useCallback(
    async (enable: boolean, confirmation: string) => {
      const response = await api.setWriteGate(enable, confirmation)
      setPolicy(response.policy)
      setSettings(response.settings)
      showToast(t(enable ? 'toast.writeEnabled' : 'toast.writeDisabled'))
      scheduleSessionRefresh()
    },
    [scheduleSessionRefresh, showToast, t],
  )

  const handleQueryChange = useCallback((value: string) => {
    queryRef.current = value
    setQuery(value)
  }, [])

  const toggleTrash = useCallback(() => {
    setShowTrash((previous) => {
      const next = !previous
      showTrashRef.current = next
      return next
    })
  }, [])

  const running = Boolean(activeSummary?.running)
  const canRetry = chat.items.some((item) => item.kind === 'user')
  const anyRunning = running || sessions.some((item) => item.running && !item.deleted_at)
  const sidebarSessions = showTrash
    ? sessions.filter((item) => item.deleted_at)
    : sessions.filter((item) => !item.deleted_at)

  if (boot !== 'ready') {
    return (
      <div className="boot-screen flex h-full flex-col items-center justify-center px-6 text-center">
        <BrandMark size={54} />
        <div className="mt-5 text-[21px] font-extrabold tracking-[-0.03em] text-[var(--ink)]">
          Linux Agent
        </div>
        {boot === 'loading' ? (
          <>
            <div className="mt-2 flex items-center gap-2 text-[12.5px] text-[var(--muted)]">
              <RefreshCw size={13} className="animate-spin" />
              {t('boot.starting')}
            </div>
            <div className="mt-1.5 text-[11px] text-[var(--faint)]">{t('boot.connecting')}</div>
          </>
        ) : (
          <div className="mt-5 w-full max-w-[460px]">
            <div className="panel flex items-start gap-2.5 p-4 text-left text-[12.5px] leading-relaxed text-[var(--ink)]">
              <CircleAlert size={16} className="mt-0.5 shrink-0 text-[var(--danger)]" />
              <div>
                <div className="font-semibold">{t('boot.errorTitle')}</div>
                <div className="mt-1 break-words text-[var(--muted)]">{bootError}</div>
              </div>
            </div>
            <button type="button" className="btn btn-primary mt-4" onClick={() => void bootApp()}>
              <RefreshCw size={14} />
              {t('boot.retry')}
            </button>
          </div>
        )}
      </div>
    )
  }

  return (
    <LanguageProvider language={language}>
      <div className="app-shell flex h-full min-h-0">
        <Sidebar
          view={view}
          onView={setView}
          sessions={sidebarSessions}
          activeId={activeId}
          onSelect={(id) => void selectSession(id)}
          onNew={() => void createSession()}
          creating={creating}
          host={host}
          policy={policy}
          connected={connected}
          query={query}
          onQueryChange={handleQueryChange}
          showTrash={showTrash}
          onToggleTrash={toggleTrash}
          onRename={(id, title) => void renameSession(id, title)}
          onTogglePin={(id, pinned) => void togglePin(id, pinned)}
          onDelete={(id) => void deleteSession(id)}
          onRestore={(id) => void restoreSession(id)}
          onDeleteForever={(id) => void deleteForever(id)}
        />

        <div className="flex min-w-0 flex-1 flex-col">
          <TopBar
            view={view}
            session={activeId ? activeSummary : null}
            host={host}
            policy={policy}
            theme={theme}
            onToggleTheme={() => setTheme((value) => (value === 'dark' ? 'light' : 'dark'))}
            onExport={(format) => void exportActiveSession(format)}
            exporting={exporting}
            hasSession={Boolean(activeId)}
          />

          <div className="relative flex min-h-0 flex-1">
            {view === 'chat' ? (
              <>
                <ChatView
                  sessionId={activeId}
                  items={chat.items}
                  running={running}
                  sending={sending}
                  hasSession={Boolean(activeId)}
                  host={host}
                  policy={policy}
                  llmError={activeSummary?.llm_error ?? null}
                  creating={creating}
                  draft={draft}
                  onDraftChange={setDraft}
                  onSend={(text) => void sendMessage(text)}
                  onCreate={() => void createSession()}
                  hasOlder={hasOlder}
                  loadingOlder={loadingOlder}
                  eventCount={eventCount}
                  onLoadOlder={() => void loadOlder()}
                  turnBusy={turnBusy}
                  canRetry={canRetry}
                  onCancel={() => void cancelTurn()}
                  onRetry={() => void restartTurn('retry')}
                  onRegenerate={() => void restartTurn('regenerate')}
                />
                <HostPanel
                  host={host}
                  policy={policy}
                  onRefresh={() => void refreshHost()}
                  refreshing={refreshingHost}
                />
              </>
            ) : null}

            {view === 'audit' ? <AuditView /> : null}

            {view === 'system' ? (
              <SystemView
                host={host}
                policy={policy}
                tools={tools}
                refreshing={refreshingHost}
                onRefresh={() => void refreshHost()}
              />
            ) : null}

            {view === 'settings' ? (
              <SettingsView
                settings={settings}
                policy={policy}
                theme={theme}
                language={language}
                anyRunning={anyRunning}
                onThemeChange={(next) => setTheme(next)}
                onLanguageChange={(next) => setLanguage(next)}
                onUpdateSettings={updateSettings}
                onSaveApiKey={saveApiKey}
                onRemoveApiKey={removeApiKey}
                onSetWriteGate={setWriteGate}
              />
            ) : null}

            {view === 'chat' && loadingSession ? (
              <div className="absolute inset-0 z-20 flex items-center justify-center bg-[color-mix(in_srgb,var(--canvas)_55%,transparent)] backdrop-blur-[2px]">
                <div className="panel flex items-center gap-2.5 px-4 py-3 text-[12.5px] text-[var(--muted)]">
                  <RefreshCw size={14} className="animate-spin text-[var(--primary)]" />
                  {t('chat.loading')}
                </div>
              </div>
            ) : null}
          </div>
        </div>

        {chat.pendingApproval ? (
          <ApprovalModal
            request={chat.pendingApproval}
            busy={approvalBusy}
            error={approvalError}
            onDecide={(decision, always) => void decideApproval(decision, always)}
            onCancel={() => void cancelTurn()}
            cancelling={turnBusy === 'cancel'}
          />
        ) : null}

        {toast ? (
          <div
            className={`toast fixed bottom-5 left-1/2 z-[60] flex max-w-[min(520px,90vw)] -translate-x-1/2 items-start gap-2.5 rounded-[12px] px-4 py-3 text-[12.5px] ${
              toast.tone === 'error' ? 'text-[var(--danger)]' : 'text-[var(--ink)]'
            }`}
            role="status"
          >
            {toast.tone === 'error' ? <CircleAlert size={14} className="mt-0.5 shrink-0" /> : null}
            <span className="min-w-0 break-words">{toast.text}</span>
          </div>
        ) : null}
      </div>
    </LanguageProvider>
  )
}
