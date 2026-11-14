import { Copy, KeyRound, Loader2, MonitorSmartphone, ShieldAlert } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { BusyBar } from '@/components/JobProgress'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { countryFlag, countryName } from '@/lib/country'
import { formatDateTime, formatRelative } from '@/lib/format'

import { useSessionReset, useSessions, useTelegramCodes, type AccessScope, type SessionItem } from './accessQueries'

const WATCH_MS = 3 * 60_000 // a login code arrives within a minute or two: keep re-reading for 3 minutes
const REREAD_MS = 5_000

function failure(t: (key: string, options?: Record<string, unknown>) => string, data?: { status: string; error_code: string | null; error_text: string | null }) {
  if (data?.status !== 'failed') return null
  return t(`accessErrors.${data.error_code}`, { defaultValue: data.error_text ?? data.error_code ?? '' })
}

function Codes({ scope, accountId }: { scope: AccessScope; accountId: number }) {
  const { t } = useTranslation()
  const codes = useTelegramCodes(scope, accountId)
  const [watchUntil, setWatchUntil] = useState(0)
  const [now, setNow] = useState(() => Date.now())
  const [copied, setCopied] = useState<number | null>(null)
  const watching = watchUntil > now

  // While watching, read again a few seconds after each answer.
  useEffect(() => {
    if (!watching || codes.busy) return
    const id = setTimeout(() => codes.run(), REREAD_MS)
    return () => clearTimeout(id)
  }, [watching, codes.busy, codes.data]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!watching) return
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [watching])

  function start() {
    setWatchUntil(Date.now() + WATCH_MS)
    setNow(Date.now())
    codes.run()
  }

  async function copy(code: string, messageId: number) {
    try {
      await navigator.clipboard.writeText(code)
      setCopied(messageId)
    } catch {
      /* the code is on the screen anyway */
    }
  }

  const items = codes.data?.items ?? []
  const left = Math.max(0, Math.ceil((watchUntil - now) / 1000))
  const failed = failure(t, codes.data)

  return (
    <section className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="mr-auto font-medium">{t('access.codesTitle')}</h3>
        {watching ? (
          <>
            <span className="text-xs text-muted-foreground" role="status">
              {t('access.watching', { time: `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}` })}
            </span>
            <Button variant="ghost" size="sm" onClick={() => setWatchUntil(0)}>
              {t('access.stop')}
            </Button>
          </>
        ) : (
          <Button size="sm" onClick={start} disabled={codes.busy}>
            {codes.busy ? <Loader2 className="animate-spin" /> : <KeyRound />}
            {t('access.getCode')}
          </Button>
        )}
      </div>
      <p className="text-xs text-muted-foreground">{t('access.codesHint')}</p>
      {codes.busy && <BusyBar label={t('access.codesWaiting')} />}
      {codes.error && <Alert>{errorMessage(t, codes.error)}</Alert>}
      {failed && <Alert>{failed}</Alert>}
      {codes.data?.status === 'done' && items.length === 0 && <p className="text-sm text-muted-foreground">{t('access.noMessages')}</p>}
      {items.length > 0 && (
        <ul className="flex flex-col gap-2">
          {items.map((m, index) => (
            <li key={m.message_id} className={`rounded-lg border p-3 ${index === 0 ? 'bg-accent/40' : ''}`}>
              <div className="flex flex-wrap items-center gap-3">
                {m.code && (
                  <>
                    <span className="font-mono text-2xl font-semibold tracking-widest" data-testid="tg-code">
                      {m.code}
                    </span>
                    <Button variant="outline" size="sm" onClick={() => void copy(m.code!, m.message_id)}>
                      <Copy />
                      {copied === m.message_id ? t('access.copied') : t('access.copy')}
                    </Button>
                  </>
                )}
                <span className="ml-auto text-xs text-muted-foreground" title={formatDateTime(m.date)}>
                  {formatRelative(m.date)}
                </span>
              </div>
              <p className="mt-2 line-clamp-3 text-sm whitespace-pre-line text-muted-foreground">{m.text}</p>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function SessionRow({ s, onEnd, ending }: { s: SessionItem; onEnd: () => void; ending: boolean }) {
  const { t, i18n } = useTranslation()
  const [sure, setSure] = useState(false)
  const place = s.country_code
    ? [s.place?.includes(',') ? s.place.slice(0, s.place.lastIndexOf(',')).trim() : '', countryName(s.country_code, i18n.language)]
        .filter(Boolean)
        .join(', ')
    : s.place
  return (
    <li className="flex flex-wrap items-start gap-3 py-3">
      <div className="min-w-0 flex-1">
        <p className="flex flex-wrap items-center gap-2 font-medium">
          {s.app || s.device}
          {s.current && <Badge variant="success">{t('access.thisService')}</Badge>}
        </p>
        <p className="text-xs text-muted-foreground">{[s.device, [s.platform, s.system].filter(Boolean).join(' ')].filter(Boolean).join(' · ')}</p>
        <p className="text-xs text-muted-foreground">
          {place && `${countryFlag(s.country_code)} ${place}`.trim()}
          {s.ip && ` · ${s.ip}`}
          {s.active && ` · ${t('access.active', { time: formatRelative(s.active) })}`}
        </p>
      </div>
      {!s.current &&
        (sure ? (
          <div className="flex gap-2">
            <Button variant="destructive" size="sm" disabled={ending} onClick={onEnd}>
              {t('access.endConfirm')}
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setSure(false)}>
              {t('common.cancel')}
            </Button>
          </div>
        ) : (
          <Button variant="outline" size="sm" onClick={() => setSure(true)}>
            {t('access.end')}
          </Button>
        ))}
    </li>
  )
}

function SessionsList({ scope, accountId }: { scope: AccessScope; accountId: number }) {
  const { t } = useTranslation()
  const sessions = useSessions(scope, accountId)
  const reset = useSessionReset(scope, accountId)
  const [ended, setEnded] = useState(false)

  // After a session is ended the list is read again.
  useEffect(() => {
    if (reset.data?.status === 'done') {
      setEnded(true)
      sessions.run()
    }
  }, [reset.data?.status]) // eslint-disable-line react-hooks/exhaustive-deps

  const failed = failure(t, sessions.data) ?? failure(t, reset.data)
  const items = sessions.data?.items ?? []
  return (
    <section className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="mr-auto font-medium">{t('access.sessionsTitle')}</h3>
        <Button size="sm" variant="outline" onClick={() => sessions.run()} disabled={sessions.busy}>
          {sessions.busy ? <Loader2 className="animate-spin" /> : <MonitorSmartphone />}
          {sessions.data ? t('access.refresh') : t('access.showSessions')}
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">{t('access.sessionsHint')}</p>
      {sessions.busy && <BusyBar label={t('access.sessionsWaiting')} />}
      {(sessions.error || reset.error) && <Alert>{errorMessage(t, sessions.error ?? reset.error)}</Alert>}
      {failed && <Alert>{failed}</Alert>}
      {ended && (
        <p role="status" className="text-sm text-primary">
          {t('access.ended')}
        </p>
      )}
      {items.length > 0 && (
        <ul className="divide-y">
          {items.map((s) => (
            <SessionRow
              key={s.hash}
              s={s}
              ending={reset.busy}
              onEnd={() => {
                setEnded(false)
                reset.run(s.hash)
              }}
            />
          ))}
        </ul>
      )}
    </section>
  )
}

/** Login codes from Telegram and the logged-in sessions of the account (ADR-034). `owner`: the owner of the service
 * looking at any user's account through the admin API. */
export function TelegramAccessCard({ accountId, scope = 'own' }: { accountId: number; scope?: AccessScope }) {
  const { t } = useTranslation()
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('access.title')}</CardTitle>
        <CardDescription className="flex items-start gap-2">
          <ShieldAlert className="mt-0.5 size-4 shrink-0 text-amber-500" aria-hidden />
          {t('access.warning')}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-6">
        <Codes scope={scope} accountId={accountId} />
        <SessionsList scope={scope} accountId={accountId} />
      </CardContent>
    </Card>
  )
}
