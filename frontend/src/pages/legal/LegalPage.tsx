import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { LanguageSwitch } from '@/components/LanguageSwitch'
import { ThemeToggle } from '@/components/ThemeToggle'
import { CONTACT_EMAIL, LEGAL, UPDATED, type LegalDoc, type LegalLang } from './texts'

function legalLang(language: string | undefined): LegalLang {
  const code = (language ?? '').slice(0, 2)
  return code === 'en' || code === 'ru' ? code : 'uk'
}

/** Links to the terms and the privacy policy, for the footers of the public pages. */
export function LegalLinks({ className }: { className?: string }) {
  const { t } = useTranslation()
  return (
    <nav className={className}>
      <Link to="/terms" className="underline-offset-4 hover:text-foreground hover:underline">
        {t('legal.terms')}
      </Link>
      <span aria-hidden> · </span>
      <Link to="/privacy" className="underline-offset-4 hover:text-foreground hover:underline">
        {t('legal.privacy')}
      </Link>
      <span aria-hidden> · </span>
      <a href={`mailto:${CONTACT_EMAIL}`} className="underline-offset-4 hover:text-foreground hover:underline">
        {CONTACT_EMAIL}
      </a>
    </nav>
  )
}

/** Public page with the terms of service or the privacy policy: open to everyone, logged in or not. */
export function LegalPage({ doc }: { doc: LegalDoc }) {
  const { t, i18n } = useTranslation()
  const text = LEGAL[legalLang(i18n.resolvedLanguage ?? i18n.language)][doc]

  useEffect(() => {
    const previous = document.title
    document.title = `${text.title} — ${t('common.appName')}`
    window.scrollTo?.(0, 0)
    return () => {
      document.title = previous
    }
  }, [text.title, t])

  return (
    <div className="flex min-h-dvh flex-col">
      <header className="border-b">
        <div className="mx-auto flex max-w-3xl items-center gap-2 p-4">
          <Link to="/" className="flex items-center gap-2 font-semibold">
            <img src="/favicon.svg" alt="" className="size-7" />
            {t('common.appName')}
          </Link>
          <div className="ml-auto flex items-center gap-2">
            <LanguageSwitch />
            <ThemeToggle />
          </div>
        </div>
      </header>

      <main className="mx-auto w-full max-w-3xl flex-1 px-4 py-10">
        <h1 className="text-3xl font-bold tracking-tight">{text.title}</h1>
        <p className="mt-2 text-sm text-muted-foreground">{t('legal.updated', { date: UPDATED })}</p>

        {text.sections.map((section) => (
          <section key={section.h} className="mt-8">
            <h2 className="text-lg font-semibold">{section.h}</h2>
            {section.p.length > 1 ? (
              <ul className="mt-3 list-disc space-y-2 pl-5 text-muted-foreground">
                {section.p.map((p) => (
                  <li key={p}>{p}</li>
                ))}
              </ul>
            ) : (
              <p className="mt-3 text-muted-foreground">{section.p[0]}</p>
            )}
          </section>
        ))}

        <section className="mt-8">
          <h2 className="text-lg font-semibold">{t('legal.contactTitle')}</h2>
          <p className="mt-3 text-muted-foreground">
            {t('legal.contactText')}{' '}
            <a href={`mailto:${CONTACT_EMAIL}`} className="text-foreground underline underline-offset-4">
              {CONTACT_EMAIL}
            </a>
          </p>
        </section>

        <p className="mt-10">
          <Link to="/" className="text-sm text-primary underline-offset-4 hover:underline">
            ← {t('legal.home')}
          </Link>
        </p>
      </main>

      <footer className="border-t px-4 py-6 text-center text-xs text-muted-foreground">
        <LegalLinks />
        <p className="mt-2">{t('landing.disclaimer')}</p>
      </footer>
    </div>
  )
}
