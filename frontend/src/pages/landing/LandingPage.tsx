import {
  ArrowRight,
  BarChart3,
  Bot,
  CalendarClock,
  Cloud,
  DatabaseBackup,
  ChevronDown,
  Check,
  Compass,
  Crown,
  FolderPlus,
  KeyRound,
  LibraryBig,
  LifeBuoy,
  MessageCircle,
  MessagesSquare,
  Monitor,
  MonitorSmartphone,
  MoonStar,
  RefreshCw,
  Send,
  ShieldCheck,
  Sparkles,
  Users,
  Wallet,
  X,
  type LucideIcon,
} from 'lucide-react'
import { type MouseEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { useAuth } from '@/auth/store'
import { LanguageSwitch } from '@/components/LanguageSwitch'
import { ThemeToggle } from '@/components/ThemeToggle'
import { buttonVariants } from '@/components/ui/button'
import { usePublicPath } from '@/lib/usePublicPath'
import { cn } from '@/lib/utils'
import { LegalLinks } from '@/pages/legal/LegalPage'
import { HeroPreview } from './HeroPreview'
import { Pricing } from './Pricing'
import { Reveal } from './Reveal'

const FEATURES: { key: string; icon: LucideIcon }[] = [
  { key: 'f1', icon: Send },
  { key: 'f2', icon: Sparkles },
  { key: 'f3', icon: CalendarClock },
  { key: 'f4', icon: FolderPlus },
  { key: 'f5', icon: Users },
  { key: 'f6', icon: BarChart3 },
  { key: 'f7', icon: Bot },
  { key: 'f8', icon: LibraryBig },
  { key: 'f9', icon: KeyRound },
  { key: 'f10', icon: MessageCircle },
  { key: 'f11', icon: Crown },
  { key: 'f12', icon: LifeBuoy },
]
// The six directions of the ecosystem, equal in weight: the product is more than auto-posting or a group search.
const PILLARS: { key: string; icon: LucideIcon }[] = [
  { key: 'v1', icon: KeyRound },
  { key: 'v2', icon: Compass },
  { key: 'v3', icon: Sparkles },
  { key: 'v4', icon: MessagesSquare },
  { key: 'v5', icon: Users },
  { key: 'v6', icon: BarChart3 },
]
const STEPS = ['s1', 's2', 's3', 's4'] as const
const SAFETY = ['p1', 'p2', 'p3', 'p4', 'p5', 'p6'] as const
const QUESTIONS = ['qc1', 'qc2', 'q7', 'qc3', 'q1', 'q2', 'q3', 'q4', 'q8', 'q5', 'q6', 'q9', 'q10'] as const
const PREMIUM_STEPS = ['s1', 's2', 's3', 's4'] as const
const PREMIUM_POINTS = ['b1', 'b2'] as const
const WHY = ['w9', 'w1', 'w2', 'w3', 'w4', 'w5', 'w6', 'w8'] as const
const TRUST = ['tg', 'cloud', 'ai', 'crypto', 'lang'] as const

// The cloud is the main difference from the usual desktop software for Telegram (owner, 2026-11-19).
const CLOUD: { key: string; icon: LucideIcon }[] = [
  { key: 'c1', icon: MonitorSmartphone },
  { key: 'c2', icon: MoonStar },
  { key: 'c3', icon: RefreshCw },
  { key: 'c4', icon: DatabaseBackup },
]
const CLOUD_ROWS = ['r1', 'r2', 'r3', 'r4', 'r5'] as const

/** Moves the glow of a card to the pointer. */
function track(e: MouseEvent<HTMLElement>) {
  const rect = e.currentTarget.getBoundingClientRect()
  e.currentTarget.style.setProperty('--mx', `${e.clientX - rect.left}px`)
  e.currentTarget.style.setProperty('--my', `${e.clientY - rect.top}px`)
}

function SectionTitle({ title, subtitle }: { title: string; subtitle: string }) {
  return (
    <Reveal className="mx-auto max-w-2xl text-center">
      <h2 className="text-3xl font-bold tracking-tight sm:text-4xl">{title}</h2>
      <p className="mt-3 text-muted-foreground">{subtitle}</p>
    </Reveal>
  )
}

/** The public home page (`/` for a visitor who is not logged in, ADR-032). */
export function LandingPage() {
  const { t } = useTranslation()
  const to = usePublicPath()
  const { status } = useAuth()
  // The title, description and the rest of the <head> are the page's own (lib/seo.ts), written at the build.

  return (
    <div className="relative min-h-dvh overflow-x-clip">
      <header className="sticky top-0 z-30 border-b bg-background/75 backdrop-blur-lg">
        <div className="mx-auto flex h-16 max-w-6xl items-center gap-4 px-4">
          <Link to={to('home')} className="flex items-center gap-2 font-semibold">
            <img src="/favicon.svg" alt="" className="size-7" />
            <span className="hidden sm:inline">{t('common.appName')}</span>
          </Link>
          <nav className="ml-6 hidden items-center gap-6 text-sm text-muted-foreground md:flex">
            {(['cloud', 'features', 'how', 'pricing', 'faq'] as const).map((id) => (
              <a key={id} href={`#${id}`} className="transition-colors hover:text-foreground">
                {t(`landing.nav.${id}`)}
              </a>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-2">
            <LanguageSwitch />
            <span className="hidden sm:block">
              <ThemeToggle />
            </span>
            {status === 'authenticated' ? (
              <Link to="/" className={buttonVariants({ size: 'sm' })}>
                {t('seo.openPanel')}
              </Link>
            ) : (
              <>
                <Link to={to('login')} className={buttonVariants({ variant: 'ghost', size: 'sm' })}>
                  {t('landing.nav.login')}
                </Link>
                <Link to={to('register')} className={buttonVariants({ size: 'sm' })}>
                  {t('landing.nav.register')}
                </Link>
              </>
            )}
          </div>
        </div>
      </header>

      <main>
        <section className="relative isolate overflow-hidden px-4 pt-14 pb-20 sm:pt-20 sm:pb-28">
          <div className="lp-fade absolute inset-0 -z-10 overflow-hidden" aria-hidden>
            <div className="lp-grid absolute inset-0" />
            <div className="lp-blob -top-24 -left-24 size-96 bg-primary" />
            <div className="lp-blob top-40 -right-20 size-80 bg-violet-500" style={{ animationDelay: '-6s' }} />
            <div className="lp-blob bottom-0 left-1/3 size-72 bg-cyan-400" style={{ animationDelay: '-12s' }} />
          </div>

          <div className="mx-auto grid max-w-6xl grid-cols-1 items-center gap-14 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
            <div className="text-center lg:text-left">
              <p className="lp-pop inline-flex items-center gap-2 rounded-full border bg-card/70 px-3.5 py-1 text-xs font-medium backdrop-blur">
                <Sparkles className="size-3.5 text-primary" />
                {t('landing.hero.badge')}
              </p>
              <h1 className="lp-pop mt-6 text-4xl font-extrabold tracking-tight text-balance sm:text-5xl lg:text-6xl" style={{ animationDelay: '0.1s' }}>
                {t('landing.hero.title')} <span className="lp-gradient-text">{t('landing.hero.accent')}</span>
              </h1>
              <p className="lp-pop mx-auto mt-6 max-w-xl text-lg text-pretty text-muted-foreground lg:mx-0" style={{ animationDelay: '0.2s' }}>
                {t('landing.hero.subtitle')}
              </p>
              <div className="lp-pop mt-8 flex flex-col items-center gap-3 sm:flex-row sm:justify-center lg:justify-start" style={{ animationDelay: '0.3s' }}>
                <Link to={to('register')} className={cn(buttonVariants({ size: 'lg' }), 'group h-12 px-7 text-base shadow-lg shadow-primary/30')}>
                  {t('landing.hero.cta')}
                  <ArrowRight className="transition-transform group-hover:translate-x-1" />
                </Link>
                <a href="#how" className={cn(buttonVariants({ variant: 'outline', size: 'lg' }), 'h-12 px-7 text-base')}>
                  {t('landing.hero.secondary')}
                </a>
              </div>
              <p className="lp-pop mt-4 text-sm text-muted-foreground" style={{ animationDelay: '0.4s' }}>
                {t('landing.hero.note')}
              </p>
              <p className="mt-2 text-xs text-muted-foreground">{t('landing.disclaimer')}</p>
            </div>
            <HeroPreview />
          </div>

          <ul className="mx-auto mt-16 flex max-w-4xl flex-wrap items-center justify-center gap-x-10 gap-y-3 text-sm text-muted-foreground">
            {TRUST.map((key) => (
              <li key={key} className="flex items-center gap-2">
                <span className="size-1.5 rounded-full bg-primary" />
                {t(`landing.trust.${key}`)}
              </li>
            ))}
          </ul>
        </section>

        <section id="cloud" className="scroll-mt-20 px-4 pb-20 sm:pb-28">
          <div className="mx-auto max-w-6xl">
            <Reveal className="mx-auto max-w-3xl text-center">
              <span className="mx-auto flex size-12 items-center justify-center rounded-xl bg-gradient-to-br from-primary to-violet-500 text-primary-foreground shadow-md shadow-primary/25">
                <Cloud className="size-6" />
              </span>
              <h2 className="mt-5 text-3xl font-bold tracking-tight text-balance sm:text-4xl">{t('landing.cloud.title')}</h2>
              <p className="mt-3 text-pretty text-muted-foreground">{t('landing.cloud.subtitle')}</p>
            </Reveal>
            <div className="mt-10 grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
              {CLOUD.map(({ key, icon: Icon }, index) => (
                <Reveal key={key} delay={index * 100} className="h-full">
                  <div onMouseMove={track} className="lp-spot h-full rounded-2xl border bg-card p-6">
                    <span className="flex size-11 items-center justify-center rounded-xl bg-primary/10 text-primary">
                      <Icon className="size-5" />
                    </span>
                    <h3 className="mt-4 text-lg font-semibold">{t(`landing.cloud.${key}.t`)}</h3>
                    <p className="mt-2 text-sm leading-relaxed text-muted-foreground">{t(`landing.cloud.${key}.d`)}</p>
                  </div>
                </Reveal>
              ))}
            </div>
            <Reveal className="mt-8">
              <div className="overflow-hidden rounded-2xl border bg-card">
                <div className="grid grid-cols-2 border-b bg-muted/50 text-sm font-semibold sm:grid-cols-[1fr_1.2fr_1.2fr]">
                  <span className="hidden px-5 py-3 text-muted-foreground sm:block">{t('landing.cloud.compare')}</span>
                  <span className="flex items-center gap-2 px-5 py-3 text-muted-foreground">
                    <Monitor className="size-4" aria-hidden />
                    {t('landing.cloud.desktop')}
                  </span>
                  <span className="flex items-center gap-2 px-5 py-3 text-primary">
                    <Cloud className="size-4" aria-hidden />
                    {t('landing.cloud.ours')}
                  </span>
                </div>
                <ul className="divide-y">
                  {CLOUD_ROWS.map((key) => (
                    <li key={key} className="grid grid-cols-2 text-sm sm:grid-cols-[1fr_1.2fr_1.2fr]">
                      <span className="col-span-2 px-5 pt-3 font-medium sm:col-span-1 sm:py-3">{t(`landing.cloud.${key}.label`)}</span>
                      <span className="flex items-start gap-2 px-5 py-3 text-muted-foreground">
                        <X className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden />
                        {t(`landing.cloud.${key}.desktop`)}
                      </span>
                      <span className="flex items-start gap-2 px-5 py-3">
                        <Check className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden />
                        {t(`landing.cloud.${key}.ours`)}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            </Reveal>
          </div>
        </section>

        <section id="value" className="scroll-mt-20 px-4 pb-4 sm:pb-8">
          <div className="mx-auto max-w-6xl">
            <SectionTitle title={t('landing.value.title')} subtitle={t('landing.value.subtitle')} />
            <div className="mt-10 grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
              {PILLARS.map(({ key, icon: Icon }, index) => (
                <Reveal key={key} delay={(index % 3) * 100} className="h-full">
                  <div onMouseMove={track} className="lp-spot h-full rounded-2xl border bg-card p-6">
                    <span className="flex size-11 items-center justify-center rounded-xl bg-gradient-to-br from-primary to-violet-500 text-primary-foreground shadow-md shadow-primary/25">
                      <Icon className="size-5" />
                    </span>
                    <h3 className="mt-4 text-lg font-semibold">{t(`landing.value.${key}.t`)}</h3>
                    <p className="mt-2 text-sm leading-relaxed text-muted-foreground">{t(`landing.value.${key}.d`)}</p>
                  </div>
                </Reveal>
              ))}
            </div>
          </div>
        </section>

        <section id="features" className="scroll-mt-20 px-4 py-20 sm:py-28">
          <div className="mx-auto max-w-6xl">
            <SectionTitle title={t('landing.features.title')} subtitle={t('landing.features.subtitle')} />
            <div className="mt-12 grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
              {FEATURES.map(({ key, icon: Icon }, index) => (
                <Reveal key={key} delay={(index % 3) * 100} className="h-full">
                  <div onMouseMove={track} className="lp-spot h-full rounded-2xl border bg-card p-6">
                    <span className="flex size-11 items-center justify-center rounded-xl bg-primary/10 text-primary">
                      <Icon className="size-5" />
                    </span>
                    <h3 className="mt-4 text-lg font-semibold">{t(`landing.features.${key}.t`)}</h3>
                    <p className="mt-2 text-sm leading-relaxed text-muted-foreground">{t(`landing.features.${key}.d`)}</p>
                  </div>
                </Reveal>
              ))}
            </div>
          </div>
        </section>

        <section id="premium" className="scroll-mt-20 px-4 pb-20 sm:pb-28">
          <Reveal className="mx-auto max-w-6xl overflow-hidden rounded-3xl border bg-gradient-to-br from-primary/10 via-card to-violet-500/10 p-6 sm:p-10">
            <div className="grid gap-10 lg:grid-cols-[1.1fr_1fr] lg:items-center">
              <div>
                <span className="inline-flex items-center gap-1.5 rounded-full bg-primary px-3 py-1 text-xs font-semibold text-primary-foreground">
                  <Crown className="size-3.5" />
                  {t('landing.premium.badge')}
                </span>
                <h2 className="mt-4 text-3xl font-bold tracking-tight text-balance sm:text-4xl">{t('landing.premium.title')}</h2>
                <p className="mt-3 text-muted-foreground">{t('landing.premium.subtitle')}</p>
                <ul className="mt-6 flex flex-col gap-4">
                  {PREMIUM_POINTS.map((key) => (
                    <li key={key} className="flex items-start gap-3">
                      <Check className="mt-0.5 size-5 shrink-0 text-primary" />
                      <span>
                        <strong className="block font-semibold">{t(`landing.premium.${key}.t`)}</strong>
                        <span className="text-sm text-muted-foreground">{t(`landing.premium.${key}.d`)}</span>
                      </span>
                    </li>
                  ))}
                </ul>
                <Link to={to('register')} className={cn(buttonVariants({ size: 'lg' }), 'mt-8')}>
                  {t('landing.premium.cta')}
                  <ArrowRight />
                </Link>
              </div>
              <ol className="flex flex-col gap-3">
                {PREMIUM_STEPS.map((key, index) => (
                  <li key={key} className="flex gap-4 rounded-2xl border bg-card/80 p-4">
                    <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-primary to-violet-500 font-bold text-primary-foreground">
                      {index + 1}
                    </span>
                    <span>
                      <strong className="block font-semibold">{t(`landing.premium.${key}.t`)}</strong>
                      <span className="text-sm text-muted-foreground">{t(`landing.premium.${key}.d`)}</span>
                    </span>
                  </li>
                ))}
              </ol>
            </div>
          </Reveal>
        </section>

        <section id="how" className="scroll-mt-20 bg-muted/40 px-4 py-20 sm:py-28">
          <div className="mx-auto max-w-5xl">
            <SectionTitle title={t('landing.how.title')} subtitle={t('landing.how.subtitle')} />
            <ol className="relative mt-14 grid gap-8 md:grid-cols-4">
              <div className="absolute top-6 right-[12.5%] left-[12.5%] hidden h-px bg-gradient-to-r from-transparent via-border to-transparent md:block" aria-hidden />
              {STEPS.map((key, index) => (
                <li key={key}>
                  <Reveal delay={index * 140} className="flex flex-col items-center text-center">
                    <span className="relative z-10 flex size-12 items-center justify-center rounded-full bg-gradient-to-br from-primary to-violet-500 text-lg font-bold text-primary-foreground shadow-lg shadow-primary/30">
                      {index + 1}
                    </span>
                    <h3 className="mt-4 font-semibold">{t(`landing.how.${key}.t`)}</h3>
                    <p className="mt-1.5 text-sm text-muted-foreground">{t(`landing.how.${key}.d`)}</p>
                  </Reveal>
                </li>
              ))}
            </ol>
          </div>
        </section>

        <section id="why" className="scroll-mt-20 px-4 py-20 sm:py-28">
          <div className="mx-auto max-w-6xl">
            <SectionTitle title={t('landing.why.title')} subtitle={t('landing.why.subtitle')} />
            <div className="mt-12 grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
              {WHY.map((key, index) => (
                <Reveal key={key} delay={(index % 4) * 90} className="h-full">
                  <div onMouseMove={track} className="lp-spot h-full rounded-2xl border bg-card p-5">
                    <Check className="size-5 text-primary" />
                    <h3 className="mt-3 font-semibold">{t(`landing.why.${key}.t`)}</h3>
                    <p className="mt-1.5 text-sm leading-relaxed text-muted-foreground">{t(`landing.why.${key}.d`)}</p>
                  </div>
                </Reveal>
              ))}
            </div>
          </div>
        </section>

        <section className="px-4 py-20 sm:py-28">
          <div className="mx-auto max-w-6xl">
            <div className="grid items-center gap-12 lg:grid-cols-2">
              <Reveal>
                <span className="flex size-12 items-center justify-center rounded-xl bg-primary/10 text-primary">
                  <ShieldCheck className="size-6" />
                </span>
                <h2 className="mt-5 text-3xl font-bold tracking-tight sm:text-4xl">{t('landing.safety.title')}</h2>
                <p className="mt-3 text-muted-foreground">{t('landing.safety.subtitle')}</p>
              </Reveal>
              <div className="flex flex-col gap-4">
                {SAFETY.map((key, index) => (
                  <Reveal key={key} delay={index * 120}>
                    <div onMouseMove={track} className="lp-spot rounded-2xl border bg-card p-5">
                      <h3 className="font-semibold">{t(`landing.safety.${key}.t`)}</h3>
                      <p className="mt-1.5 text-sm text-muted-foreground">{t(`landing.safety.${key}.d`)}</p>
                    </div>
                  </Reveal>
                ))}
              </div>
            </div>
          </div>
        </section>

        <Pricing />

        <section id="faq" className="scroll-mt-20 bg-muted/40 px-4 py-20 sm:py-28">
          <div className="mx-auto max-w-3xl">
            <SectionTitle title={t('landing.faq.title')} subtitle={t('landing.faq.subtitle')} />
            <div className="mt-10 flex flex-col gap-3">
              {QUESTIONS.map((key, index) => (
                <Reveal key={key} delay={index * 70}>
                  <details className="lp-faq group rounded-xl border bg-card px-5 py-4">
                    <summary className="flex items-center justify-between gap-4 font-medium">
                      {t(`landing.faq.${key}.q`)}
                      <ChevronDown className="size-4 shrink-0 text-muted-foreground" />
                    </summary>
                    <p className="mt-3 text-sm leading-relaxed text-muted-foreground">{t(`landing.faq.${key}.a`)}</p>
                  </details>
                </Reveal>
              ))}
            </div>
          </div>
        </section>

        <section className="px-4 py-20 sm:py-28">
          <Reveal className="relative mx-auto max-w-4xl overflow-hidden rounded-3xl bg-gradient-to-br from-primary via-violet-600 to-indigo-700 px-6 py-14 text-center text-white shadow-2xl shadow-primary/30 sm:px-12">
            <div className="lp-blob -top-20 -right-10 size-64 bg-white" style={{ opacity: 0.18 }} aria-hidden />
            <Wallet className="mx-auto size-8 opacity-80" aria-hidden />
            <h2 className="relative mt-4 text-3xl font-bold tracking-tight text-balance sm:text-4xl">{t('landing.cta.title')}</h2>
            <p className="relative mx-auto mt-3 max-w-xl text-white/80">{t('landing.cta.subtitle')}</p>
            <div className="relative mt-8 flex flex-col items-center justify-center gap-3 sm:flex-row">
              <Link to={to('register')} className={cn(buttonVariants({ size: 'lg' }), 'h-12 bg-white px-7 text-base text-primary hover:bg-white/90')}>
                {t('landing.cta.button')}
                <ArrowRight />
              </Link>
              <Link to={to('login')} className="text-sm font-medium text-white/90 underline-offset-4 hover:underline">
                {t('landing.cta.login')}
              </Link>
            </div>
          </Reveal>
        </section>
      </main>

      <footer className="border-t px-4 py-8">
        <div className="mx-auto flex max-w-6xl flex-col items-center justify-between gap-3 text-sm text-muted-foreground sm:flex-row">
          <p className="flex items-center gap-2">
            <MessagesSquare className="size-4" aria-hidden />
            {t('landing.footer.tagline')}
          </p>
          <p>© {new Date().getFullYear()} {t('common.appName')}</p>
        </div>
        <LegalLinks className="mx-auto mt-4 max-w-6xl text-center text-sm text-muted-foreground sm:text-left" />
        <p className="mx-auto mt-4 max-w-6xl text-center text-xs text-muted-foreground sm:text-left">{t('landing.disclaimerFull')}</p>
      </footer>
    </div>
  )
}
