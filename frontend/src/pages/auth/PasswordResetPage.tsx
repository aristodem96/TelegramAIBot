import { useMutation } from '@tanstack/react-query'
import { KeyRound } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { forgotPassword, resetPassword } from '@/auth/store'
import { AuthLayout } from '@/components/AuthLayout'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

import { useCountdown } from './VerifyEmailPage'

const PASSWORD_MIN = 8 // services/auth.py PASSWORD_MIN; the server stays the authority
const RESEND_SECONDS = 60

/** "Forgot password?" (ADR-053): the e-mail, then the code from the letter and a new password. The link of the letter
 * (`/reset-password?email=&token=`) opens the second step without the code. A new password starts the session. */
export function PasswordResetPage() {
  const { t } = useTranslation()
  const [params] = useSearchParams()
  const token = params.get('token')
  const [email, setEmail] = useState(params.get('email') ?? '')
  const [sent, setSent] = useState(Boolean(token))
  const [code, setCode] = useState('')
  const [password, setPassword] = useState('')
  const [left, setLeft] = useCountdown(0)

  const ask = useMutation({
    mutationFn: () => forgotPassword(email),
    onSuccess: () => {
      setSent(true)
      setLeft(RESEND_SECONDS)
    },
  })
  const reset = useMutation({
    mutationFn: () => resetPassword(email, token ? { token } : { code }, password),
  })

  function submit(e: FormEvent) {
    e.preventDefault()
    if (sent) reset.mutate()
    else ask.mutate()
  }

  const error = reset.error ?? ask.error

  return (
    <AuthLayout>
      <Card className="w-full max-w-sm">
        <CardHeader>
          <h1 className="flex items-center gap-2 text-xl leading-none font-semibold">
            <KeyRound className="size-5 text-primary" aria-hidden />
            {t('auth.reset.title')}
          </h1>
          <CardDescription>
            {!sent ? t('auth.reset.subtitle') : token ? t('auth.reset.byLink') : t('auth.reset.sent', { email })}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={submit} className="flex flex-col gap-4">
            {error && <Alert>{errorMessage(t, error)}</Alert>}
            {!sent ? (
              <div className="flex flex-col gap-2">
                <Label htmlFor="email">{t('auth.email')}</Label>
                <Input id="email" type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
              </div>
            ) : (
              <>
                {!token && (
                  <div className="flex flex-col gap-2">
                    <Label htmlFor="code">{t('auth.verify.code')}</Label>
                    <Input
                      id="code"
                      inputMode="numeric"
                      autoComplete="one-time-code"
                      pattern="[0-9 ]{6,7}"
                      maxLength={7}
                      required
                      value={code}
                      onChange={(e) => setCode(e.target.value.replace(/[^\d ]/g, ''))}
                      className="text-center text-lg tracking-[0.4em]"
                    />
                  </div>
                )}
                <div className="flex flex-col gap-2">
                  <Label htmlFor="password">{t('auth.reset.newPassword')}</Label>
                  <Input
                    id="password"
                    type="password"
                    autoComplete="new-password"
                    required
                    minLength={PASSWORD_MIN}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                  />
                  <p className="text-xs text-muted-foreground">{t('auth.passwordHint', { min: PASSWORD_MIN })}</p>
                </div>
              </>
            )}
            <Button type="submit" disabled={ask.isPending || reset.isPending}>
              {sent ? t('auth.reset.submit') : t('auth.reset.send')}
            </Button>
            <div className="flex flex-col items-center gap-1 text-sm text-muted-foreground">
              {sent && !token && (
                <Button
                  type="button"
                  variant="link"
                  className="h-auto p-0"
                  disabled={left > 0 || ask.isPending}
                  onClick={() => ask.mutate()}
                >
                  {left > 0 ? t('auth.verify.resendIn', { seconds: left }) : t('auth.verify.resend')}
                </Button>
              )}
              <Link to="/login" className="hover:underline">
                {t('auth.reset.back')}
              </Link>
            </div>
          </form>
        </CardContent>
      </Card>
    </AuthLayout>
  )
}
