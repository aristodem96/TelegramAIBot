import { useTranslation } from 'react-i18next'
import { NavLink, useLocation } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { useAuth } from '@/auth/store'
import { Alert } from '@/components/ui/alert'
import { Card } from '@/components/ui/card'
import { cn } from '@/lib/utils'

import { ChatsList } from './ChatsList'
import { FoldersTab } from './FoldersTab'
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

const TABS = [
  { key: 'groups', path: '/chats' },
  { key: 'folders', path: '/chats/folders' },
] as const

/** "Chats and groups": the groups of the accounts and, as a separate tab, their folders (ADR-041). */
export function ChatsPage() {
  const { t } = useTranslation()
  const folders = useLocation().pathname.replace(/\/+$/, '').endsWith('/folders')
  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-2xl font-semibold">{t('nav.chats')}</h1>
      <nav className="flex gap-1 overflow-x-auto border-b" aria-label={t('chats.sections')}>
        {TABS.map((tab) => (
          <NavLink
            key={tab.key}
            to={tab.path}
            end
            className={({ isActive }) =>
              cn(
                '-mb-px border-b-2 px-3 py-2 text-sm font-medium whitespace-nowrap',
                isActive ? 'border-primary text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground',
              )
            }
          >
            {t(`chats.tabs.${tab.key}`)}
          </NavLink>
        ))}
      </nav>
      {folders ? (
        <FoldersTab />
      ) : (
        <>
          <AutoLeaveCard />
          <ChatsList />
        </>
      )}
    </div>
  )
}
