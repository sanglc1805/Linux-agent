export type View = 'chat' | 'audit' | 'system' | 'settings'
export type Theme = 'dark' | 'light'
export type Language = 'en' | 'vi'
export type ExportFormat = 'markdown' | 'json'

export interface MemoryInfo {
  used: string
  total: string
  available: string
  percent: number
}

export interface DiskInfo {
  filesystem: string
  type: string
  size: string
  used: string
  available: string
  percent: number
  mount: string
}

export interface NginxStatus {
  unit: string
  state: string
  sub_state: string
  active: boolean
  detail: string
}

export interface NginxParameter {
  name: string
  context: string
  value: string
  allowed: string
  pattern: string
  description: string
}

export interface HostSnapshot {
  hostname: string
  os: string
  kernel: string
  python: string
  user: string
  uptime: string
  booted: string
  systemd: string
  load: number[]
  cpu_cores: number
  memory: MemoryInfo | null
  disk: DiskInfo | null
  nginx: NginxStatus
  nginx_parameters: NginxParameter[]
  failed_units: number
  failed_preview: string
  warnings: string[]
  collected_at: string | null
}

export interface PolicySummary {
  write_enabled: boolean
  allowed_units: string[]
  allowed_actions: string[]
  use_sudo: boolean
  policy_file: string
  audit_log: string
  model: string
  provider: string
  max_steps: number
  temperature: number
  approval_timeout_seconds: number
  nginx_parameters: Record<string, { context: string; pattern: string; description: string }>
}

export interface ToolInfo {
  name: string
  description: string
  read_only: boolean
  mutating: boolean
  write_tool: boolean
  requires_approval: boolean
}

export interface SessionSummary {
  id: string
  title: string
  created_at: string
  updated_at: string
  running: boolean
  pinned: boolean
  deleted_at: string | null
  message_count: number
  last_preview: string
  pending_approval: boolean
  llm_available: boolean
  llm_error: string | null
}

export interface AgentEvent {
  seq: number
  type: string
  ts: string
  [key: string]: unknown
}

export interface SessionDetail extends SessionSummary {
  events: AgentEvent[]
  has_older: boolean
  oldest_seq: number | null
  event_count: number
  agent_settings: {
    model: string | null
    max_steps: number | null
    provider?: string | null
  }
}

export interface EventHistoryPage {
  events: AgentEvent[]
  has_older: boolean
  oldest_seq: number | null
  before_seq: number
}

export interface ProviderInfo {
  id: string
  label: string
  models: string[]
  env_var: string
  base_url: string | null
}

export type ApiKeySource = 'keyring' | 'environment' | 'missing'

export interface ApiKeyStatus {
  provider: string
  env_var: string
  source: ApiKeySource
  configured: boolean
  keyring_configured: boolean
  keyring_available: boolean
  keyring_backend: string
  env_configured: boolean
}

export interface SettingsPayload {
  provider: string
  model: string
  approval_timeout_seconds: number
  approval_timeout_range: { min: number; max: number }
  providers: ProviderInfo[]
  api_keys: Record<string, ApiKeyStatus>
  write_confirmation_phrase: string
  write_enabled: boolean
}

export interface SettingsResponse {
  settings: SettingsPayload
  policy: PolicySummary
}

export interface WriteGateResponse {
  ok: true
  policy: PolicySummary
  settings: SettingsPayload
}

export interface BootstrapPayload {
  app: { name: string; version: string; backend: string }
  host: HostSnapshot
  policy: PolicySummary
  tools: ToolInfo[]
  sessions: SessionSummary[]
  settings: SettingsPayload
}

export interface ApprovalRequest {
  approval_id: string
  call_id: string
  tool: string
  description: string
  args: Record<string, unknown>
  preview: string
  expires_at: number
  timeout_seconds: number
}

export interface AuditEntry {
  ts?: string
  event?: string
  tool?: string
  args?: Record<string, unknown>
  ok?: boolean
  allowed?: boolean
  reason?: string
  error?: string
  result?: string
  duration_ms?: number
  user?: string
  pid?: number
  session_id?: string
  approval_id?: string
  [key: string]: unknown
}

export interface AuditResponse {
  entries: AuditEntry[]
  total: number
  path: string
}

export interface StateResponse {
  host: HostSnapshot
  policy: PolicySummary
}

export interface ServerError {
  ok: false
  error: string
}
