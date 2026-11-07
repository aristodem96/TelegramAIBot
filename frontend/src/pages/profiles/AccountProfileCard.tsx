import { Loader2, UserCog } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { formatDateTime } from '@/lib/format'

import { useBatches } from './queries'
import { batchStatusVariant } from './state'

const SHOWN = 5

/** Profile changes that included this account, with a shortcut to change the profile again. */
export function AccountProfileCard({ accountId }: { accountId: number }) {
  const { t } = useTranslation()
  const batches = useBatches(SHOWN, 0, accountId)
  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div>
          <CardTitle>{t('profiles.accountCard')}</CardTitle>
          <CardDescription>{t('profiles.accountCardHint')}</CardDescription>
        </div>
        <Button asChild variant="outline" size="sm">
          <Link to={`/profiles/new?account=${accountId}`}>
            <UserCog />
            {t('profiles.changeProfile')}
          </Link>
        </Button>
      </CardHeader>
      <CardContent>
        {batches.isPending ? (
          <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
        ) : batches.data && batches.data.items.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('profiles.accountCardEmpty')}</p>
        ) : (
          <ul className="divide-y text-sm">
            {batches.data?.items.map((b) => (
              <li key={b.id} className="flex flex-wrap items-center gap-2 py-2">
                <Link to={`/profiles/${b.id}`} className="font-medium underline-offset-2 hover:underline">
                  {t('profiles.batchTitle', { id: b.id })}
                </Link>
                <Badge variant={batchStatusVariant[b.status]}>{t(`profiles.status.${b.status}`)}</Badge>
                {b.fields.map((f) => (
                  <Badge key={f} variant="muted">
                    {t(`profiles.field.${f}`)}
                  </Badge>
                ))}
                <span className="text-xs text-muted-foreground">{formatDateTime(b.created_at)}</span>
              </li>
            ))}
          </ul>
        )}
        {(batches.data?.total ?? 0) > SHOWN && (
          <p className="mt-2 text-xs text-muted-foreground">
            <Link to="/profiles" className="underline">
              {t('profiles.allChanges', { count: batches.data?.total })}
            </Link>
          </p>
        )}
      </CardContent>
    </Card>
  )
}
