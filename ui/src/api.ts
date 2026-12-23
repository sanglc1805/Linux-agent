import type {
  AuditResponse,
  BootstrapPayload,
  EventHistoryPage,
  ExportFormat,
  SessionDetail,
  SessionSummary,
  SettingsPayload,
  SettingsResponse,
  StateResponse,
  WriteGateResponse,
  AgentEvent,
} from './types'

export class ApiError extends Error {
  status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

function readLaunchToken(): string {
  const hash = new URLSearchParams(window.location.hash.replace(/^#/, ''))
  const query = new URLSearchParams(window.location.search)
  const fromUrl = hash.get('token') ?? query.get('token')
  if (fromUrl) {
    // Keep the one-time launch token in memory only, never in history or storage.
    window.history.replaceState(null, '', window.location.pathname)
    return fromUrl
  }
  return import.meta.env.VITE_UI_TOKEN ?? ''
}

export const uiToken = readLaunchToken()

function headers(extra?: HeadersInit): Headers {
  const result = new Headers(extra)
  if (uiToken) result.set('X-UI-Token', uiToken)
  return result
}

async function errorFromResponse(response: Response): Promise<ApiError> {
  let message = `Request failed with HTTP ${response.status}`
  try {
    const text = await response.text()
    if (text) {
      const payload = JSON.parse(text) as { error?: unknown }
      if (payload && typeof payload.error === 'string') message = payload.error
    }
  } catch {
    // keep the generic HTTP message
  }
  return new ApiError(response.status, message)
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const requestHeaders = headers(init.headers)
  if (init.body !== undefined) requestHeaders.set('Content-Type', 'application/json')
  let response: Response
  try {
    response = await fetch(path, { ...init, headers: requestHeaders })
  } catch (error) {
    throw new ApiError(0, `Backend is unreachable: ${error instanceof Error ? error.message : String(error)}`)
  }
  let payload: unknown = null
  const text = await response.text()
  if (text) {
    try {
      payload = JSON.parse(text)
    } catch {
      payload = null
    }
  }
  if (!response.ok) {
    const message =
      payload && typeof payload === 'object' && 'error' in payload && typeof payload.error === 'string'
        ? payload.error
        : `Request failed with HTTP ${response.status}`
    throw new ApiError(response.status, message)
  }
  return payload as T
}

function jsonBody(value: unknown): string {
  return JSON.stringify(value)
}

export const api = {
  tokenPresent: Boolean(uiToken),

  getBootstrap(): Promise<BootstrapPayload> {
    return request<BootstrapPayload>('/api/bootstrap')
  },

  getState(refresh = false): Promise<StateResponse> {
    return request<StateResponse>(`/api/state${refresh ? '?refresh=1' : ''}`)
  },

  listSessions(options: { query?: string; includeDeleted?: boolean } = {}): Promise<{ sessions: SessionSummary[] }> {
    const params = new URLSearchParams()
    const query = options.query?.trim()
    if (query) params.set('q', query)
    if (options.includeDeleted) params.set('include_deleted', '1')
    const suffix = params.toString()
    return request<{ sessions: SessionSummary[] }>(`/api/sessions${suffix ? `?${suffix}` : ''}`)
  },

  createSession(): Promise<{ ok: true; session: SessionDetail }> {
    return request<{ ok: true; session: SessionDetail }>('/api/sessions', { method: 'POST' })
  },

  getSession(id: string): Promise<{ session: SessionDetail }> {
    return request<{ session: SessionDetail }>(`/api/sessions/${encodeURIComponent(id)}`)
  },

  updateSession(
    id: string,
    patch: { title?: string; pinned?: boolean },
  ): Promise<{ ok: true; session: SessionSummary }> {
    return request<{ ok: true; session: SessionSummary }>(`/api/sessions/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: jsonBody(patch),
    })
  },

  restoreSession(id: string): Promise<{ ok: true; session: SessionSummary }> {
    return request<{ ok: true; session: SessionSummary }>(
      `/api/sessions/${encodeURIComponent(id)}/restore`,
      { method: 'POST' },
    )
  },

  deleteSession(id: string, hard = false): Promise<{ ok: true }> {
    return request<{ ok: true }>(`/api/sessions/${encodeURIComponent(id)}${hard ? '?hard=1' : ''}`, {
      method: 'DELETE',
    })
  },

  getEventHistory(id: string, before: number, limit = 150): Promise<EventHistoryPage> {
    const params = new URLSearchParams({ before: String(before), limit: String(limit) })
    return request<EventHistoryPage>(
      `/api/sessions/${encodeURIComponent(id)}/events/history?${params.toString()}`,
    )
  },

  sendMessage(id: string, content: string): Promise<{ ok: true; session: SessionSummary }> {
    return request<{ ok: true; session: SessionSummary }>(
      `/api/sessions/${encodeURIComponent(id)}/messages`,
      { method: 'POST', body: jsonBody({ content }) },
    )
  },

  cancelSession(id: string): Promise<{ ok: true; cancelled: boolean; session: SessionSummary }> {
    return request<{ ok: true; cancelled: boolean; session: SessionSummary }>(
      `/api/sessions/${encodeURIComponent(id)}/cancel`,
      { method: 'POST' },
    )
  },

  retryLast(id: string): Promise<{ ok: true; session: SessionSummary }> {
    return request<{ ok: true; session: SessionSummary }>(
      `/api/sessions/${encodeURIComponent(id)}/retry`,
      { method: 'POST' },
    )
  },

  regenerateLast(id: string): Promise<{ ok: true; session: SessionSummary }> {
    return request<{ ok: true; session: SessionSummary }>(
      `/api/sessions/${encodeURIComponent(id)}/regenerate`,
      { method: 'POST' },
    )
  },

  async exportSession(id: string, format: ExportFormat): Promise<{ blob: Blob; filename: string }> {
    let response: Response
    try {
      response = await fetch(
        `/api/sessions/${encodeURIComponent(id)}/export?format=${encodeURIComponent(format)}`,
        { headers: headers() },
      )
    } catch (error) {
      throw new ApiError(0, `Backend is unreachable: ${error instanceof Error ? error.message : String(error)}`)
    }
    if (!response.ok) throw await errorFromResponse(response)
    const disposition = response.headers.get('content-disposition') ?? ''
    const match = /filename="?([^";]+)"?/i.exec(disposition)
    const fallback = `linux-agent-session.${format === 'json' ? 'json' : 'md'}`
    return { blob: await response.blob(), filename: match ? match[1].trim() : fallback }
  },

  decideApproval(
    sessionId: string,
    approvalId: string,
    decision: 'approve' | 'deny',
    always = false,
  ): Promise<{ ok: true; approval_id: string; allowed: boolean; always: boolean; reason: string }> {
    return request(`/api/sessions/${encodeURIComponent(sessionId)}/approval`, {
      method: 'POST',
      body: jsonBody({ approval_id: approvalId, decision, always }),
    })
  },

  getSettings(): Promise<SettingsResponse> {
    return request<SettingsResponse>('/api/settings')
  },

  updateSettings(patch: Record<string, unknown>): Promise<SettingsResponse & { ok: true }> {
    return request<SettingsResponse & { ok: true }>('/api/settings', {
      method: 'PATCH',
      body: jsonBody(patch),
    })
  },

  saveApiKey(provider: string, apiKey: string): Promise<{ ok: true; settings: SettingsPayload }> {
    return request<{ ok: true; settings: SettingsPayload }>('/api/settings/api-key', {
      method: 'POST',
      body: jsonBody({ provider, api_key: apiKey }),
    })
  },

  removeApiKey(provider: string): Promise<{ ok: true; settings: SettingsPayload }> {
    return request<{ ok: true; settings: SettingsPayload }>(
      `/api/settings/api-key?provider=${encodeURIComponent(provider)}`,
      { method: 'DELETE' },
    )
  },

  setWriteGate(enable: boolean, confirmation = ''): Promise<WriteGateResponse> {
    return request<WriteGateResponse>('/api/settings/write-gate', {
      method: 'POST',
      body: jsonBody({ enable, confirmation }),
    })
  },

  getAudit(limit = 500): Promise<AuditResponse> {
    return request<AuditResponse>(`/api/audit?limit=${limit}`)
  },

  getAuditFiltered(params: Record<string, string>): Promise<AuditResponse> {
    const search = new URLSearchParams(params)
    return request<AuditResponse>(`/api/audit?${search.toString()}`)
  },

  async streamEvents(
    sessionId: string,
    after: number,
    onEvent: (event: AgentEvent) => void,
    signal: AbortSignal,
  ): Promise<void> {
    let response: Response
    try {
      response = await fetch(
        `/api/sessions/${encodeURIComponent(sessionId)}/events?after=${after}`,
        {
          headers: headers({ Accept: 'text/event-stream' }),
          signal,
          cache: 'no-store',
        },
      )
    } catch (error) {
      if (signal.aborted) return
      throw new ApiError(0, `Event stream failed: ${error instanceof Error ? error.message : String(error)}`)
    }
    if (!response.ok || !response.body) {
      if (response.status === 404) return
      throw new ApiError(response.status, `Event stream failed with HTTP ${response.status}`)
    }
    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    while (!signal.aborted) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let boundary = buffer.indexOf('\n\n')
      while (boundary !== -1) {
        const block = buffer.slice(0, boundary)
        buffer = buffer.slice(boundary + 2)
        const dataLines = block
          .split('\n')
          .filter((line) => line.startsWith('data:'))
          .map((line) => line.slice(5).trimStart())
        if (dataLines.length > 0) {
          try {
            const parsed = JSON.parse(dataLines.join('\n')) as AgentEvent
            if (parsed && typeof parsed.seq === 'number' && typeof parsed.type === 'string') {
              onEvent(parsed)
            }
          } catch {
            // Ignore malformed frames; the next reconnect will resync from the cursor.
          }
        }
        boundary = buffer.indexOf('\n\n')
      }
    }
  },
}
