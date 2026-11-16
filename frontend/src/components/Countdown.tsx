import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

/** "14 h 32 min" until a moment, updated every half minute; "a few minutes" once it is close or past. */
export function Countdown({ until }: { until: string }) {
  const { t } = useTranslation()
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 30_000)
    return () => clearInterval(timer)
  }, [])
  return <>{countdownText(t, new Date(until).getTime() - now)}</>
}

export function countdownText(t: (key: string, options?: Record<string, unknown>) => string, ms: number): string {
  const minutes = Math.ceil(ms / 60_000)
  if (minutes <= 5) return t('countdown.soon')
  const h = Math.floor(minutes / 60)
  const m = minutes % 60
  return h > 0 ? t('countdown.hm', { h, m }) : t('countdown.m', { m })
}
