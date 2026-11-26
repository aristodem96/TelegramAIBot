import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { BusyBar } from '@/components/JobProgress'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { countryName } from '@/lib/country'

import { parseProxy } from './proxyLink'
import { useProxyCheck, type ProxyCheckResult, type ProxyInput } from './queries'

export type ConnectionValue = {
  apiId: string
  apiHash: string
  proxyOn: boolean
  proxyType: ProxyInput['type']
  host: string
  port: string
  username: string
  password: string
  secret: string
}

export const emptyConnection: ConnectionValue = {
  apiId: '',
  apiHash: '',
  proxyOn: false,
  proxyType: 'socks5',
  host: '',
  port: '',
  username: '',
  password: '',
  secret: '',
}

export function proxyFrom(v: ConnectionValue): ProxyInput | null {
  if (!v.proxyOn) return null
  return {
    type: v.proxyType,
    host: v.host.trim(),
    port: Number(v.port) || 0,
    username: v.username.trim() || null,
    password: v.password || null,
    secret: v.secret || null,
  }
}

/** Own api_id / api_hash only when both are filled; the server refuses half of a pair. */
export function apiFrom(v: ConnectionValue): { api_id?: number; api_hash?: string } {
  const id = Number(v.apiId)
  return v.apiId.trim() && v.apiHash.trim() ? { api_id: id, api_hash: v.apiHash.trim() } : {}
}

type Props = {
  value: ConnectionValue
  onChange: (value: ConnectionValue) => void
  /** Editing an account: a stored password / secret is kept when the field stays empty. */
  hasStoredSecrets?: boolean
  /** Editing an account: the check may reuse the stored password / secret of ITS proxy. */
  accountId?: number
}

const BAD = ['DATACENTER', 'ROTATING', 'KNOWN_PROXY', 'LEASED', 'NO_TELEGRAM', 'TIMEOUT', 'AUTH_FAILED', 'PROXY_ERROR', 'UNREACHABLE']

/** What the check found, in words: the exit address, where it is, and each thing that is wrong with it. */
function CheckResult({ r }: { r: ProxyCheckResult }) {
  const { t, i18n } = useTranslation()
  const country = r.country_code ? countryName(r.country_code, i18n.language) : r.country
  const other = r.other_country_code ? countryName(r.other_country_code, i18n.language) : ''
  return (
    <div className="flex flex-col gap-1.5 rounded-md border p-3 text-sm sm:col-span-2" role="status">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant={r.ok ? 'success' : 'danger'}>{r.ok ? t('connection.check.good') : t('connection.check.bad')}</Badge>
        {r.exit_ip && (
          <span>
            {r.exit_ip} · {[r.city, country].filter(Boolean).join(', ')}
          </span>
        )}
      </div>
      {r.org && <p className="text-xs text-muted-foreground">{t('connection.check.network', { org: r.org })}</p>}
      {r.telegram_ok && <p className="text-xs text-muted-foreground">{t('connection.check.telegram', { ms: r.telegram_ms })}</p>}
      <ul className="list-disc pl-5">
        {r.notes.map((n) => (
          <li key={n} className={BAD.includes(n) ? 'text-destructive' : 'text-muted-foreground'}>
            {t(`connection.check.notes.${n}`, { defaultValue: n, country, other })}
          </li>
        ))}
      </ul>
    </div>
  )
}

