import { useTranslation } from 'react-i18next'

import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { formatDateTime } from '@/lib/format'

import type { AuditEntry } from './queries'

/** The latest audit entries about one object (what admins did with it). */
export function AuditList({ entries }: { entries: AuditEntry[] }) {
  const { t } = useTranslation()
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('admin.user.recentAudit')}</CardTitle>
      </CardHeader>
      <CardContent>
        {entries.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('admin.audit.none')}</p>
        ) : (
          <ul className="flex flex-col divide-y text-sm">
            {entries.map((e) => (
              <li key={e.id} className="flex flex-wrap gap-x-3 gap-y-0.5 py-2">
                <span className="w-40 text-muted-foreground">{formatDateTime(e.created_at)}</span>
                <span className="font-mono text-xs">{e.action}</span>
                <span className="text-muted-foreground">{e.actor_email ?? t('admin.audit.system')}</span>
                {typeof e.data?.reason === 'string' && <span className="basis-full text-muted-foreground">{e.data.reason}</span>}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  )
}
