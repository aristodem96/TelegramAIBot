import { Loader2 } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError, errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

import { apiFrom, ConnectionFields, emptyConnection, proxyFrom, type ConnectionValue } from './ConnectionFields'
import { useCompleteLogin, useStartLogin } from './queries'

type Step = 'phone' | 'code' | 'password'
type Props = { open: boolean; onOpenChange: (open: boolean) => void }

/** Phone number -> code from Telegram -> (two-step password). The password is sent once and never kept. */
export function LoginDialog({ open, onOpenChange }: Props) {
  const { t } = useTranslation()
  const [step, setStep] = useState<Step>('phone')
  const [phone, setPhone] = useState('')
  const [code, setCode] = useState('')
  const [password, setPassword] = useState('')
  const [loginId, setLoginId] = useState('')
  const [conn, setConn] = useState<ConnectionValue>(emptyConnection)
  const start = useStartLogin()
  const complete = useCompleteLogin()

  function reset(next: boolean) {
    if (!next) {
      setStep('phone')
      setPhone('')
      setCode('')
      setPassword('')
      setLoginId('')
      start.reset()
      complete.reset()
    }
    onOpenChange(next)
  }

  function sendCode(e: FormEvent) {
    e.preventDefault()
    start.mutate(
      { phone, ...apiFrom(conn), proxy: proxyFrom(conn) },
      {
        onSuccess: (r) => {
          setLoginId(r.login_id)
          setStep('code')
        },
      },
    )
  }

  function finish(e: FormEvent) {
    e.preventDefault()
    complete.mutate(
      step === 'code' ? { login_id: loginId, code } : { login_id: loginId, password },
      {
        onSuccess: () => reset(false),
        onError: (error) => {
          if (error instanceof ApiError && error.code === 'PASSWORD_REQUIRED') setStep('password')
        },
      },
    )
  }

  // "Two-step verification" is a normal step, not an error to show.
  const completeError = complete.error instanceof ApiError && complete.error.code === 'PASSWORD_REQUIRED' ? null : complete.error

  return (
    <Dialog open={open} onOpenChange={reset}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t('login.title')}</DialogTitle>
          <DialogDescription>{t(`login.${step}Hint`)}</DialogDescription>
        </DialogHeader>

        {step === 'phone' ? (
          <form onSubmit={sendCode} className="flex flex-col gap-4">
            {start.error && <Alert>{errorMessage(t, start.error)}</Alert>}
            <div className="flex flex-col gap-2">
              <Label htmlFor="phone">{t('login.phone')}</Label>
              <Input
                id="phone"
                type="tel"
                inputMode="tel"
                autoComplete="off"
                placeholder="+380…"
                required
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
              />
            </div>
            <details className="rounded-md border p-3">
              <summary className="cursor-pointer text-sm font-medium">{t('login.options')}</summary>
              <div className="mt-3">
                <ConnectionFields value={conn} onChange={setConn} />
              </div>
            </details>
            <DialogFooter>
              <Button type="submit" disabled={start.isPending}>
                {start.isPending && <Loader2 className="animate-spin" />}
                {t('login.sendCode')}
              </Button>
            </DialogFooter>
          </form>
        ) : (
          <form onSubmit={finish} className="flex flex-col gap-4">
            {completeError && <Alert>{errorMessage(t, completeError)}</Alert>}
            {step === 'code' ? (
              <div className="flex flex-col gap-2">
                <Label htmlFor="code">{t('login.code')}</Label>
                <Input
                  id="code"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  required
                  value={code}
                  onChange={(e) => setCode(e.target.value.replace(/\s/g, ''))}
                />
              </div>
            ) : (
              <div className="flex flex-col gap-2">
                <Label htmlFor="twofa">{t('login.password')}</Label>
                <Input
                  id="twofa"
                  type="password"
                  autoComplete="off"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </div>
            )}
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setStep('phone')}>
                {t('common.back')}
              </Button>
              <Button type="submit" disabled={complete.isPending}>
                {complete.isPending && <Loader2 className="animate-spin" />}
                {t('login.confirm')}
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}
