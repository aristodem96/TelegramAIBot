import { useTranslation } from 'react-i18next'

import { formatDateTime } from '@/lib/format'

import { Amounts, Glyph } from './activity'
import { Section, useDuration } from './common'
import type { Incident } from './queries'

/** Every incident of the account with what it did in the 10 minutes, hour, six hours, day and week before it. */
export function IncidentsCard({ incidents }: { incidents: Incident[] }) {
  const { t } = useTranslation()
  const duration = useDuration()
  return (
    <Section title={t('analytics.limits.incidentsTitle')} hint={t('analytics.limits.incidentsHint')}>
      {incidents.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('analytics.limits.noIncidents')}</p>
      ) : (
        <div className="overflow-x-auto rounded-md border">
          <table className="w-full min-w-[80rem] text-sm">
            <thead className="bg-card text-left text-xs text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">{t('analytics.limits.cols.when')}</th>
                <th className="px-3 py-2 font-medium">{t('analytics.limits.cols.what')}</th>
                <th className="px-3 py-2 font-medium">{t('analytics.limits.cols.before10m')}</th>
                <th className="px-3 py-2 font-medium">{t('analytics.limits.cols.before1h')}</th>
                <th className="px-3 py-2 font-medium">{t('analytics.limits.cols.before6h')}</th>
                <th className="px-3 py-2 font-medium">{t('analytics.limits.cols.before24h')}</th>
                <th className="px-3 py-2 font-medium">{t('analytics.limits.cols.before7d')}</th>
                <th className="px-3 py-2 font-medium">{t('analytics.limits.cols.peak')}</th>
                <th className="px-3 py-2 font-medium">{t('analytics.limits.cols.run')}</th>
                <th className="px-3 py-2 font-medium">{t('analytics.limits.cols.since')}</th>
              </tr>
            </thead>
            <tbody>
              {incidents.map((i) => (
                <tr key={`${i.kind}-${i.at}`} className="border-t align-top">
                  <td className="px-3 py-2 whitespace-nowrap">{formatDateTime(i.at)}</td>
                  <td className="px-3 py-2">
                    <span className="flex items-center gap-1.5 font-medium">
                      <Glyph kind={i.kind} />
                      {t(`analytics.limits.kind.${i.kind}`)}
                    </span>
                    <span className="block text-xs text-muted-foreground">
                      {[
                        i.during ? t('analytics.limits.during', { what: t(`analytics.limits.duringKind.${i.during}`, { defaultValue: i.during }) }) : null,
                        i.seconds ? t('analytics.limits.wait', { time: duration(i.seconds) }) : null,
                        i.repeats ? t('analytics.limits.repeats', { n: i.repeats }) : null,
                      ]
                        .filter(Boolean)
                        .join(' · ')}
                    </span>
                  </td>
                  <td className="px-3 py-2">
                    <Amounts amounts={i.before_10m} />
                  </td>
                  <td className="px-3 py-2">
                    <Amounts amounts={i.before_1h} />
                  </td>
                  <td className="px-3 py-2">
                    <Amounts amounts={i.before_6h} />
                  </td>
                  <td className="px-3 py-2">
                    <Amounts amounts={i.before_24h} />
                  </td>
                  <td className="px-3 py-2">
                    <Amounts amounts={i.before_7d} />
                  </td>
                  <td className="px-3 py-2 tabular-nums">{i.peak_1h || '—'}</td>
                  <td className="px-3 py-2 whitespace-nowrap">
                    {i.run_actions > 0 ? t('analytics.limits.runValue', { n: i.run_actions, time: duration(i.run_minutes * 60) }) : '—'}
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap">
                    {i.hours_since_previous === null ? t('analytics.limits.first') : t('analytics.limits.hours', { n: i.hours_since_previous })}
                    <span className="block text-xs text-muted-foreground">{t('analytics.limits.age', { n: i.account_age_days })}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Section>
  )
}