export function ConnectionFields({ value, onChange, hasStoredSecrets, accountId }: Props) {
  const { t } = useTranslation()
  const check = useProxyCheck()
  const [pasted, setPasted] = useState('')
  const set = (patch: Partial<ConnectionValue>) => onChange({ ...value, ...patch })
  const proxy = proxyFrom(value)
  const keep = hasStoredSecrets ? t('connection.keepStored') : undefined
  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="flex flex-col gap-2">
          <Label htmlFor="api-id">{t('connection.apiId')}</Label>
          <Input
            id="api-id"
            inputMode="numeric"
            value={value.apiId}
            onChange={(e) => set({ apiId: e.target.value.replace(/\D/g, '') })}
          />
        </div>
        <div className="flex flex-col gap-2">
          <Label htmlFor="api-hash">{t('connection.apiHash')}</Label>
          <Input
            id="api-hash"
            autoComplete="off"
            value={value.apiHash}
            placeholder={hasStoredSecrets && value.apiId ? t('connection.keepStored') : undefined}
            onChange={(e) => set({ apiHash: e.target.value })}
          />
        </div>
      </div>
      <p className="-mt-2 text-xs text-muted-foreground">{t('connection.apiHint')}</p>

      <label className="flex items-center gap-2 text-sm font-medium">
        <Checkbox checked={value.proxyOn} onChange={(e) => set({ proxyOn: e.target.checked })} />
        {t('connection.useProxy')}
      </label>
      {value.proxyOn && (
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="flex flex-col gap-2 sm:col-span-2">
            <Label htmlFor="proxy-paste">{t('connection.paste')}</Label>
            <Input
              id="proxy-paste"
              autoComplete="off"
              value={pasted}
              placeholder="tg://proxy?server=…  ·  host:port:login:password"
              onChange={(e) => {
                setPasted(e.target.value)
                const parsed = parseProxy(e.target.value)
                if (parsed) {
                  onChange({ ...value, ...parsed })
                  setPasted('')
                }
              }}
            />
            <p className="text-xs text-muted-foreground">{t('connection.pasteHint')}</p>
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="proxy-type">{t('connection.proxyType')}</Label>
            <Select
              id="proxy-type"
              value={value.proxyType}
              onChange={(e) => set({ proxyType: e.target.value as ProxyInput['type'] })}
            >
              <option value="socks5">SOCKS5</option>
              <option value="http">HTTP</option>
              <option value="mtproto">MTProto</option>
            </Select>
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="proxy-host">{t('connection.host')}</Label>
            <Input id="proxy-host" value={value.host} onChange={(e) => set({ host: e.target.value })} />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="proxy-port">{t('connection.port')}</Label>
            <Input
              id="proxy-port"
              inputMode="numeric"
              value={value.port}
              onChange={(e) => set({ port: e.target.value.replace(/\D/g, '') })}
            />
          </div>
          {value.proxyType === 'mtproto' ? (
            <div className="flex flex-col gap-2">
              <Label htmlFor="proxy-secret">{t('connection.secret')}</Label>
              <Input
                id="proxy-secret"
                autoComplete="off"
                value={value.secret}
                placeholder={keep}
                onChange={(e) => set({ secret: e.target.value })}
              />
            </div>
          ) : (
            <>
              <div className="flex flex-col gap-2">
                <Label htmlFor="proxy-user">{t('connection.username')}</Label>
                <Input
                  id="proxy-user"
                  autoComplete="off"
                  value={value.username}
                  onChange={(e) => set({ username: e.target.value })}
                />
              </div>
              <div className="flex flex-col gap-2 sm:col-span-2">
                <Label htmlFor="proxy-pass">{t('connection.password')}</Label>
                <Input
                  id="proxy-pass"
                  type="password"
                  autoComplete="new-password"
                  value={value.password}
                  placeholder={keep}
                  onChange={(e) => set({ password: e.target.value })}
                />
              </div>
            </>
          )}
          <div className="flex flex-col gap-2 sm:col-span-2">
            <div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={!proxy || !proxy.host || !proxy.port || check.isPending}
                onClick={() => proxy && check.mutate({ proxy, account_id: accountId ?? null })}
              >
                {check.isPending && <Loader2 className="animate-spin" />}
                {check.isPending ? t('connection.check.running') : t('connection.check.button')}
              </Button>
            </div>
            {check.isPending && <BusyBar label={t('connection.check.running')} />}
            {check.error && <Alert>{errorMessage(t, check.error)}</Alert>}
            {check.data && <CheckResult r={check.data} />}
          </div>
        </div>
      )}
      {value.proxyOn && value.proxyType === 'mtproto' && <p className="text-xs text-muted-foreground">{t('connection.mtprotoHint')}</p>}
    </div>
  )
}
