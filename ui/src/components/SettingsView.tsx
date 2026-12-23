import { useEffect, useState, type ReactNode } from 'react'
import {
  CheckCircle2,
  CircleAlert,
  Clock3,
  Eye,
  EyeOff,
  Globe,
  KeyRound,
  LoaderCircle,
  Moon,
  Palette,
  Save,
  Server,
  Settings as SettingsIcon,
  ShieldAlert,
  ShieldCheck,
  Sun,
  Trash2,
} from 'lucide-react'
import type {
  Language,
  PolicySummary,
  SettingsPayload,
  Theme,
} from '../types'
import { errorMessage } from '../errors'
import { prettyJson } from '../format'
import { LANGUAGES, useT } from '../i18n'

interface SettingsViewProps {
  settings: SettingsPayload | null
  policy: PolicySummary | null
  theme: Theme
  language: Language
  anyRunning: boolean
  onThemeChange: (theme: Theme) => void
  onLanguageChange: (language: Language) => void
  onUpdateSettings: (patch: Record<string, unknown>) => Promise<void>
  onSaveApiKey: (provider: string, key: string) => Promise<void>
  onRemoveApiKey: (provider: string) => Promise<void>
  onSetWriteGate: (enable: boolean, confirmation: string) => Promise<void>
}

function SectionCard({
  icon: Icon,
  title,
  subtitle,
  children,
  tone = 'primary',
}: {
  icon: typeof SettingsIcon
  title: string
  subtitle: string
  children: ReactNode
  tone?: 'primary' | 'accent'
}) {
  return (
    <div className="panel p-5">
      <div className="flex items-start gap-3">
        <span
          className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-[11px] border ${
            tone === 'accent'
              ? 'border-[color-mix(in_srgb,var(--accent)_34%,transparent)] bg-[var(--accent-soft)] text-[var(--accent)]'
              : 'border-[var(--line)] bg-[var(--panel-2)] text-[var(--primary)]'
          }`}
        >
          <Icon size={17} />
        </span>
        <div className="min-w-0">
          <h3 className="text-[13.5px] font-bold tracking-[-0.015em] text-[var(--ink)]">{title}</h3>
          <p className="mt-0.5 text-[11.5px] leading-relaxed text-[var(--muted)]">{subtitle}</p>
        </div>
      </div>
      <div className="mt-4">{children}</div>
    </div>
  )
}

function FieldLabel({ children }: { children: ReactNode }) {
  return (
    <div className="mb-1.5 text-[10.5px] font-semibold uppercase tracking-[0.11em] text-[var(--faint)]">
      {children}
    </div>
  )
}

function InlineError({ message }: { message: string }) {
  return (
    <div className="mt-3 flex items-start gap-2 rounded-[10px] border border-[color-mix(in_srgb,var(--danger)_35%,transparent)] bg-[var(--danger-soft)] px-3 py-2 text-[11.5px] leading-relaxed text-[var(--danger)]">
      <CircleAlert size={13} className="mt-0.5 shrink-0" />
      <span className="min-w-0 break-words">{message}</span>
    </div>
  )
}

function PolicyRow({
  label,
  value,
  mono = false,
  badge,
}: {
  label: string
  value: string
  mono?: boolean
  badge?: ReactNode
}) {
  return (
    <div className="panel-inset flex items-start justify-between gap-3 p-3">
      <span className="shrink-0 text-[11px] text-[var(--muted)]">{label}</span>
      {badge ?? (
        <span
          className={`min-w-0 truncate text-right text-[11.5px] text-[var(--ink)] ${mono ? 'mono text-[11px]' : 'font-medium'}`}
          title={value}
        >
          {value}
        </span>
      )}
    </div>
  )
}

const TIMEOUT_PRESETS = [30, 60, 120, 300]

export function SettingsView({
  settings,
  policy,
  theme,
  language,
  anyRunning,
  onThemeChange,
  onLanguageChange,
  onUpdateSettings,
  onSaveApiKey,
  onRemoveApiKey,
  onSetWriteGate,
}: SettingsViewProps) {
  const t = useT()

  const [modelBusy, setModelBusy] = useState(false)
  const [modelError, setModelError] = useState<string | null>(null)

  const [timeoutValue, setTimeoutValue] = useState('')
  const [timeoutBusy, setTimeoutBusy] = useState(false)
  const [timeoutError, setTimeoutError] = useState<string | null>(null)

  const [keyDrafts, setKeyDrafts] = useState<Record<string, string>>({})
  const [visibleKeys, setVisibleKeys] = useState<Record<string, boolean>>({})
  const [keyBusy, setKeyBusy] = useState<string | null>(null)
  const [keyErrors, setKeyErrors] = useState<Record<string, string>>({})

  const [writePhrase, setWritePhrase] = useState('')
  const [writeBusy, setWriteBusy] = useState(false)
  const [writeError, setWriteError] = useState<string | null>(null)

  useEffect(() => {
    if (settings) setTimeoutValue(String(settings.approval_timeout_seconds))
  }, [settings?.approval_timeout_seconds])

  if (!settings) {
    return (
      <section className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-[1180px] px-6 py-6">
          <div className="panel flex items-center gap-2.5 p-5 text-[12.5px] text-[var(--muted)]">
            <LoaderCircle size={14} className="animate-spin text-[var(--primary)]" />
            {t('settings.loading')}
          </div>
        </div>
      </section>
    )
  }

  const providerInfo = settings.providers.find((item) => item.id === settings.provider)
  const activeKeyStatus = settings.api_keys[settings.provider]
  const range = settings.approval_timeout_range
  const writeEnabled = policy?.write_enabled ?? settings.write_enabled

  const updateProvider = async (providerId: string) => {
    if (providerId === settings.provider) return
    setModelBusy(true)
    setModelError(null)
    try {
      await onUpdateSettings({ provider: providerId })
    } catch (error) {
      setModelError(errorMessage(error))
    } finally {
      setModelBusy(false)
    }
  }

  const updateModel = async (model: string) => {
    if (model === settings.model) return
    setModelBusy(true)
    setModelError(null)
    try {
      await onUpdateSettings({ model })
    } catch (error) {
      setModelError(errorMessage(error))
    } finally {
      setModelBusy(false)
    }
  }

  const saveTimeout = async () => {
    const value = Number(timeoutValue)
    if (
      !timeoutValue.trim() ||
      !Number.isFinite(value) ||
      value < range.min ||
      value > range.max
    ) {
      setTimeoutError(t('settings.timeout.invalid', { min: range.min, max: range.max }))
      return
    }
    setTimeoutBusy(true)
    setTimeoutError(null)
    try {
      await onUpdateSettings({ approval_timeout_seconds: value })
    } catch (error) {
      setTimeoutError(errorMessage(error))
    } finally {
      setTimeoutBusy(false)
    }
  }

  const saveApiKey = async (providerId: string) => {
    const draft = (keyDrafts[providerId] ?? '').trim()
    if (!draft) return
    setKeyBusy(`${providerId}:save`)
    setKeyErrors((previous) => ({ ...previous, [providerId]: '' }))
    try {
      await onSaveApiKey(providerId, draft)
      setKeyDrafts((previous) => ({ ...previous, [providerId]: '' }))
      setVisibleKeys((previous) => ({ ...previous, [providerId]: false }))
    } catch (error) {
      setKeyErrors((previous) => ({ ...previous, [providerId]: errorMessage(error) }))
    } finally {
      setKeyBusy(null)
    }
  }

  const removeApiKey = async (providerId: string) => {
    setKeyBusy(`${providerId}:remove`)
    setKeyErrors((previous) => ({ ...previous, [providerId]: '' }))
    try {
      await onRemoveApiKey(providerId)
    } catch (error) {
      setKeyErrors((previous) => ({ ...previous, [providerId]: errorMessage(error) }))
    } finally {
      setKeyBusy(null)
    }
  }

  const enableWrite = async () => {
    setWriteBusy(true)
    setWriteError(null)
    try {
      await onSetWriteGate(true, writePhrase)
      setWritePhrase('')
    } catch (error) {
      setWriteError(errorMessage(error))
    } finally {
      setWriteBusy(false)
    }
  }

  const disableWrite = async () => {
    setWriteBusy(true)
    setWriteError(null)
    try {
      await onSetWriteGate(false, '')
    } catch (error) {
      setWriteError(errorMessage(error))
    } finally {
      setWriteBusy(false)
    }
  }

  return (
    <section className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto w-full max-w-[1180px] space-y-4 px-6 py-6">
        <div className="panel relative overflow-hidden p-5">
          <div
            className="pointer-events-none absolute inset-0 opacity-70"
            style={{
              background:
                'radial-gradient(520px 220px at 100% 0%, var(--primary-soft), transparent 70%), radial-gradient(360px 200px at 0% 100%, var(--accent-soft), transparent 70%)',
            }}
          />
          <div className="relative flex flex-wrap items-start justify-between gap-4">
            <div className="flex min-w-0 items-start gap-3.5">
              <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-[13px] border border-[var(--line-strong)] bg-[var(--panel-2)] text-[var(--primary)]">
                <SettingsIcon size={20} />
              </span>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-[19px] font-extrabold tracking-[-0.03em] text-[var(--ink)]">
                    {t('settings.title')}
                  </h2>
                  <span className="badge badge-neutral">
                    {settings.provider} · {settings.model}
                  </span>
                  <span className={`badge ${writeEnabled ? 'badge-success' : 'badge-accent'}`}>
                    {writeEnabled ? <ShieldCheck size={11} /> : <ShieldAlert size={11} />}
                    {t('topbar.writeGate')} {writeEnabled ? t('topbar.writeOn') : t('topbar.writeOff')}
                  </span>
                </div>
                <p className="mt-1 max-w-[720px] text-[12px] leading-relaxed text-[var(--muted)]">
                  {t('settings.subtitle')}
                </p>
              </div>
            </div>
          </div>
        </div>

        <div className="grid gap-4 xl:grid-cols-2">
          <SectionCard
            icon={Server}
            title={t('settings.model.title')}
            subtitle={t('settings.model.subtitle')}
          >
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <FieldLabel>{t('settings.model.provider')}</FieldLabel>
                <select
                  className="input"
                  value={settings.provider}
                  onChange={(event) => void updateProvider(event.target.value)}
                  disabled={modelBusy}
                  aria-label={t('settings.model.provider')}
                >
                  {settings.providers.map((provider) => (
                    <option key={provider.id} value={provider.id}>
                      {provider.label}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <FieldLabel>{t('settings.model.model')}</FieldLabel>
                <select
                  className="input"
                  value={settings.model}
                  onChange={(event) => void updateModel(event.target.value)}
                  disabled={modelBusy}
                  aria-label={t('settings.model.model')}
                >
                  {(providerInfo?.models ?? [settings.model]).map((model) => (
                    <option key={model} value={model}>
                      {model}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="panel-inset mt-3 space-y-2 p-3 text-[11.5px]">
              <div className="flex items-center justify-between gap-3">
                <span className="text-[var(--muted)]">{t('settings.model.effective')}</span>
                <span className="mono flex items-center gap-2 text-right text-[var(--ink)]">
                  {modelBusy ? <LoaderCircle size={12} className="animate-spin text-[var(--primary)]" /> : null}
                  {settings.provider}/{settings.model}
                </span>
              </div>
              {providerInfo?.base_url ? (
                <div className="flex items-start justify-between gap-3">
                  <span className="text-[var(--muted)]">{t('settings.model.baseUrl')}</span>
                  <span className="mono min-w-0 truncate text-right text-[10.5px] text-[var(--faint)]">
                    {providerInfo.base_url}
                  </span>
                </div>
              ) : null}
            </div>

            {activeKeyStatus && !activeKeyStatus.configured ? (
              <div className="mt-3 flex items-start gap-2 rounded-[10px] border border-[color-mix(in_srgb,var(--accent)_30%,var(--line))] bg-[var(--accent-soft)] px-3 py-2 text-[11.5px] leading-relaxed text-[var(--accent)]">
                <CircleAlert size={13} className="mt-0.5 shrink-0" />
                <span>
                  {t('settings.model.keyMissing')}{' '}
                  {t('settings.model.keyMissingDetail', { env: providerInfo?.env_var ?? '' })}
                </span>
              </div>
            ) : null}
            {modelError ? <InlineError message={modelError} /> : null}
          </SectionCard>

          <SectionCard
            icon={Clock3}
            title={t('settings.timeout.title')}
            subtitle={t('settings.timeout.subtitle')}
          >
            <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
              <div className="min-w-0 flex-1">
                <FieldLabel>{t('settings.timeout.label')}</FieldLabel>
                <input
                  type="number"
                  className="input"
                  min={range.min}
                  max={range.max}
                  step={1}
                  value={timeoutValue}
                  onChange={(event) => setTimeoutValue(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter') {
                      event.preventDefault()
                      void saveTimeout()
                    }
                  }}
                  disabled={timeoutBusy}
                  aria-label={t('settings.timeout.label')}
                />
              </div>
              <button
                type="button"
                className="btn btn-primary h-[38px] shrink-0"
                onClick={() => void saveTimeout()}
                disabled={timeoutBusy}
              >
                {timeoutBusy ? <LoaderCircle size={14} className="animate-spin" /> : <Save size={14} />}
                {timeoutBusy ? t('settings.saving') : t('settings.timeout.save')}
              </button>
            </div>
            <div className="mt-2 text-[11px] text-[var(--faint)]">
              {t('settings.timeout.range', { min: range.min, max: range.max })}
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-1.5">
              <span className="mr-1 text-[10.5px] font-semibold uppercase tracking-[0.1em] text-[var(--faint)]">
                {t('settings.timeout.presets')}
              </span>
              {TIMEOUT_PRESETS.map((preset) => (
                <button
                  key={preset}
                  type="button"
                  className={`rounded-[8px] border px-2.5 py-1 text-[11.5px] font-medium transition ${
                    Number(timeoutValue) === preset
                      ? 'border-[var(--primary)] bg-[var(--primary-soft)] text-[var(--primary)]'
                      : 'border-[var(--line)] bg-[var(--panel-2)] text-[var(--muted)] hover:text-[var(--ink)]'
                  }`}
                  onClick={() => setTimeoutValue(String(preset))}
                  disabled={timeoutBusy}
                >
                  {preset}s
                </button>
              ))}
            </div>
            {timeoutError ? <InlineError message={timeoutError} /> : null}
          </SectionCard>
        </div>

        <SectionCard
          icon={KeyRound}
          title={t('settings.keys.title')}
          subtitle={t('settings.keys.subtitle')}
        >
          <div className="grid gap-3 lg:grid-cols-2">
            {settings.providers.map((provider) => {
              const status = settings.api_keys[provider.id]
              if (!status) return null
              const sourceLabel =
                status.source === 'keyring'
                  ? t('settings.keys.sourceKeyring')
                  : status.source === 'environment'
                    ? t('settings.keys.sourceEnv')
                    : t('settings.keys.sourceMissing')
              const sourceBadge =
                status.source === 'keyring'
                  ? 'badge-success'
                  : status.source === 'environment'
                    ? 'badge-primary'
                    : 'badge-accent'
              const draft = keyDrafts[provider.id] ?? ''
              const busySave = keyBusy === `${provider.id}:save`
              const busyRemove = keyBusy === `${provider.id}:remove`
              const busy = busySave || busyRemove
              return (
                <div key={provider.id} className="panel-inset p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[13px] font-bold text-[var(--ink)]">{provider.label}</span>
                      {provider.id === settings.provider ? (
                        <span className="badge badge-primary">{t('settings.model.effective')}</span>
                      ) : null}
                    </div>
                    <span className={`badge ${sourceBadge}`}>{sourceLabel}</span>
                  </div>

                  <div className="mt-3 grid gap-1.5 text-[11px]">
                    <div className="flex items-start justify-between gap-3">
                      <span className="text-[var(--muted)]">{t('settings.keys.envVar')}</span>
                      <span className="mono text-[10.5px] text-[var(--ink)]">{status.env_var}</span>
                    </div>
                    <div className="flex items-start justify-between gap-3">
                      <span className="text-[var(--muted)]">{t('settings.keys.backend')}</span>
                      <span className="flex items-center gap-1.5 text-right text-[10.5px] text-[var(--ink)]">
                        {status.keyring_available ? (
                          <>
                            <span className="mono">{status.keyring_backend}</span>
                            <span className="badge !px-1.5 !py-0 !text-[9px] badge-success">
                              {t('settings.keys.available')}
                            </span>
                          </>
                        ) : (
                          <span className="badge !px-1.5 !py-0 !text-[9px] badge-neutral">
                            {t('settings.keys.unavailable')}
                          </span>
                        )}
                      </span>
                    </div>
                  </div>

                  {!status.keyring_available ? (
                    <div className="mt-3 flex items-start gap-2 rounded-[10px] border border-[color-mix(in_srgb,var(--accent)_30%,var(--line))] bg-[var(--accent-soft)] px-3 py-2 text-[11px] leading-relaxed text-[var(--accent)]">
                      <CircleAlert size={12} className="mt-0.5 shrink-0" />
                      <span>{t('settings.keys.noBackend')}</span>
                    </div>
                  ) : null}

                  {status.env_configured && status.source === 'environment' && status.keyring_available ? (
                    <div className="mt-3 text-[11px] leading-relaxed text-[var(--faint)]">
                      {t('settings.keys.envFallback')}
                    </div>
                  ) : null}

                  <div className="mt-3">
                    <FieldLabel>
                      {t('settings.keys.inputLabel', { provider: provider.label })}
                    </FieldLabel>
                    <div className="flex items-center gap-2">
                      <div className="relative min-w-0 flex-1">
                        <input
                          type={visibleKeys[provider.id] ? 'text' : 'password'}
                          className="input !pr-8 !text-[12px]"
                          value={draft}
                          onChange={(event) =>
                            setKeyDrafts((previous) => ({
                              ...previous,
                              [provider.id]: event.target.value,
                            }))
                          }
                          onKeyDown={(event) => {
                            if (event.key === 'Enter' && draft.trim() && !busy) {
                              event.preventDefault()
                              void saveApiKey(provider.id)
                            }
                          }}
                          placeholder={t('settings.keys.placeholder')}
                          disabled={!status.keyring_available || busy}
                          autoComplete="off"
                          spellCheck={false}
                          aria-label={t('settings.keys.inputLabel', { provider: provider.label })}
                        />
                        <button
                          type="button"
                          className="absolute right-1.5 top-1/2 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-md text-[var(--faint)] transition hover:bg-[var(--panel-3)] hover:text-[var(--ink)] disabled:opacity-40"
                          onClick={() =>
                            setVisibleKeys((previous) => ({
                              ...previous,
                              [provider.id]: !previous[provider.id],
                            }))
                          }
                          disabled={!draft}
                          title={visibleKeys[provider.id] ? 'Hide API key' : 'Show API key'}
                          aria-label={visibleKeys[provider.id] ? 'Hide API key' : 'Show API key'}
                        >
                          {visibleKeys[provider.id] ? <EyeOff size={12} /> : <Eye size={12} />}
                        </button>
                      </div>
                      <button
                        type="button"
                        className="btn btn-primary h-[34px] shrink-0 !px-2.5 !text-[12px]"
                        onClick={() => void saveApiKey(provider.id)}
                        disabled={!draft.trim() || !status.keyring_available || busy}
                      >
                        {busySave ? (
                          <LoaderCircle size={13} className="animate-spin" />
                        ) : (
                          <Save size={13} />
                        )}
                        {t('settings.keys.save')}
                      </button>
                    </div>
                  </div>

                  {status.keyring_configured ? (
                    <div className="mt-2.5 flex items-center justify-between gap-2">
                      <span className="flex items-center gap-1.5 text-[11px] text-[var(--success)]">
                        <CheckCircle2 size={12} />
                        {t('settings.keys.sourceKeyring')}
                      </span>
                      <button
                        type="button"
                        className="btn btn-danger !px-2.5 !py-1.5 !text-[11.5px]"
                        onClick={() => void removeApiKey(provider.id)}
                        disabled={busy}
                      >
                        {busyRemove ? (
                          <LoaderCircle size={12} className="animate-spin" />
                        ) : (
                          <Trash2 size={12} />
                        )}
                        {t('settings.keys.remove')}
                      </button>
                    </div>
                  ) : null}

                  {keyErrors[provider.id] ? <InlineError message={keyErrors[provider.id]} /> : null}
                </div>
              )
            })}
          </div>
          <p className="mt-3 text-[11px] leading-relaxed text-[var(--faint)]">
            {t('settings.keys.note')}
          </p>
        </SectionCard>

        <div className="grid gap-4 xl:grid-cols-2">
          <SectionCard
            icon={Palette}
            title={t('settings.appearance.title')}
            subtitle={t('settings.appearance.subtitle')}
          >
            <div className="space-y-4">
              <div>
                <FieldLabel>{t('settings.appearance.theme')}</FieldLabel>
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={() => onThemeChange('dark')}
                    className={`btn flex-1 border ${
                      theme === 'dark'
                        ? 'border-[var(--primary)] bg-[var(--primary-soft)] text-[var(--primary)]'
                        : 'border-[var(--line)] bg-[var(--panel-2)] text-[var(--muted)] hover:text-[var(--ink)]'
                    }`}
                    aria-pressed={theme === 'dark'}
                  >
                    <Moon size={14} />
                    {t('settings.appearance.dark')}
                  </button>
                  <button
                    type="button"
                    onClick={() => onThemeChange('light')}
                    className={`btn flex-1 border ${
                      theme === 'light'
                        ? 'border-[var(--primary)] bg-[var(--primary-soft)] text-[var(--primary)]'
                        : 'border-[var(--line)] bg-[var(--panel-2)] text-[var(--muted)] hover:text-[var(--ink)]'
                    }`}
                    aria-pressed={theme === 'light'}
                  >
                    <Sun size={14} />
                    {t('settings.appearance.light')}
                  </button>
                </div>
              </div>

              <div>
                <FieldLabel>
                  <span className="inline-flex items-center gap-1.5">
                    <Globe size={11} />
                    {t('settings.appearance.language')}
                  </span>
                </FieldLabel>
                <div className="flex gap-2">
                  {LANGUAGES.map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => onLanguageChange(item.id)}
                      className={`btn flex-1 border ${
                        language === item.id
                          ? 'border-[var(--primary)] bg-[var(--primary-soft)] text-[var(--primary)]'
                          : 'border-[var(--line)] bg-[var(--panel-2)] text-[var(--muted)] hover:text-[var(--ink)]'
                      }`}
                      aria-pressed={language === item.id}
                    >
                      {item.label}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </SectionCard>

          <SectionCard
            icon={writeEnabled ? ShieldCheck : ShieldAlert}
            tone={writeEnabled ? 'primary' : 'accent'}
            title={t('settings.write.title')}
            subtitle={t('settings.write.subtitle')}
          >
            <div
              className={`flex items-start gap-2.5 rounded-[12px] border px-3.5 py-3 text-[11.5px] leading-relaxed ${
                writeEnabled
                  ? 'border-[color-mix(in_srgb,var(--success)_30%,var(--line))] bg-[var(--success-soft)] text-[var(--success)]'
                  : 'border-[var(--line)] bg-[var(--panel-2)] text-[var(--muted)]'
              }`}
            >
              {writeEnabled ? (
                <ShieldCheck size={15} className="mt-0.5 shrink-0" />
              ) : (
                <ShieldAlert size={15} className="mt-0.5 shrink-0 text-[var(--accent)]" />
              )}
              <div className="min-w-0">
                <div className="font-semibold text-[var(--ink)]">
                  {writeEnabled ? t('settings.write.enabled') : t('settings.write.disabled')}
                </div>
                <div className="mt-0.5">
                  {writeEnabled ? t('settings.write.enabledDetail') : t('settings.write.disabledDetail')}
                </div>
              </div>
            </div>

            {anyRunning ? (
              <div className="mt-3 flex items-start gap-2 rounded-[10px] border border-[color-mix(in_srgb,var(--accent)_30%,var(--line))] bg-[var(--accent-soft)] px-3 py-2 text-[11px] leading-relaxed text-[var(--accent)]">
                <Clock3 size={12} className="mt-0.5 shrink-0" />
                <span>{t('settings.write.runningBlock')}</span>
              </div>
            ) : null}

            {!writeEnabled ? (
              <div className="mt-3 space-y-2.5">
                <div>
                  <FieldLabel>{t('settings.write.phraseLabel')}</FieldLabel>
                  <div className="mb-2 flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--muted)]">
                    <span>
                      {t('settings.write.phraseHint', { phrase: settings.write_confirmation_phrase })}
                    </span>
                    <code className="mono rounded-md border border-[var(--line)] bg-[var(--panel-2)] px-1.5 py-0.5 text-[10.5px] text-[var(--accent)]">
                      {settings.write_confirmation_phrase}
                    </code>
                  </div>
                  <input
                    className="input mono !text-[12px]"
                    value={writePhrase}
                    onChange={(event) => setWritePhrase(event.target.value)}
                    placeholder={t('settings.write.phrasePlaceholder')}
                    disabled={writeBusy}
                    autoComplete="off"
                    spellCheck={false}
                    aria-label={t('settings.write.phraseLabel')}
                  />
                </div>
                <button
                  type="button"
                  className="btn btn-accent"
                  onClick={() => void enableWrite()}
                  disabled={writeBusy || anyRunning || writePhrase !== settings.write_confirmation_phrase}
                >
                  {writeBusy ? (
                    <LoaderCircle size={14} className="animate-spin" />
                  ) : (
                    <ShieldCheck size={14} />
                  )}
                  {writeBusy ? t('settings.write.working') : t('settings.write.enable')}
                </button>
              </div>
            ) : (
              <div className="mt-3">
                <button
                  type="button"
                  className="btn btn-danger"
                  onClick={() => void disableWrite()}
                  disabled={writeBusy || anyRunning}
                >
                  {writeBusy ? (
                    <LoaderCircle size={14} className="animate-spin" />
                  ) : (
                    <ShieldAlert size={14} />
                  )}
                  {writeBusy ? t('settings.write.working') : t('settings.write.disable')}
                </button>
              </div>
            )}

            <div className="mt-3 text-[10.5px] leading-relaxed text-[var(--faint)]">
              {t('settings.write.overrideNote')}
            </div>
            {writeError ? <InlineError message={writeError} /> : null}
          </SectionCard>
        </div>

        <SectionCard
          icon={ShieldCheck}
          title={t('settings.policy.title')}
          subtitle={t('settings.policy.subtitle')}
        >
          {policy ? (
            <>
              <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
                <PolicyRow
                  label={t('settings.policy.writeGate')}
                  value=""
                  badge={
                    <span className={`badge ${policy.write_enabled ? 'badge-success' : 'badge-accent'}`}>
                      {policy.write_enabled ? t('settings.policy.enabled') : t('settings.policy.disabled')}
                    </span>
                  }
                />
                <PolicyRow
                  label={t('settings.policy.provider')}
                  value={policy.provider ?? settings.provider}
                  mono
                />
                <PolicyRow label={t('settings.policy.model')} value={policy.model} mono />
                <PolicyRow
                  label={t('settings.policy.timeout')}
                  value={`${policy.approval_timeout_seconds}s → deny`}
                  mono
                />
                <PolicyRow
                  label={t('settings.policy.useSudo')}
                  value={policy.use_sudo ? t('settings.policy.yes') : t('settings.policy.no')}
                />
                <PolicyRow
                  label={t('settings.policy.maxSteps')}
                  value={String(policy.max_steps)}
                  mono
                />
                <PolicyRow
                  label={t('settings.policy.temperature')}
                  value={String(policy.temperature ?? '—')}
                  mono
                />
                <PolicyRow
                  label={t('settings.policy.allowedUnits')}
                  value={policy.allowed_units.join(', ') || t('common.none')}
                  mono
                />
                <PolicyRow
                  label={t('settings.policy.allowedActions')}
                  value={policy.allowed_actions.join(', ') || t('common.none')}
                  mono
                />
                <PolicyRow
                  label={t('settings.policy.nginxParams')}
                  value={String(Object.keys(policy.nginx_parameters ?? {}).length)}
                  mono
                />
                <PolicyRow label={t('settings.policy.policyFile')} value={policy.policy_file} mono />
                <PolicyRow label={t('settings.policy.auditLog')} value={policy.audit_log} mono />
              </div>
              <details className="mt-3">
                <summary className="cursor-pointer select-none text-[11.5px] font-medium text-[var(--muted)] transition hover:text-[var(--ink)]">
                  {t('settings.policy.raw')}
                </summary>
                <pre className="code-surface mt-2 max-h-80 overflow-auto whitespace-pre-wrap break-words p-3 text-[11px]">
                  {prettyJson(policy)}
                </pre>
              </details>
            </>
          ) : (
            <div className="text-[12px] text-[var(--faint)]">{t('common.loading')}</div>
          )}
        </SectionCard>
      </div>
    </section>
  )
}
