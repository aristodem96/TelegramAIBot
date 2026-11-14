import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { LanguageSwitch } from '@/components/LanguageSwitch'
import { ThemeToggle } from '@/components/ThemeToggle'
import { usePublicPath } from '@/lib/usePublicPath'
import { LegalLinks } from '@/pages/legal/LegalPage'

/** Frame of the login / registration pages. */
export function AuthLayout({ children }: { children: ReactNode }) {
  const { t } = useTranslation()
  const to = usePublicPath()
  return (
    <div className="flex min-h-dvh flex-col">
      <header className="flex items-center gap-2 p-4">
        <Link to={to('home')} className="flex items-center gap-2 font-semibold">
          <img src="/favicon.svg" alt="" className="size-7" />
          {t('common.appName')}
        </Link>
        <div className="ml-auto flex items-center gap-2">
          <LanguageSwitch />
          <ThemeToggle />
        </div>
      </header>
      <main className="flex flex-1 items-start justify-center px-4 pb-12 sm:items-center">{children}</main>
      <footer className="px-4 pb-6 text-center text-xs text-muted-foreground">
        <LegalLinks />
        <p className="mt-2">{t('landing.disclaimer')}</p>
      </footer>
    </div>
  )
}
