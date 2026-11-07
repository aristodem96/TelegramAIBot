import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { useAuth } from '@/auth/store'
import { Alert } from '@/components/ui/alert'
import { Card } from '@/components/ui/card'

import { ChatsList } from './ChatsList'
import { useAutoLeave } from './queries'

/** ADR-021: leaving groups where writing is forbidden happens only when the owner turned it on. */
function AutoLeaveCard() {
  const { t } = useTranslation()
  const { user } = useAuth()
  const setting = useAutoLeave()
  return (
    <Card className="p-4">
      <label className="flex items-start gap-3 text-sm">
        <input
          type="checkbox"
          className="mt-0.5 size-4 accent-primary"
          checked={user?.auto_leave_forbidden_chats ?? false}
          disabled={!user || setting.isPending}
          onChange={(e) => setting.mutate(e.target.checked)}
        />
        <span>
          <span className="font-medium">{t('chats.autoLeave')}</span>
          <span className="block text-xs text-muted-foreground">{t('chats.autoLeaveHint')}</span>
        </span>
      </label>
      {setting.error && <Alert className="mt-3">{errorMessage(t, setting.error)}</Alert>}
    </Card>
  )
}

export function ChatsPage() {
  const { t } = useTranslation()
  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-2xl font-semibold">{t('nav.chats')}</h1>
      <AutoLeaveCard />
      <ChatsList />
    </div>
  )
}
