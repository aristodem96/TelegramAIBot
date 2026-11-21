import { useQuery } from '@tanstack/react-query'
import { Suspense, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { NavLink, Outlet } from 'react-router-dom'

import { api, unwrap } from '@/api/client'
import { useAuth } from '@/auth/store'
import { cn } from '@/lib/utils'
import { NotFoundPage } from '@/pages/NotFoundPage'

/** Sections of the admin area; `ownerOnly` ones are shown to the service owner only (the server checks it too). */
export const ADMIN_TABS = [
  { key: 'overview', path: '/admin/overview', ready: true, ownerOnly: false },
  { key: 'audit', path: '/admin/audit', ready: true, ownerOnly: false },
  { key: 'users', path: '/admin/users', ready: true, ownerOnly: false },
  { key: 'moderation', path: '/admin/moderation', ready: true, ownerOnly: false },
  { key: 'catalog', path: '/admin/catalog', ready: true, ownerOnly: false },
  { key: 'links', path: '/admin/links', ready: true, ownerOnly: false },
  { key: 'support', path: '/admin/support', ready: true, ownerOnly: false },
  { key: 'tasks', path: '/admin/tasks', ready: true, ownerOnly: true },
  { key: 'server', path: '/admin/server', ready: true, ownerOnly: true },
  { key: 'health', path: '/admin/health', ready: true, ownerOnly: true },
  { key: 'settings', path: '/admin/settings', ready: true, ownerOnly: false },
] as const

/** The admin area: only for `admin` and `owner` (the server checks the role on every call as well). */
export function AdminLayout() {
  const { t } = useTranslation()
  const { user } = useAuth()
  const isAdmin = user?.role === 'admin' || user?.role === 'owner'
  // Conversations with unseen live-support messages: a number on the "Support" tab (ADR-052).
  const support = useQuery({
    queryKey: ['admin', 'support', 'list', 1],
    enabled: isAdmin,
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/support/chats', { params: { query: { limit: 1 } } })),
    refetchInterval: 30_000,
  })
  if (!user || !isAdmin) return <NotFoundPage />
  const supportUnread = support.data?.unread_chats ?? 0
  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-semibold">{t('admin.title')}</h1>
        <p className="text-sm text-muted-foreground">{t('admin.subtitle')}</p>
      </div>
      <nav className="flex flex-wrap gap-1 border-b" aria-label={t('admin.title')}>
        {ADMIN_TABS.filter((tab) => !tab.ownerOnly || user.role === 'owner').map(({ key, path, ready }) =>
          ready ? (
            <NavLink
              key={key}
              to={path}
              className={({ isActive }) =>
                cn(
                  '-mb-px border-b-2 px-3 py-2 text-sm font-medium transition-colors',
                  isActive ? 'border-primary text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground',
                )
              }
            >
              {t(`admin.tabs.${key}`)}
              {key === 'support' && supportUnread > 0 && (
                <span className="ml-1.5 rounded-full bg-destructive px-1.5 text-xs text-white">{supportUnread}</span>
              )}
            </NavLink>
          ) : (
            <span key={key} aria-disabled="true" className="flex cursor-not-allowed items-center gap-2 px-3 py-2 text-sm text-muted-foreground/60">
              {t(`admin.tabs.${key}`)}
              <span className="rounded bg-muted px-1.5 py-0.5 text-[10px] uppercase">{t('common.soon')}</span>
            </span>
          ),
        )}
      </nav>
      <Suspense fallback={null}>
        <Outlet />
      </Suspense>
    </div>
  )
}

/** Pages of the service owner only (global tasks, ADR-036): others get "not found", as for the whole admin area. */
export function OwnerOnly({ children }: { children: ReactNode }) {
  const { user } = useAuth()
  return user?.role === 'owner' ? children : <NotFoundPage />
}
