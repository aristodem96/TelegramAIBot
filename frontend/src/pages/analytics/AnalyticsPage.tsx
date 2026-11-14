import { useTranslation } from 'react-i18next'
import { Navigate, NavLink, useParams } from 'react-router-dom'

import { cn } from '@/lib/utils'

import { AccountsTab } from './AccountsTab'
import { CampaignsTab } from './CampaignsTab'
import { ChatsTab } from './ChatsTab'
import { ErrorsTab } from './ErrorsTab'
import { FilterBar } from './FilterBar'
import { LimitsTab } from './LimitsTab'
import { ExportMenu } from './level'
import { usePeriod } from './period'

const TABS = ['accounts', 'chats', 'campaigns', 'errors', 'limits'] as const
type Tab = (typeof TABS)[number]

export function AnalyticsPage() {
  const { t } = useTranslation()
  const { tab } = useParams()
  const period = usePeriod()
  if (!TABS.includes(tab as Tab)) return <Navigate to={period.keep('/analytics/accounts')} replace />

  return (
    <div className="flex flex-col gap-4">
      <div>
        <h1 className="text-2xl font-semibold">{t('nav.analytics')}</h1>
        <p className="text-sm text-muted-foreground">{t('analytics.subtitle')}</p>
      </div>
      <FilterBar period={period} />
      <ExportMenu query={period.query} current={tab ?? ''} />
      <nav className="flex gap-1 overflow-x-auto border-b" aria-label={t('analytics.sections')}>
        {TABS.map((key) => (
          <NavLink
            key={key}
            to={period.keep(`/analytics/${key}`)}
            className={({ isActive }) =>
              cn(
                '-mb-px border-b-2 px-3 py-2 text-sm font-medium whitespace-nowrap',
                isActive ? 'border-primary text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground',
              )
            }
          >
            {t(`analytics.tabs.${key}`)}
          </NavLink>
        ))}
      </nav>
      {tab === 'accounts' && <AccountsTab period={period} />}
      {tab === 'chats' && <ChatsTab period={period} />}
      {tab === 'campaigns' && <CampaignsTab period={period} />}
      {tab === 'errors' && <ErrorsTab period={period} />}
      {tab === 'limits' && <LimitsTab period={period} />}
    </div>
  )
}
