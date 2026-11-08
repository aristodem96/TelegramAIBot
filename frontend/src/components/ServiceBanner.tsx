import { Megaphone, Wrench } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { Alert } from '@/components/ui/alert'
import { pickText, useServiceStatus } from '@/pages/admin/queries'

/** What the owner wants every user to see: the maintenance notice and the announcement. */
export function ServiceBanner() {
  const { t, i18n } = useTranslation()
  const status = useServiceStatus().data
  if (!status || (!status.maintenance && !status.announcement)) return null
  const note = status.maintenance ? pickText(status.maintenance.text, i18n.language) : ''
  const announcement = status.announcement ? pickText(status.announcement.text, i18n.language) : ''
  return (
    <div className="mb-4 flex flex-col gap-2">
      {status.maintenance && (
        <Alert variant="error" className="flex items-start gap-2">
          <Wrench className="mt-0.5 size-4 shrink-0" aria-hidden />
          <span>{note || t('service.maintenance')}</span>
        </Alert>
      )}
      {status.announcement && announcement && (
        <Alert variant={status.announcement.level === 'warning' ? 'error' : 'info'} className="flex items-start gap-2">
          <Megaphone className="mt-0.5 size-4 shrink-0" aria-hidden />
          <span>{announcement}</span>
        </Alert>
      )}
    </div>
  )
}
