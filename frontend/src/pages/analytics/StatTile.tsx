import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'

import { Card } from '@/components/ui/card'
import { formatNumber } from '@/lib/format'

/** One headline number: label, value (proportional figures), an optional hint line and link. */
export function StatTile({
  label,
  value,
  hint,
  to,
  tone,
}: {
  label: string
  value: number | string
  hint?: ReactNode
  to?: string
  tone?: 'danger'
}) {
  const body = (
    <Card className={`flex h-full flex-col gap-1 p-4 ${to ? 'transition-colors hover:bg-accent/40' : ''}`}>
      <p className="text-sm text-muted-foreground">{label}</p>
      <p className={`text-3xl font-semibold ${tone === 'danger' ? 'text-destructive' : ''}`}>
        {typeof value === 'number' ? formatNumber(value) : value}
      </p>
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </Card>
  )
  return to ? (
    <Link to={to} className="block rounded-xl outline-none focus-visible:ring-2 focus-visible:ring-ring">
      {body}
    </Link>
  ) : (
    body
  )
}

export const formatRate = (rate: number | null | undefined) => (rate == null ? '—' : `${formatNumber(rate)}%`)
