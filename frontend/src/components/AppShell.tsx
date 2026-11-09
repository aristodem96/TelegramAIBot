import { Lock, LogOut, Menu, X } from 'lucide-react'
import { Suspense, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { NavLink, Outlet, useLocation } from 'react-router-dom'

import { logout, useAuth } from '@/auth/store'
import { LanguageSwitch } from '@/components/LanguageSwitch'
import { ServiceBanner } from '@/components/ServiceBanner'
import { SubscriptionBanner } from '@/components/SubscriptionBanner'
import { ThemeToggle } from '@/components/ThemeToggle'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { NAV } from '@/nav'
import { useProblemSummary } from '@/pages/analytics/problems'
import { useCatalogOpen } from '@/pages/catalog/CatalogPage'

function NavList({ onNavigate }: { onNavigate?: () => void }) {
  const { t } = useTranslation()
  const { user } = useAuth()
  const problems = useProblemSummary().data
  const catalogOpen = useCatalogOpen()
  const items = NAV.filter((item) => !item.roles || (user !== null && (item.roles as string[]).includes(user.role)))
  return (
    <nav className="flex flex-col gap-1 p-3" aria-label={t('common.menu')}>
      {items.map(({ key, path, icon: Icon, ready }) =>
        ready ? (
          <NavLink
            key={key}
            to={path}
            end={path === '/'}
            onClick={onNavigate}
            className={({ isActive }) =>
              cn(
                'flex items-center gap-3 rounded-md px-3 py-2 text-sm font-medium transition-colors hover:bg-accent',
                isActive && 'bg-accent text-accent-foreground',
              )
            }
          >
            <Icon className="size-4" aria-hidden />
            <span className="flex-1">{t(`nav.${key}`)}</span>
            {key === 'catalog' && !catalogOpen && <Lock className="size-3.5 text-muted-foreground" aria-label={t('catalog.lockedTitle')} />}
            {key === 'dashboard' && problems && problems.total > 0 && (
              <span
                className={cn('rounded-full px-1.5 py-0.5 text-[10px] font-semibold text-white', problems.critical > 0 ? 'bg-destructive' : 'bg-amber-600')}
                aria-label={t('problems.badge', { count: problems.total })}
              >
                {problems.total}
              </span>
            )}
          </NavLink>
        ) : (
          <span
            key={key}
            aria-disabled="true"
            className="flex cursor-not-allowed items-center gap-3 rounded-md px-3 py-2 text-sm text-muted-foreground/70"
          >
            <Icon className="size-4" aria-hidden />
            <span className="flex-1">{t(`nav.${key}`)}</span>
            <span className="rounded bg-muted px-1.5 py-0.5 text-[10px] uppercase">{t('common.soon')}</span>
          </span>
        ),
      )}
    </nav>
  )
}

/** Sidebar on wide screens, a slide-over menu on phones and tablets. */
export function AppShell() {
  const { t } = useTranslation()
  const { user } = useAuth()
  const [open, setOpen] = useState(false)
  const location = useLocation()

  useEffect(() => setOpen(false), [location.pathname])

  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[16rem_1fr]">
      <aside className="hidden border-r bg-card lg:block">
        <div className="flex h-14 items-center px-6 font-semibold">{t('common.appName')}</div>
        <NavList />
      </aside>

      {open && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <button
            type="button"
            aria-label={t('common.menu')}
            className="absolute inset-0 bg-black/50"
            onClick={() => setOpen(false)}
          />
          <aside className="absolute inset-y-0 left-0 w-72 max-w-[85vw] overflow-y-auto border-r bg-card">
            <div className="flex h-14 items-center justify-between px-6 font-semibold">
              {t('common.appName')}
              <Button variant="ghost" size="icon" className="size-9" onClick={() => setOpen(false)}>
                <X />
                <span className="sr-only">{t('common.menu')}</span>
              </Button>
            </div>
            <NavList onNavigate={() => setOpen(false)} />
          </aside>
        </div>
      )}

      <div className="flex min-w-0 flex-col">
        <header className="sticky top-0 z-30 flex h-14 items-center gap-2 border-b bg-background/90 px-4 backdrop-blur">
          <Button variant="ghost" size="icon" className="size-9 lg:hidden" onClick={() => setOpen(true)}>
            <Menu />
            <span className="sr-only">{t('common.menu')}</span>
          </Button>
          <div className="flex-1" />
          <span className="hidden max-w-48 truncate text-sm text-muted-foreground sm:inline">{user?.email}</span>
          <LanguageSwitch />
          <ThemeToggle />
          <Button variant="ghost" size="sm" onClick={() => void logout()}>
            <LogOut />
            <span className="hidden sm:inline">{t('common.logout')}</span>
            <span className="sr-only sm:hidden">{t('common.logout')}</span>
          </Button>
        </header>
        <main className="mx-auto w-full max-w-5xl flex-1 p-4 sm:p-6">
          <ServiceBanner />
          <SubscriptionBanner />
          {/* A page's code is loaded on first visit: the menu stays on screen meanwhile. */}
          <Suspense fallback={<p className="text-sm text-muted-foreground" role="status">{t('common.loading')}</p>}>
            <Outlet />
          </Suspense>
        </main>
      </div>
    </div>
  )
}
