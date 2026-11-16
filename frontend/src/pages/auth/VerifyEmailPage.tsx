import { useMutation } from '@tanstack/react-query'
import { MailCheck } from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useSearchParams } from 'react-router-dom'

import { ApiError, errorMessage } from '@/api/errors'
import { resendVerification, verifyEmail } from '@/auth/store'
import { AuthLayout } from '@/components/AuthLayout'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

const RESEND_SECONDS = 60

/** Seconds left before another letter may be asked for. */
export function useCountdown(start: number) {
  const [left, setLeft] = useState(start)
  useEffect(() => {
    if (left <= 0) return
    const timer = setTimeout(() => setLeft((v) => v - 1), 1000)
    return () => clearTimeout(timer)
  }, [left])
  return [left, setLeft] as const
}

/** The code from the letter after registration (ADR-053), or the link from it (`?email=&token=`): on success the
 * session starts and the router takes the user to the panel. */
export function VerifyEmailPage() {
  const { t } = useTranslation()
  const [params] = useSearchParams()
  const location = useLocation()
  const email = params.get('email') ?? ''
  const token = params.get('token')
  const [code, setCode] = useState('')
  const justSent = Boolean((location.state as { sent?: boolean } | null)?.sent)
  const [left, setLeft] = useCountdown(justSent ? RESEND_SECONDS : 0)
  const [resent, setResent] = useState(false)

  const verify = useMutation({ mutationFn: (proof: { code?: string; token?: string }) => verifyEmail(email, proof) })
  const resend = useMutation({
    mutationFn: () => resendVerification(email),
    onSuccess: () => {
      setResent(true)
      setLeft(RESEND_SECONDS)
    },
    onError: (error) => {
      if (error instanceof ApiError && error.code === 'EMAIL_TOO_SOON') setLeft(Number(error.params.seconds) || RESEND_SECONDS)
    },
  })

  const tried = useRef(false)
  useEffect(() => {
    if (token && email && !tried.current) {
      tried.current = true
      verify.mutate({ token })
    }
  }, [token, email]) // eslint-disable-line react-hooks/exhaustive-deps

  function submit(e: FormEvent) {
    e.preventDefault()
    verify.mutate({ code })
  }

  const alreadyDone = verify.error instanceof ApiError && verify.error.code === 'EMAIL_ALREADY_VERIFIED'
  const error = verify.error ?? resend.error

  return (
    <AuthLayout>
      <Card className="w-full max-w-sm">
        <CardHeader>
          <h1 className="flex items-center gap-2 text-xl leading-none font-semibold">
            <MailCheck className="size-5 text-primary" aria-hidden />
            {t('auth.verify.title')}
          </h1>
          <CardDescription>{email ? t('auth.verify.subtitle', { email }) : t('auth.verify.noEmail')}</CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={submit} className="flex flex-col gap-4">
            {error && !(resend.error instanceof ApiError && resend.error.code === 'EMAIL_TOO_SOON') && (
              <Alert>{errorMessage(t, error)}</Alert>
            )}
            {alreadyDone ? (
              <Link to="/login" className="font-medium text-primary hover:underline">
                {t('auth.verify.toLogin')}
              </Link>
            ) : (
              <>
                <div className="flex flex-col gap-2">
                  <Label htmlFor="code">{t('auth.verify.code')}</Label>
                  <Input
                    id="code"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    pattern="[0-9 ]{6,7}"
                    maxLength={7}
                    required
                    autoFocus
                    value={code}
                    onChange={(e) => setCode(e.target.value.replace(/[^\d ]/g, ''))}
                    className="text-center text-lg tracking-[0.4em]"
                  />
                </div>
                <Button type="submit" disabled={!email || verify.isPending}>
                  {t('auth.verify.submit')}
                </Button>
                <div className="flex flex-col items-center gap-1 text-sm text-muted-foreground">
                  {resent && <p role="status">{t('auth.verify.resent')}</p>}
                  <p>{t('auth.verify.noLetter')}</p>
                  <Button
                    type="button"
                    variant="link"
                    className="h-auto p-0"
                    disabled={!email || left > 0 || resend.isPending}
                    onClick={() => resend.mutate()}
                  >
                    {left > 0 ? t('auth.verify.resendIn', { seconds: left }) : t('auth.verify.resend')}
                  </Button>
                  <Link to="/register" className="hover:underline">
                    {t('auth.verify.otherEmail')}
                  </Link>
                </div>
              </>
            )}
          </form>
        </CardContent>
      </Card>
    </AuthLayout>
  )
}
