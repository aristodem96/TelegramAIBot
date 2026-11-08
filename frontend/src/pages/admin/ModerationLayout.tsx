import { useTranslation } from 'react-i18next'
import { NavLink, Outlet } from 'react-router-dom'

import { cn } from '@/lib/utils'

/** Sub-sections of moderation; the rest appear as their roadmap steps are done. */
export const MODERATION_TABS = [
  { key: 'accounts', path: '/admin/moderation/accounts', ready: true },
  { key: 'posts', path: '/admin/moderation/posts', ready: true },
  { key: 'campaigns', path: '/admin/moderation/campaigns', ready: true },
  { key: 'publications', path: '/admin/moderation/publications', ready: true },
  { key: 'stop-words', path: '/admin/moderation/stop-words', ready: true },
] as const

export function ModerationLayout() {
  const { t } = useTranslation()
  return (
    <div className="flex flex-col gap-4">
      <nav className="flex flex-wrap gap-1" aria-label={t('admin.tabs.moderation')}>
        {MODERATION_TABS.map(({ key, path }) => (
          <NavLink
            key={key}
            to={path}
            className={({ isActive }) =>
              cn(
                'rounded-md px-3 py-1.5 text-sm font-medium transition-colors',
                isActive ? 'bg-accent text-accent-foreground' : 'text-muted-foreground hover:bg-accent/50',
              )
            }
          >
            {t(`admin.moderation.${key}`)}
          </NavLink>
        ))}
      </nav>
      <Outlet />
    </div>
  )
}
