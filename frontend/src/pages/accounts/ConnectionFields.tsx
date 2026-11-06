import { useTranslation } from 'react-i18next'

import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'

import type { ProxyInput } from './queries'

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
}

export function ConnectionFields({ value, onChange, hasStoredSecrets }: Props) {
  const { t } = useTranslation()
  const set = (patch: Partial<ConnectionValue>) => onChange({ ...value, ...patch })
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
        </div>
      )}
    </div>
  )
}
