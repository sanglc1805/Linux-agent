import type { AgentEvent, ApprovalRequest } from './types'

export type ToolStatus = 'awaiting_approval' | 'running' | 'success' | 'error' | 'denied' | 'cancelled'

export interface UserItem {
  kind: 'user'
  key: string
  seq: number
  ts: string
  content: string
}

export interface AssistantItem {
  kind: 'assistant'
  key: string
  seq: number
  ts: string
  content: string
  step: number
  final: boolean
}

export interface ToolItem {
  kind: 'tool'
  key: string
  seq: number
  ts: string
  callId: string
  tool: string
  args: Record<string, unknown>
  mutating: boolean
  requiresApproval: boolean
  step: number
  status: ToolStatus
  output?: string
  durationMs?: number
  denied?: boolean
  reason?: string
  approvalId?: string
}

export interface ErrorItem {
  kind: 'error'
  key: string
  seq: number
  ts: string
  message: string
}

export interface CancelledItem {
  kind: 'cancelled'
  key: string
  seq: number
  ts: string
  message: string
}

export type ChatItem = UserItem | AssistantItem | ToolItem | ErrorItem | CancelledItem

export interface ChatState {
  items: ChatItem[]
  pendingApproval: ApprovalRequest | null
}

export const emptyChatState: ChatState = { items: [], pendingApproval: null }

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {}
}

function asString(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback
}

function asNumber(value: unknown, fallback = 0): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback
}

function updateTool(
  items: ChatItem[],
  callId: string,
  updater: (item: ToolItem) => ToolItem,
): ChatItem[] {
  let matched = false
  const next = items.map((item) => {
    if (item.kind === 'tool' && item.callId === callId && !matched) {
      matched = true
      return updater(item)
    }
    return item
  })
  return next
}

function cancelActiveTools(items: ChatItem[]): ChatItem[] {
  let changed = false
  const next = items.map((item) => {
    if (
      item.kind === 'tool' &&
      (item.status === 'running' || item.status === 'awaiting_approval')
    ) {
      changed = true
      return { ...item, status: 'cancelled' as ToolStatus }
    }
    return item
  })
  return changed ? next : items
}

export function applyAgentEvent(state: ChatState, event: AgentEvent): ChatState {
  const seq = event.seq
  switch (event.type) {
    case 'user_message':
      return {
        ...state,
        items: [
          ...state.items,
          {
            kind: 'user',
            key: `ev-${seq}`,
            seq,
            ts: event.ts,
            content: asString(event.content),
          },
        ],
      }

    case 'assistant_message':
      return {
        ...state,
        items: [
          ...state.items,
          {
            kind: 'assistant',
            key: `ev-${seq}`,
            seq,
            ts: event.ts,
            content: asString(event.content),
            step: asNumber(event.step, 1),
            final: event.final !== false,
          },
        ],
      }

    case 'tool_started': {
      const callId = asString(event.id) || `call-${seq}`
      const requiresApproval = Boolean(event.requires_approval)
      return {
        ...state,
        items: [
          ...state.items,
          {
            kind: 'tool',
            key: `tool-${callId}-${seq}`,
            seq,
            ts: event.ts,
            callId,
            tool: asString(event.tool, 'unknown_tool'),
            args: asRecord(event.args),
            mutating: Boolean(event.mutating),
            requiresApproval,
            step: asNumber(event.step, 1),
            status: requiresApproval ? 'awaiting_approval' : 'running',
          },
        ],
      }
    }

    case 'approval_requested': {
      const approval: ApprovalRequest = {
        approval_id: asString(event.approval_id),
        call_id: asString(event.call_id),
        tool: asString(event.tool),
        description: asString(event.description),
        args: asRecord(event.args),
        preview: asString(event.preview),
        expires_at: asNumber(event.expires_at, Date.now() + 120_000),
        timeout_seconds: asNumber(event.timeout_seconds, 120),
      }
      const items = approval.call_id
        ? updateTool(state.items, approval.call_id, (item) => ({
            ...item,
            status: 'awaiting_approval',
            approvalId: approval.approval_id,
          }))
        : state.items
      return { items, pendingApproval: approval }
    }

    case 'approval_resolved': {
      const approvalId = asString(event.approval_id)
      const callId = asString(event.call_id)
      const allowed = Boolean(event.allowed)
      const reason = asString(event.reason)
      const cancelled = reason === 'cancelled'
      const pendingApproval =
        state.pendingApproval && state.pendingApproval.approval_id === approvalId
          ? null
          : state.pendingApproval
      const items = callId
        ? updateTool(state.items, callId, (item) => ({
            ...item,
            status: allowed ? 'running' : cancelled ? 'cancelled' : 'denied',
            denied: !allowed && !cancelled,
            reason,
          }))
        : state.items
      return { items, pendingApproval }
    }

    case 'tool_result': {
      const callId = asString(event.id)
      const ok = Boolean(event.ok)
      const denied = Boolean(event.denied)
      const output = asString(event.output)
      const durationMs = asNumber(event.duration_ms)
      const reason = asString(event.reason)
      const status: ToolStatus = ok ? 'success' : denied ? 'denied' : 'error'
      let found = false
      const updated = updateTool(state.items, callId, (item) => {
        found = true
        return {
          ...item,
          status,
          output,
          durationMs,
          denied,
          reason: reason || item.reason,
        }
      })
      if (found) return { ...state, items: updated }
      return {
        ...state,
        items: [
          ...state.items,
          {
            kind: 'tool',
            key: `tool-result-${callId}-${seq}`,
            seq,
            ts: event.ts,
            callId,
            tool: asString(event.tool, 'unknown_tool'),
            args: asRecord(event.args),
            mutating: false,
            requiresApproval: denied,
            step: 1,
            status,
            output,
            durationMs,
            denied,
            reason,
          },
        ],
      }
    }

    case 'turn_cancelled':
      return {
        ...state,
        items: [
          ...cancelActiveTools(state.items),
          {
            kind: 'cancelled',
            key: `ev-${seq}`,
            seq,
            ts: event.ts,
            message: asString(event.message, 'Turn cancelled by user.'),
          },
        ],
        pendingApproval: null,
      }

    case 'turn_finished': {
      if (!event.cancelled && state.pendingApproval === null) return state
      return {
        ...state,
        pendingApproval: event.cancelled ? null : state.pendingApproval,
      }
    }

    case 'error':
      return {
        ...state,
        items: [
          ...state.items,
          {
            kind: 'error',
            key: `ev-${seq}`,
            seq,
            ts: event.ts,
            message: asString(event.message, 'Unknown agent error'),
          },
        ],
      }

    default:
      return state
  }
}

export function reduceEvents(events: AgentEvent[]): ChatState {
  return events.reduce<ChatState>((state, event) => applyAgentEvent(state, event), emptyChatState)
}

/** Prepend older events while preserving the already-rendered timeline state. */
export function prependEvents(state: ChatState, olderEvents: AgentEvent[]): ChatState {
  if (olderEvents.length === 0) return state
  const existing = new Set(state.items.map((item) => item.seq))
  const olderState = reduceEvents(olderEvents)
  const prefix = olderState.items.filter((item) => !existing.has(item.seq))
  if (prefix.length === 0) return state
  return { ...state, items: [...prefix, ...state.items] }
}
