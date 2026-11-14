import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { NAV } from '@/nav'
import { FaqPage } from '@/pages/FaqPage'
import { renderApp } from '@/test-utils'
import en from '@/i18n/locales/en.json'
import ru from '@/i18n/locales/ru.json'
import uk from '@/i18n/locales/uk.json'

describe('FAQ page', () => {
  it('shows the launch chain, every ordinary menu section and the questions', () => {
    renderApp(<FaqPage />)
    expect(screen.getByRole('heading', { level: 1 })).toBeTruthy()
    expect(screen.getAllByRole('listitem').length).toBeGreaterThanOrEqual(6 + 12)
    expect(document.querySelectorAll('details').length).toBe(Object.keys(uk.faq.qa).length) // one per question
    expect(Object.keys(uk.faq.qa).length).toBeGreaterThanOrEqual(11) // incl. the group search, its modes and leaving folders
  })

  it('has a text for every menu section in every language', () => {
    const sections = NAV.filter((item) => !item.roles && item.key !== 'faq').map((item) => item.key)
    for (const locale of [uk, en, ru]) {
      for (const key of sections) expect((locale.faq.menu as Record<string, string>)[key], key).toBeTruthy()
    }
  })

  it('is in the menu for everyone', () => {
    expect(NAV.find((item) => item.key === 'faq')).toMatchObject({ path: '/faq', ready: true })
  })
})
