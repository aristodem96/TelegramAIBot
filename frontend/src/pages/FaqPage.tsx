import { useTranslation } from 'react-i18next'

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { NAV } from '@/nav'

const FLOW_STEPS = ['s1', 's2', 's3', 's4', 's5', 's6'] as const
const QUESTIONS = ['q15', 'q16', 'q1', 'q2', 'q3', 'q4', 'q5', 'q6', 'q7', 'q8', 'q9', 'q10', 'q11', 'q12', 'q13', 'q14'] as const

/** What the menu is for, how a campaign gets started, and the questions people ask first. The texts are in the
 * translation files (`faq.*`); the admin area and this page itself are not described to ordinary users. */
export function FaqPage() {
  const { t } = useTranslation()
  const sections = NAV.filter((item) => !item.roles && item.key !== 'faq')

  return (
    <div className="mx-auto flex max-w-3xl flex-col gap-6">
      <div>
        <h1 className="text-2xl font-semibold">{t('faq.title')}</h1>
        <p className="mt-1 text-sm text-muted-foreground">{t('faq.subtitle')}</p>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>{t('faq.flowTitle')}</CardTitle>
          <CardDescription>{t('faq.flowIntro')}</CardDescription>
        </CardHeader>
        <CardContent>
          <ol className="flex flex-col gap-4">
            {FLOW_STEPS.map((step, index) => (
              <li key={step} className="flex gap-3">
                <span className="flex size-7 shrink-0 items-center justify-center rounded-full bg-primary text-sm font-semibold text-primary-foreground">
                  {index + 1}
                </span>
                <div>
                  <p className="font-medium">{t(`faq.flow.${step}.t`)}</p>
                  <p className="text-sm text-muted-foreground">{t(`faq.flow.${step}.d`)}</p>
                </div>
              </li>
            ))}
          </ol>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{t('faq.menuTitle')}</CardTitle>
        </CardHeader>
        <CardContent>
          <ul className="flex flex-col gap-4">
            {sections.map(({ key, icon: Icon }) => (
              <li key={key} className="flex gap-3">
                <Icon className="mt-0.5 size-5 shrink-0 text-muted-foreground" aria-hidden />
                <div>
                  <p className="font-medium">{t(`nav.${key}`)}</p>
                  <p className="text-sm text-muted-foreground">{t(`faq.menu.${key}`)}</p>
                </div>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{t('faq.qaTitle')}</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col divide-y">
          {QUESTIONS.map((q) => (
            <details key={q} className="group py-3">
              <summary className="cursor-pointer list-none font-medium marker:hidden">{t(`faq.qa.${q}.q`)}</summary>
              <p className="mt-2 text-sm text-muted-foreground">{t(`faq.qa.${q}.a`)}</p>
            </details>
          ))}
        </CardContent>
      </Card>
    </div>
  )
}
